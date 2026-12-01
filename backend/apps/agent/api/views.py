from __future__ import annotations

import uuid
from typing import Any

from django.http import StreamingHttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import NotAuthenticated, NotFound, ValidationError
from rest_framework.generics import GenericAPIView, RetrieveAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle, SimpleRateThrottle
from rest_framework.views import APIView

from apps.accounts.authentication import AuthContext
from apps.accounts.models import User
from apps.approvals.models import Approval, ApprovalState
from apps.common.errors import ErrorEnvelopeSerializer
from apps.common.idempotency import execute_idempotent
from apps.common.pagination import CursorPage
from apps.common.permissions import IsObjectOwner, OwnerScopedQuerysetMixin
from apps.conversations.models import Conversation, Message
from apps.devices.models import Device
from apps.workflows.models import Workflow

from ..services import lifecycle, permissions
from . import serializers as s
from . import stream as workflow_stream

TAG = "agent"


class AgentRateThrottle(SimpleRateThrottle):
    """Per-owner limit on starting agent work (each message can cost model tokens)."""

    scope = "agent"

    def get_cache_key(self, request: Request, view: APIView) -> str | None:
        user = request.user
        if not isinstance(user, User):
            return None
        return self.cache_format % {"scope": self.scope, "ident": str(user.pk)}


class StreamRateThrottle(SimpleRateThrottle):
    """Per-owner limit on opening streams; each one holds a server thread for up to 55 s."""

    scope = "stream"

    def get_cache_key(self, request: Request, view: APIView) -> str | None:
        user = request.user
        if not isinstance(user, User):
            return None
        return self.cache_format % {"scope": self.scope, "ident": str(user.pk)}


def _user(request: Request) -> User:
    user = request.user
    if not isinstance(user, User):
        raise NotAuthenticated()
    return user


def _device(request: Request) -> Device:
    auth = request.auth
    if not isinstance(auth, AuthContext):
        raise NotAuthenticated()
    return auth.device


def _conversation(request: Request, pk: uuid.UUID) -> Conversation:
    found = Conversation.objects.for_owner(_user(request)).filter(pk=pk).first()
    if found is None:
        raise NotFound()
    return found


