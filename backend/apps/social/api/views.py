from __future__ import annotations

import uuid
from typing import Any

from django.conf import settings
from django.http import HttpResponseRedirect
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers as drf
from rest_framework import status
from rest_framework.exceptions import NotAuthenticated, NotFound
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.authentication import AuthContext
from apps.accounts.models import User
from apps.common.errors import ApiError, ErrorEnvelopeSerializer
from apps.common.idempotency import execute_idempotent
from apps.common.pagination import CursorPage

from ..models import SocialAccount, SocialPost
from ..services import accounts, metrics, posts
from . import serializers as s

TAG = "social"
IDEMPOTENCY_PARAM = OpenApiParameter(
    "Idempotency-Key",
    OpenApiTypes.STR,
    OpenApiParameter.HEADER,
    required=True,
    description="8-128 characters of [A-Za-z0-9._~-]. A retry with the same key and body "
    "returns the first response with `Idempotent-Replay: true`.",
)
ERRORS = {400: ErrorEnvelopeSerializer, 404: ErrorEnvelopeSerializer, 409: ErrorEnvelopeSerializer}


def _user(request: Request) -> User:
    user = request.user
    if not isinstance(user, User):
        raise NotAuthenticated()
    return user


def _device_id(request: Request) -> uuid.UUID | None:
    auth = request.auth
    return auth.device.pk if isinstance(auth, AuthContext) else None


def _post(request: Request, pk: uuid.UUID) -> SocialPost:
    found = SocialPost.objects.for_owner(_user(request)).filter(pk=pk).first()
    if found is None:
        raise NotFound()
    return found


class AccountView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.SocialAccountSerializer
    pagination_class = None

    @extend_schema(
        operation_id="social_account_get",
        tags=[TAG],
        responses={200: s.SocialAccountSerializer, 404: ErrorEnvelopeSerializer},
        description="The connected Facebook Page. 404 when none was ever connected.",
    )
    def get(self, request: Request) -> Response:
        account = SocialAccount.objects.for_owner(_user(request)).first()
        if account is None:
            raise NotFound()
        return Response(s.SocialAccountSerializer(account).data)

    @extend_schema(
        operation_id="social_account_disconnect",
        tags=[TAG],
        request=None,
        responses={200: s.SocialAccountSerializer, 404: ErrorEnvelopeSerializer},
        description="Deletes the stored Page token and cancels approved or queued posts. The "
        "token cannot be revoked at Facebook from here: remove the app under Business "
        "Integrations in your Facebook settings as well. Safe to repeat.",
    )
    def delete(self, request: Request) -> Response:
        account = accounts.disconnect(_user(request))
        if account is None:
            raise NotFound()
        return Response(s.SocialAccountSerializer(account).data)


class ConnectView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.SocialConnectResponseSerializer
    pagination_class = None

    @extend_schema(
        operation_id="social_connect",
        tags=[TAG],
        request=None,
        responses={200: s.SocialConnectResponseSerializer, 503: ErrorEnvelopeSerializer},
        description="Returns the Facebook consent URL. Works once and expires after 10 minutes.",
    )
    def post(self, request: Request) -> Response:
        return Response({"authorization_url": accounts.start(_user(request))})


