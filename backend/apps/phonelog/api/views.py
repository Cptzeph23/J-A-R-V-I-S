from __future__ import annotations

from datetime import datetime
from typing import Any

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import NotAuthenticated
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.authentication import AuthContext
from apps.accounts.models import User
from apps.common.errors import ErrorEnvelopeSerializer
from apps.common.fields import StrictDateTimeField
from apps.common.idempotency import execute_idempotent
from apps.devices.models import Device

from .. import retention
from ..services import collection, ingest
from ..services import financial_sms as sms_service
from . import serializers as s

TAG = "phone"
IDEMPOTENCY_PARAM = OpenApiParameter(
    "Idempotency-Key",
    OpenApiTypes.STR,
    OpenApiParameter.HEADER,
    required=True,
    description="8-128 characters of [A-Za-z0-9._~-]. A retry with the same key and body "
    "returns the first response with `Idempotent-Replay: true`.",
)
ERRORS = {
    400: ErrorEnvelopeSerializer,
    403: ErrorEnvelopeSerializer,
    409: ErrorEnvelopeSerializer,
}


def _device(request: Request) -> Device:
    auth = request.auth
    if not isinstance(auth, AuthContext):
        raise NotAuthenticated()
    return auth.device


def _user(request: Request) -> User:
    user = request.user
    if not isinstance(user, User):
        raise NotAuthenticated()
    return user