class ConversationListCreateView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.ConversationSerializer
    pagination_class = CursorPage

    def get_queryset(self) -> Any:
        return Conversation.objects.for_owner(_user(self.request))

    @extend_schema(
        operation_id="agent_conversations_list",
        tags=[TAG],
        responses={200: s.ConversationSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response(s.ConversationSerializer(page, many=True).data)

    @extend_schema(
        operation_id="agent_conversations_create",
        tags=[TAG],
        request=s.ConversationCreateSerializer,
        responses={201: s.ConversationSerializer, 400: ErrorEnvelopeSerializer},
        description="Requires an Idempotency-Key header.",
    )
    def post(self, request: Request) -> Response:
        return execute_idempotent(
            request, scope="agent.conversation.create", handler=lambda: self._create(request)
        )

    def _create(self, request: Request) -> Response:
        data = s.ConversationCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        conversation = Conversation.objects.create(
            owner=_user(request), title=data.validated_data["title"]
        )
        return Response(s.ConversationSerializer(conversation).data, status=status.HTTP_201_CREATED)


class ConversationDetailView(OwnerScopedQuerysetMixin, RetrieveAPIView):  # type: ignore[type-arg]
    serializer_class = s.ConversationSerializer
    queryset = Conversation.objects.all()
    permission_classes = [*RetrieveAPIView.permission_classes, IsObjectOwner]

    @extend_schema(operation_id="agent_conversations_get", tags=[TAG])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)


class MessageListCreateView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.MessageSerializer
    pagination_class = CursorPage

    def get_throttles(self) -> list[BaseThrottle]:
        return [AgentRateThrottle()] if self.request.method == "POST" else []

    @extend_schema(
        operation_id="agent_messages_list",
        tags=[TAG],
        responses={200: s.MessageSerializer(many=True), 404: ErrorEnvelopeSerializer},
    )
    def get(self, request: Request, pk: uuid.UUID) -> Response:
        conversation = _conversation(request, pk)
        queryset = Message.objects.for_owner(_user(request)).filter(conversation=conversation)
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(s.MessageSerializer(page, many=True).data)

    @extend_schema(
        operation_id="agent_messages_create",
        tags=[TAG],
        request=s.MessageCreateSerializer,
        responses={
            202: OpenApiTypes.OBJECT,
            400: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
        description="Send a message and start an agent run. Returns 202 with the stored message "
        "and the workflow to poll. Requires an Idempotency-Key header. One run per conversation "
        "at a time (409 `workflow_active`).",
    )
    def post(self, request: Request, pk: uuid.UUID) -> Response:
        return execute_idempotent(
            request, scope="agent.message.create", handler=lambda: self._send(request, pk)
        )

    def _send(self, request: Request, pk: uuid.UUID) -> Response:
        owner = _user(request)
        conversation = _conversation(request, pk)
        data = s.MessageCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        message, workflow = lifecycle.start_run(
            owner=owner,
            conversation=conversation,
            content=data.validated_data["content"],
            source=data.validated_data["source"],
        )
        return Response(
            {
                "message": s.MessageSerializer(message).data,
                "workflow": s.WorkflowSerializer(workflow).data,
            },
            status=status.HTTP_202_ACCEPTED,
        )


class WorkflowListView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.WorkflowSerializer
    pagination_class = CursorPage

    @extend_schema(
        operation_id="agent_workflows_list",
        tags=[TAG],
        parameters=[
            OpenApiParameter("state", OpenApiTypes.STR),
            OpenApiParameter("conversation", OpenApiTypes.UUID),
        ],
        responses={200: s.WorkflowSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        queryset = Workflow.objects.for_owner(_user(request))
        if state := request.query_params.get("state"):
            queryset = queryset.filter(state=state)
        if conversation := request.query_params.get("conversation"):
            try:
                queryset = queryset.filter(conversation_id=uuid.UUID(conversation))
            except ValueError as exc:
                raise ValidationError({"conversation": ["Must be a UUID."]}) from exc
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(s.WorkflowSerializer(page, many=True).data)


class WorkflowDetailView(OwnerScopedQuerysetMixin, RetrieveAPIView):  # type: ignore[type-arg]
    serializer_class = s.WorkflowDetailSerializer
    queryset = Workflow.objects.prefetch_related("steps")
    permission_classes = [*RetrieveAPIView.permission_classes, IsObjectOwner]

    @extend_schema(operation_id="agent_workflows_get", tags=[TAG])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)


class WorkflowStreamView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.WorkflowDetailSerializer
    pagination_class = None
    throttle_classes = [StreamRateThrottle]

    @extend_schema(
        operation_id="agent_workflows_stream",
        tags=[TAG],
        responses={
            (200, "text/event-stream"): OpenApiTypes.STR,
            404: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
        description="Server-sent events: `snapshot` (workflow with steps, pending approvals and "
        "the answer) whenever something changes, `done` at a terminal state, `timeout` after 55 "
        "seconds (reconnect to continue), `gone` if the workflow disappears. Authenticate with "
        "the Authorization header, so use fetch rather than EventSource. There is no token "
        "streaming: the model answers in one piece.",
    )
    def get(self, request: Request, pk: uuid.UUID) -> StreamingHttpResponse:
        owner = _user(request)
        if not Workflow.objects.for_owner(owner).filter(pk=pk).exists():
            raise NotFound()
        response = StreamingHttpResponse(
            workflow_stream.stream(owner, pk), content_type="text/event-stream"
        )
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"  # tell nginx not to buffer the stream
        return response


class WorkflowCancelView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.WorkflowSerializer

    @extend_schema(
        operation_id="agent_workflows_cancel",
        tags=[TAG],
        request=None,
        responses={200: s.WorkflowSerializer, 404: ErrorEnvelopeSerializer},
        description="Idempotent. An idle workflow is cancelled immediately; a running one stops "
        "after its current step, which is still recorded.",
    )
    def post(self, request: Request, pk: uuid.UUID) -> Response:
        workflow = lifecycle.request_cancel(owner=_user(request), workflow_id=pk)
        workflow.refresh_from_db()
        return Response(s.WorkflowSerializer(workflow).data)


class ApprovalListView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.ApprovalSerializer
    pagination_class = CursorPage

    @extend_schema(
        operation_id="agent_approvals_list",
        tags=[TAG],
        parameters=[OpenApiParameter("state", OpenApiTypes.STR, enum=ApprovalState.values)],
        responses={200: s.ApprovalSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        queryset = Approval.objects.for_owner(_user(request))
        state = request.query_params.get("state")
        if state:
            if state not in ApprovalState.values:
                raise ValidationError({"state": ["Unknown state."]})
            queryset = queryset.filter(state=state)
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(s.ApprovalSerializer(page, many=True).data)


class ApprovalDetailView(OwnerScopedQuerysetMixin, RetrieveAPIView):  # type: ignore[type-arg]
    serializer_class = s.ApprovalSerializer
    queryset = Approval.objects.all()
    permission_classes = [*RetrieveAPIView.permission_classes, IsObjectOwner]

    @extend_schema(operation_id="agent_approvals_get", tags=[TAG])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)


class ApprovalDecideView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.ApprovalDecisionSerializer

    @extend_schema(
        operation_id="agent_approvals_decide",
        tags=[TAG],
        request=s.ApprovalDecisionSerializer,
        responses={
            200: s.ApprovalSerializer,
            400: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            410: ErrorEnvelopeSerializer,
        },
        description="Approve or reject exactly the action shown. Approving requires echoing "
        "`payload_sha256` and a tap confirmation; a voice confirmation can only reject. "
        "Repeating the same decision is safe.",
    )
    def post(self, request: Request, pk: uuid.UUID) -> Response:
        data = s.ApprovalDecisionSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        approval = lifecycle.decide_approval(
            owner=_user(request),
            approval_id=pk,
            decision=v["decision"],
            echoed_sha256=v["payload_sha256"],
            device=_device(request),
            factor=v["confirmation"],
        )
        return Response(s.ApprovalSerializer(approval).data)


class AgentSettingsView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.AgentSettingsSerializer

    @extend_schema(
        operation_id="agent_settings_get", tags=[TAG], responses=s.AgentSettingsSerializer
    )
    def get(self, request: Request) -> Response:
        granted = permissions.granted_permissions(_user(request))
        return Response({"granted_permissions": sorted(granted)})

    @extend_schema(
        operation_id="agent_settings_put",
        tags=[TAG],
        request=s.AgentSettingsSerializer,
        responses={200: s.AgentSettingsSerializer, 400: ErrorEnvelopeSerializer},
        description="Replace the set of tool permissions. Reads are granted by default; "
        "`finance.write` must be granted explicitly and still needs per-action approval.",
    )
    def put(self, request: Request) -> Response:
        data = s.AgentSettingsSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        granted = permissions.set_permissions(
            _user(request), data.validated_data["granted_permissions"]
        )
        return Response({"granted_permissions": sorted(granted)})