class CallbackView(APIView):
    """Facebook redirects the browser here. The single-use state identifies the owner."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "oauth_callback"

    @extend_schema(
        operation_id="social_oauth_callback",
        tags=[TAG],
        auth=[],
        parameters=[
            OpenApiParameter("state", OpenApiTypes.STR),
            OpenApiParameter("code", OpenApiTypes.STR),
            OpenApiParameter("error", OpenApiTypes.STR),
        ],
        responses={200: OpenApiTypes.OBJECT, 302: None, 400: ErrorEnvelopeSerializer},
    )
    def get(self, request: Request) -> Response | HttpResponseRedirect:
        q = request.query_params
        target = settings.SOCIAL_POST_CONNECT_URL
        try:
            outcome, _ = accounts.complete(
                state=q.get("state", ""), code=q.get("code", ""), error=q.get("error", "")
            )
        except ApiError as exc:
            if target:
                code = getattr(exc, "default_code", "error")
                return HttpResponseRedirect(f"{target}?status=error&reason={code}")
            raise
        if target:
            return HttpResponseRedirect(f"{target}?status={outcome}")
        return Response({"status": outcome})


class CandidatesView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.SocialCandidateSerializer
    pagination_class = None

    @extend_schema(
        operation_id="social_candidates",
        tags=[TAG],
        responses={200: s.SocialCandidateSerializer(many=True)},
        description="Pages offered by the last login, when it offered more than one. Valid for "
        "15 minutes.",
    )
    def get(self, request: Request) -> Response:
        return Response(accounts.candidates(_user(request)))


class SelectView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.SocialSelectSerializer
    pagination_class = None

    @extend_schema(
        operation_id="social_select_page",
        tags=[TAG],
        request=s.SocialSelectSerializer,
        responses={200: s.SocialAccountSerializer, 400: ErrorEnvelopeSerializer},
    )
    def post(self, request: Request) -> Response:
        data = s.SocialSelectSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        account = accounts.select(_user(request), data.validated_data["page_id"])
        return Response(s.SocialAccountSerializer(account).data)


class PostListView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.SocialPostSerializer
    pagination_class = CursorPage
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "social_write"

    @extend_schema(
        operation_id="social_posts_list",
        tags=[TAG],
        parameters=[OpenApiParameter("state", OpenApiTypes.STR)],
        responses={200: s.SocialPostSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        rows = SocialPost.objects.for_owner(_user(request))
        state = request.query_params.get("state")
        if state:
            rows = rows.filter(state=state)
        page = self.paginate_queryset(rows)
        return self.get_paginated_response(s.SocialPostSerializer(page, many=True).data)

    @extend_schema(
        operation_id="social_posts_create",
        tags=[TAG],
        parameters=[IDEMPOTENCY_PARAM],
        request=s.SocialPostCreateSerializer,
        responses={201: s.SocialPostSerializer, **ERRORS},
        description="Creates a draft. Nothing is published until you approve and publish it.",
    )
    def post(self, request: Request) -> Response:
        return execute_idempotent(
            request, scope="social.post.create", handler=lambda: self._create(request)
        )

    def _create(self, request: Request) -> Response:
        data = s.SocialPostCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        post = posts.create_draft(
            _user(request), text=data.validated_data["text"], link=data.validated_data["link"]
        )
        return Response(s.SocialPostSerializer(post).data, status=status.HTTP_201_CREATED)


class PostDetailView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.SocialPostSerializer
    pagination_class = None

    @extend_schema(
        operation_id="social_posts_get", tags=[TAG], responses={200: s.SocialPostSerializer}
    )
    def get(self, request: Request, pk: uuid.UUID) -> Response:
        return Response(s.SocialPostSerializer(_post(request, pk)).data)

    @extend_schema(
        operation_id="social_posts_update",
        tags=[TAG],
        request=s.SocialPostUpdateSerializer,
        responses={200: s.SocialPostSerializer, **ERRORS},
        description="Edit text or link. An approved or failed post returns to draft and must be "
        "approved again.",
    )
    def patch(self, request: Request, pk: uuid.UUID) -> Response:
        _post(request, pk)
        data = s.SocialPostUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        post = posts.update_draft(
            _user(request),
            pk,
            text=data.validated_data.get("text"),
            link=data.validated_data.get("link"),
        )
        return Response(s.SocialPostSerializer(post).data)


class _Action(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.SocialPostSerializer
    pagination_class = None
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "social_write"

    def act(self, request: Request, pk: uuid.UUID) -> SocialPost:
        raise NotImplementedError

    def post(self, request: Request, pk: uuid.UUID, **_: Any) -> Response:
        _post(request, pk)
        return Response(s.SocialPostSerializer(self.act(request, pk)).data)


class ApproveView(_Action):
    @extend_schema(
        operation_id="social_posts_approve",
        tags=[TAG],
        request=s.SocialApproveSerializer,
        responses={200: s.SocialPostSerializer, **ERRORS},
        description="Approve exactly the shown content: echo its `content_sha256` with "
        "`confirmation: tap`. Approval lasts 24 hours and covers one publication.",
    )
    def post(self, request: Request, pk: uuid.UUID, **_: Any) -> Response:
        return super().post(request, pk)

    def act(self, request: Request, pk: uuid.UUID) -> SocialPost:
        data = s.SocialApproveSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        return posts.approve(
            _user(request),
            pk,
            echoed_sha256=data.validated_data["content_sha256"],
            device_id=_device_id(request),
        )


class PublishView(_Action):
    @extend_schema(
        operation_id="social_posts_publish",
        tags=[TAG],
        request=None,
        responses={202: s.SocialPostSerializer, **ERRORS, 429: ErrorEnvelopeSerializer},
        description="Queue an approved post. Safe to repeat: a post is sent at most once per "
        "approval. Poll the post for its outcome.",
    )
    def post(self, request: Request, pk: uuid.UUID, **_: Any) -> Response:
        _post(request, pk)
        post = self.act(request, pk)
        return Response(s.SocialPostSerializer(post).data, status=status.HTTP_202_ACCEPTED)

    def act(self, request: Request, pk: uuid.UUID) -> SocialPost:
        return posts.request_publish(_user(request), pk)


class CancelView(_Action):
    @extend_schema(
        operation_id="social_posts_cancel",
        tags=[TAG],
        request=None,
        responses={200: s.SocialPostSerializer, **ERRORS},
    )
    def post(self, request: Request, pk: uuid.UUID, **_: Any) -> Response:
        return super().post(request, pk)

    def act(self, request: Request, pk: uuid.UUID) -> SocialPost:
        return posts.cancel(_user(request), pk)


class ReconcileView(_Action):
    @extend_schema(
        operation_id="social_posts_reconcile",
        tags=[TAG],
        request=None,
        responses={200: s.SocialPostSerializer, **ERRORS},
        description="For a post whose outcome is unknown: look for it on the Page.",
    )
    def post(self, request: Request, pk: uuid.UUID, **_: Any) -> Response:
        return super().post(request, pk)

    def act(self, request: Request, pk: uuid.UUID) -> SocialPost:
        return posts.reconcile_for_owner(_user(request), pk)


class ResolveView(_Action):
    @extend_schema(
        operation_id="social_posts_resolve",
        tags=[TAG],
        request=s.SocialResolveSerializer,
        responses={200: s.SocialPostSerializer, **ERRORS},
        description="For a post whose outcome is unknown: say what you saw on your Page.",
    )
    def post(self, request: Request, pk: uuid.UUID, **_: Any) -> Response:
        return super().post(request, pk)

    def act(self, request: Request, pk: uuid.UUID) -> SocialPost:
        data = s.SocialResolveSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        return posts.resolve(_user(request), pk, outcome=data.validated_data["outcome"])


class AnalyticsView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = drf.Serializer
    pagination_class = None

    @extend_schema(
        operation_id="social_analytics",
        tags=[TAG],
        parameters=[OpenApiParameter("days", OpenApiTypes.INT)],
        responses={200: OpenApiTypes.OBJECT},
        description="Reactions, comments and shares of recent published posts, each with the "
        "time it was fetched. Reach and impressions are not collected.",
    )
    def get(self, request: Request) -> Response:
        raw = request.query_params.get("days", "30")
        days = int(raw) if raw.isdigit() and 1 <= int(raw) <= 90 else 30
        return Response(metrics.summary(_user(request), days=days))


class AnalyticsRefreshView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = drf.Serializer
    pagination_class = None
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "social_write"

    @extend_schema(
        operation_id="social_analytics_refresh",
        tags=[TAG],
        request=None,
        responses={200: OpenApiTypes.OBJECT},
        description="Fetch fresh figures now for posts not refreshed in the last 6 hours.",
    )
    def post(self, request: Request) -> Response:
        return Response({"refreshed": metrics.refresh(_user(request))})