def _split_batch(
    request: Request, item_serializer: type[serializers.Serializer[Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate the envelope, then every record on its own: (valid records, rejections)."""
    envelope = s.BatchEnvelopeSerializer(data=request.data)
    envelope.is_valid(raise_exception=True)
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for index, raw in enumerate(envelope.validated_data["records"]):
        item = item_serializer(data=raw)
        if item.is_valid():
            valid.append(dict(item.validated_data))
        else:
            rejected.append(
                {
                    "index": index,
                    "errors": {k: [str(e) for e in v] for k, v in item.errors.items()},
                }
            )
    return valid, rejected


class _BatchView(GenericAPIView):  # type: ignore[type-arg]
    pagination_class = None
    scope = ""
    item_serializer: type[serializers.Serializer[Any]]

    def post(self, request: Request) -> Response:
        return execute_idempotent(request, scope=self.scope, handler=lambda: self._handle(request))

    def _handle(self, request: Request) -> Response:
        raise NotImplementedError


class CallBatchView(_BatchView):
    serializer_class = s.BatchResultSerializer
    scope = "phone.calls"
    item_serializer = s.CallRecordSerializer

    @extend_schema(
        operation_id="phone_calls_batch",
        tags=[TAG],
        parameters=[IDEMPOTENCY_PARAM],
        request=s.BatchEnvelopeSerializer,
        responses={200: s.BatchResultSerializer, **ERRORS},
        description="Upload call metadata (no numbers or names). Records already stored for "
        "this device are counted as duplicates. Rejected with 409 while collection is off or "
        "paused, and with 403 from a device that is not Android.",
    )
    def post(self, request: Request) -> Response:
        return super().post(request)

    def _handle(self, request: Request) -> Response:
        valid, rejected = _split_batch(request, self.item_serializer)
        result = ingest.ingest_calls(_device(request), valid)
        result.received += len(rejected)
        result.rejected = rejected
        return Response(s.BatchResultSerializer(result).data)


class MessageBatchView(_BatchView):
    serializer_class = s.BatchResultSerializer
    scope = "phone.messages"
    item_serializer = s.MessageRecordSerializer

    @extend_schema(
        operation_id="phone_messages_batch",
        tags=[TAG],
        parameters=[IDEMPOTENCY_PARAM],
        request=s.BatchEnvelopeSerializer,
        responses={200: s.BatchResultSerializer, **ERRORS},
        description="Upload SMS metadata: direction, time and length only. Message text is "
        "never sent or stored by this endpoint.",
    )
    def post(self, request: Request) -> Response:
        return super().post(request)

    def _handle(self, request: Request) -> Response:
        valid, rejected = _split_batch(request, self.item_serializer)
        result = ingest.ingest_messages(_device(request), valid)
        result.received += len(rejected)
        result.rejected = rejected
        return Response(s.BatchResultSerializer(result).data)


class FinancialSmsBatchView(_BatchView):
    serializer_class = s.SmsBatchResultSerializer
    scope = "phone.sms_financial"
    item_serializer = s.FinancialSmsRecordSerializer

    @extend_schema(
        operation_id="phone_sms_financial_batch",
        tags=[TAG],
        parameters=[IDEMPOTENCY_PARAM],
        request=s.BatchEnvelopeSerializer,
        responses={200: s.SmsBatchResultSerializer, **ERRORS},
        description="Upload SMS from financial senders. Only allowlisted senders are parsed, "
        "only known M-PESA templates are accepted, and the text is never stored. Parsed "
        "payments become unverified transactions until a statement import confirms them.",
    )
    def post(self, request: Request) -> Response:
        return super().post(request)

    def _handle(self, request: Request) -> Response:
        valid, invalid = _split_batch(request, self.item_serializer)
        result = sms_service.ingest_financial_sms(_device(request), valid)
        result.received += len(invalid)
        payload = s.SmsBatchResultSerializer(
            {**_sms_dict(result), "invalid": invalid},
        ).data
        return Response(payload)


def _sms_dict(result: sms_service.SmsBatchResult) -> dict[str, Any]:
    return {
        "received": result.received,
        "parsed": result.parsed,
        "unparsed": result.unparsed,
        "rejected": result.rejected,
        "duplicates": result.duplicates,
        "transactions_created": result.transactions_created,
        "results": [
            {
                "source_record_id": o.source_record_id,
                "status": o.status,
                "template": o.template,
                "reason": o.reason,
            }
            for o in result.results
        ],
    }


class CollectionSettingsView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.CollectionSettingsSerializer
    pagination_class = None

    @extend_schema(operation_id="phone_collection_settings_retrieve", tags=[TAG])
    def get(self, request: Request) -> Response:
        row = collection.get_settings(_device(request))
        return Response(s.CollectionSettingsSerializer(row).data)

    @extend_schema(
        operation_id="phone_collection_settings_update",
        tags=[TAG],
        request=s.CollectionSettingsUpdateSerializer,
        responses={200: s.CollectionSettingsSerializer},
        description="Settings are per device. Collection is off until enabled, and pausing "
        "takes effect on the server: uploads are refused with 409 while paused.",
    )
    def put(self, request: Request) -> Response:
        data = s.CollectionSettingsUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        row = collection.update_settings(
            _device(request),
            enabled=v.get("enabled"),
            paused=v.get("paused"),
            retention_days=v.get("retention_days"),
        )
        return Response(s.CollectionSettingsSerializer(row).data)


class _PurgeQuery(serializers.Serializer[Any]):
    before = StrictDateTimeField(required=False)
    all = serializers.BooleanField(required=False, default=False)
    kinds = serializers.CharField(required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        # An explicitly empty `kinds=` is a client bug, not a request for "everything".
        raw = self.initial_data
        if "kinds" in raw and not str(raw["kinds"]).strip():
            raise serializers.ValidationError({"kinds": ["Must not be empty."]})
        # Deleting is irreversible, so it must be asked for explicitly: a client that loses
        # its query string must get an error, not an empty filter that deletes everything.
        if attrs.get("all") == ("before" in attrs):
            raise serializers.ValidationError(
                {"all": ["Provide exactly one of before=<datetime> or all=true."]}
            )
        return attrs

    def validate_kinds(self, value: str) -> list[str]:
        chosen = [k.strip() for k in value.split(",") if k.strip()]
        bad = sorted(set(chosen) - set(retention.KINDS))
        if bad or not chosen:
            raise serializers.ValidationError(f"Use any of: {', '.join(retention.KINDS)}.")
        return chosen


class PurgeRecordsView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.PurgeResultSerializer
    pagination_class = None

    @extend_schema(
        operation_id="phone_records_purge",
        tags=[TAG],
        parameters=[
            OpenApiParameter(
                "before",
                OpenApiTypes.DATETIME,
                description="Delete records older than this instant (needs a UTC offset). "
                "Exactly one of `before` or `all` is required.",
            ),
            OpenApiParameter(
                "all", OpenApiTypes.BOOL, description="`true` deletes every phone record."
            ),
            OpenApiParameter(
                "kinds", OpenApiTypes.STR, description="Comma list of calls, messages, sms."
            ),
        ],
        responses={200: s.PurgeResultSerializer, 400: ErrorEnvelopeSerializer},
        description="Delete the caller's phone records. Transactions already created from "
        "financial SMS are finance data and are not deleted.",
    )
    def delete(self, request: Request) -> Response:
        query = _PurgeQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        before: datetime | None = query.validated_data.get("before")
        kinds = query.validated_data.get("kinds") or list(retention.KINDS)
        counts = retention.purge_records(_user(request), before=before, kinds=kinds)
        return Response({"deleted": counts}, status=status.HTTP_200_OK)
