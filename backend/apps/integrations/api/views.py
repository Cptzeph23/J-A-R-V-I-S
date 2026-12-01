from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.http import HttpResponseRedirect
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import NotAuthenticated, NotFound
from rest_framework.generics import GenericAPIView, RetrieveAPIView
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.common.errors import ApiError, ErrorEnvelopeSerializer
from apps.common.pagination import CursorPage
from apps.common.permissions import IsObjectOwner, OwnerScopedQuerysetMixin
from apps.integrations.models import Integration
from apps.integrations.services import credentials, oauth
from apps.integrations.services.dispatch import enqueue_sync_for
from apps.integrations.services.errors import IntegrationUnusableError, SyncTooSoonError

from . import serializers as s

TAG = "integrations"


def _user(request: Request) -> User:
    user = request.user
    if not isinstance(user, User):
        raise NotAuthenticated()
    return user


class IntegrationListView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.IntegrationSerializer
    pagination_class = CursorPage

    @extend_schema(
        operation_id="integrations_list",
        tags=[TAG],
        responses={200: s.IntegrationSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        page = self.paginate_queryset(Integration.objects.for_owner(_user(request)))
        return self.get_paginated_response(s.IntegrationSerializer(page, many=True).data)


class IntegrationDetailView(OwnerScopedQuerysetMixin, RetrieveAPIView):  # type: ignore[type-arg]
    serializer_class = s.IntegrationSerializer
    queryset = Integration.objects.all()
    permission_classes = [*RetrieveAPIView.permission_classes, IsObjectOwner]

    @extend_schema(operation_id="integrations_get", tags=[TAG])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="integrations_disconnect",
        tags=[TAG],
        request=None,
        responses={200: s.IntegrationSerializer, 404: ErrorEnvelopeSerializer},
        description="Revokes access at the provider (best effort), then always deletes the stored "
        "tokens and cached mail. Safe to repeat.",
    )
    def delete(self, request: Request, pk: uuid.UUID) -> Response:
        return Response(s.IntegrationSerializer(credentials.disconnect(_user(request), pk)).data)


class IntegrationConnectView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.ConnectRequestSerializer

    @extend_schema(
        operation_id="integrations_connect",
        tags=[TAG],
        request=s.ConnectRequestSerializer,
        responses={
            200: s.ConnectResponseSerializer,
            400: ErrorEnvelopeSerializer,
            503: ErrorEnvelopeSerializer,
        },
        description="Returns the provider consent URL. Open it in a browser; the provider then "
        "redirects to the callback. The link works once and expires after 10 minutes.",
    )
    def post(self, request: Request) -> Response:
        data = s.ConnectRequestSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        url = oauth.start_authorization(
            _user(request),
            provider=data.validated_data["provider"],
            kind=data.validated_data["kind"],
        )
        return Response({"authorization_url": url})


class IntegrationSyncView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.IntegrationSerializer

    @extend_schema(
        operation_id="integrations_sync",
        tags=[TAG],
        request=None,
        responses={
            202: s.IntegrationSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            429: ErrorEnvelopeSerializer,
        },
        description="Ask for a sync now. At most one a minute.",
    )
    def post(self, request: Request, pk: uuid.UUID) -> Response:
        integration = Integration.objects.for_owner(_user(request)).filter(pk=pk).first()
        if integration is None:
            raise NotFound()
        if not integration.is_active:
            raise IntegrationUnusableError()
        interval = timedelta(seconds=settings.MAIL_MANUAL_SYNC_MIN_INTERVAL_SECONDS)
        last = integration.last_synced_at
        if last is not None and timezone.now() - last < interval:
            raise SyncTooSoonError()
        enqueue_sync_for(integration)
        return Response(s.IntegrationSerializer(integration).data, status=status.HTTP_202_ACCEPTED)


class OAuthCallbackView(APIView):
    """The provider redirects the browser here. No bearer token: the single-use state identifies
    the owner. With OAUTH_POST_CONNECT_URL set the browser is sent back to the app."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "oauth_callback"

    @extend_schema(
        operation_id="integrations_oauth_callback",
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
        target = settings.OAUTH_POST_CONNECT_URL
        try:
            integration = oauth.complete_authorization(
                state=q.get("state", ""), code=q.get("code", ""), error=q.get("error", "")
            )
        except ApiError as exc:
            if target:
                code = getattr(exc, "default_code", "error")
                return HttpResponseRedirect(f"{target}?status=error&reason={code}")
            raise
        if target:
            return HttpResponseRedirect(f"{target}?status=connected")
        return Response({"status": "connected", "integration_id": str(integration.pk)})
