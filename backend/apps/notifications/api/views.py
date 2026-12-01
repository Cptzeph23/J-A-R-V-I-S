from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotAuthenticated, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.authentication import AuthContext
from apps.accounts.models import User
from apps.common.errors import ErrorEnvelopeSerializer
from apps.common.pagination import CursorPage
from apps.common.permissions import IsObjectOwner, OwnerScopedQuerysetMixin

from ..models import Category, Notification, NotificationPreference, NotificationSettings
from ..services import delivery
from .serializers import NotificationSerializer, PreferencesSerializer

TAG = "notifications"
_BOOL = {"true": True, "false": False}


def _user(request: Request) -> User:
    user = request.user
    if not isinstance(user, User):
        raise NotAuthenticated()
    return user


class NotificationListView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = NotificationSerializer
    pagination_class = CursorPage

    @extend_schema(
        operation_id="notifications_list",
        tags=[TAG],
        parameters=[
            OpenApiParameter("unread", OpenApiTypes.BOOL),
            OpenApiParameter("state", OpenApiTypes.STR),
        ],
        responses={200: NotificationSerializer(many=True)},
        description="Newest first. Each notification lists its per-device deliveries and their "
        "status, including retries and why a delivery failed. Text is generic by design.",
    )
    def get(self, request: Request) -> Response:
        queryset = Notification.objects.for_owner(_user(request)).prefetch_related(
            "deliveries__device"
        )
        if (raw := request.query_params.get("unread")) is not None:
            if raw.lower() not in _BOOL:
                raise ValidationError({"unread": ["Use true or false."]})
            queryset = queryset.filter(read_at__isnull=_BOOL[raw.lower()])
        if state := request.query_params.get("state"):
            queryset = queryset.filter(state=state)
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(NotificationSerializer(page, many=True).data)


class NotificationAckView(OwnerScopedQuerysetMixin, GenericAPIView):  # type: ignore[type-arg]
    serializer_class = NotificationSerializer
    queryset = Notification.objects.all()
    permission_classes = [IsAuthenticated, IsObjectOwner]
    pagination_class = None

    @extend_schema(
        operation_id="notifications_ack",
        tags=[TAG],
        request=None,
        responses={200: NotificationSerializer, 404: ErrorEnvelopeSerializer},
        description="Mark read. Also records that the notification reached this device. "
        "Idempotent.",
    )
    def post(self, request: Request, pk: str) -> Response:
        notification = self.get_object()
        auth = request.auth
        device_id = auth.device.id if isinstance(auth, AuthContext) else None
        delivery.acknowledge(notification, device_id, timezone.now())
        notification.refresh_from_db()
        return Response(NotificationSerializer(notification).data)


def _preferences_body(owner: User) -> dict[str, Any]:
    stored = {p.category: p for p in NotificationPreference.objects.for_owner(owner)}
    prefs = []
    for category in Category.values:
        row = stored.get(category)
        prefs.append(
            {
                "category": category,
                "enabled": row.enabled if row else True,
                "min_priority": row.min_priority if row else "low",
            }
        )
    settings_row = NotificationSettings.objects.for_owner(owner).first()
    return {
        "preferences": prefs,
        "quiet_hours": {
            "start": settings_row.quiet_start if settings_row else None,
            "end": settings_row.quiet_end if settings_row else None,
            "critical_overrides_quiet": bool(
                settings_row and settings_row.critical_overrides_quiet
            ),
            "timezone": owner.timezone,
        },
    }


class NotificationPreferencesView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = PreferencesSerializer
    pagination_class = None

    @extend_schema(
        operation_id="notification_preferences_get",
        tags=[TAG],
        responses={200: PreferencesSerializer},
        description="Per-category switch and minimum priority, and quiet hours in the owner's "
        "local time. Critical notifications pass quiet hours only if the owner allows it.",
    )
    def get(self, request: Request) -> Response:
        return Response(PreferencesSerializer(_preferences_body(_user(request))).data)

    @extend_schema(
        operation_id="notification_preferences_put",
        tags=[TAG],
        request=PreferencesSerializer,
        responses={200: PreferencesSerializer, 400: ErrorEnvelopeSerializer},
        description="Replace what is sent; anything omitted stays as it was.",
    )
    def put(self, request: Request) -> Response:
        owner = _user(request)
        serializer = PreferencesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with transaction.atomic():
            for item in data.get("preferences", []):
                NotificationPreference.objects.update_or_create(
                    owner=owner,
                    category=item["category"],
                    defaults={"enabled": item["enabled"], "min_priority": item["min_priority"]},
                )
            if "quiet_hours" in data:
                quiet = data["quiet_hours"]
                NotificationSettings.objects.update_or_create(
                    owner=owner,
                    defaults={
                        "quiet_start": quiet["start"],
                        "quiet_end": quiet["end"],
                        "critical_overrides_quiet": quiet["critical_overrides_quiet"],
                    },
                )
        return Response(PreferencesSerializer(_preferences_body(owner)).data)
