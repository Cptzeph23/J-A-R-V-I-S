from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotAuthenticated
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.models import User
from apps.common.errors import ErrorEnvelopeSerializer
from apps.common.money import CURRENCY_EXPONENTS

from ..cache import cached_card
from ..ranges import PRESETS, DashboardRange, RangeError, parse_zone, resolve_range
from ..services import summary as summary_service

TAG = "dashboard"
RANGE_PARAMS = [
    OpenApiParameter("range", OpenApiTypes.STR, enum=list(PRESETS), description="Default today."),
    OpenApiParameter("from", OpenApiTypes.DATE, description="Required when range=custom."),
    OpenApiParameter("to", OpenApiTypes.DATE, description="Required when range=custom."),
    OpenApiParameter("tz", OpenApiTypes.STR, description="IANA zone; defaults to the profile's."),
    OpenApiParameter("currency", OpenApiTypes.STR, description="Defaults to the profile's."),
]


def _user(request: Request) -> User:
    user = request.user
    if not isinstance(user, User):
        raise NotAuthenticated()
    return user


def _currency(raw: str | None, default: str) -> str:
    code = (raw or "").strip().upper() or default
    if code not in CURRENCY_EXPONENTS:
        raise serializers.ValidationError({"currency": ["Unsupported currency."]})
    return code


def _resolve(request: Request, owner: User) -> tuple[DashboardRange, str]:
    q = request.query_params
    try:
        zone: ZoneInfo = parse_zone(q.get("tz"), owner.timezone)
        rng = resolve_range(
            q.get("range"),
            date_from=q.get("from"),
            date_to=q.get("to"),
            zone=zone,
            now=timezone.now(),
        )
    except RangeError as exc:
        raise serializers.ValidationError({exc.field: [exc.message]}) from exc
    return rng, _currency(q.get("currency"), owner.default_currency)


class _CardView(GenericAPIView):  # type: ignore[type-arg]
    """Common behaviour: resolve the range, serve from the short cache, never write."""

    serializer_class = serializers.Serializer
    pagination_class = None
    card = ""
    uses_range = True

    def get(self, request: Request) -> Response:
        owner = _user(request)
        rng: DashboardRange | None = None
        currency = owner.default_currency
        params: dict[str, Any] = {}
        if self.uses_range:
            rng, currency = _resolve(request, owner)
            params = {
                "from": rng.first.isoformat(),
                "to": rng.last.isoformat(),
                "tz": rng.zone.key,
                "currency": currency,
                "preset": rng.preset,
            }
        payload = cached_card(
            owner.pk,
            self.card,
            params,
            lambda: summary_service.card_payload(self.card, owner, rng, currency=currency),
        )
        return Response(payload)


_RESPONSES = {200: OpenApiTypes.OBJECT, 400: ErrorEnvelopeSerializer}


class SummaryView(_CardView):
    card = "summary"

    @extend_schema(
        operation_id="dashboard_summary",
        tags=[TAG],
        parameters=RANGE_PARAMS,
        responses=_RESPONSES,
        description="Every card in one response. Each card has `available`, `reason`, `source` "
        "and `data_as_of`; a card that is not available carries no numbers.",
    )
    def get(self, request: Request) -> Response:
        return super().get(request)


class SpendingView(_CardView):
    card = "spending"

    @extend_schema(
        operation_id="dashboard_spending",
        tags=[TAG],
        parameters=RANGE_PARAMS,
        responses=_RESPONSES,
        description="Spend by merchant, category, account, day and hour. Every breakdown sums "
        "to `total`; items without a merchant or category appear as explicit buckets.",
    )
    def get(self, request: Request) -> Response:
        return super().get(request)


class CallsView(_CardView):
    card = "calls"

    @extend_schema(
        operation_id="dashboard_calls",
        tags=[TAG],
        parameters=RANGE_PARAMS,
        responses=_RESPONSES,
        description="Calls received, missed, outgoing and rejected, plus talk time. "
        "`available: false` until a phone collector has uploaded data.",
    )
    def get(self, request: Request) -> Response:
        return super().get(request)


class MessagesView(_CardView):
    card = "messages"

    @extend_schema(
        operation_id="dashboard_messages",
        tags=[TAG],
        parameters=RANGE_PARAMS,
        responses=_RESPONSES,
        description="SMS sent and received (counts only).",
    )
    def get(self, request: Request) -> Response:
        return super().get(request)


class EmailView(_CardView):
    card = "email"
    uses_range = False

    @extend_schema(
        operation_id="dashboard_email",
        tags=[TAG],
        responses={200: OpenApiTypes.OBJECT},
        description="Not available until a mailbox is connected (Phase 6).",
    )
    def get(self, request: Request) -> Response:
        return super().get(request)


class ActivityView(_CardView):
    card = "activity"
    uses_range = False

    @extend_schema(
        operation_id="dashboard_activity",
        tags=[TAG],
        responses={200: OpenApiTypes.OBJECT},
        description="What needs attention: pending approvals, unread notifications by priority "
        "and running tasks. Counts only.",
    )
    def get(self, request: Request) -> Response:
        return super().get(request)
