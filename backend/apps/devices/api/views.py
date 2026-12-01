from __future__ import annotations

from typing import Any

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView, ListAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.authentication import AuthContext
from apps.common.errors import ErrorEnvelopeSerializer
from apps.common.http import client_ip
from apps.common.permissions import IsObjectOwner, OwnerScopedQuerysetMixin

from ..models import Device
from ..services import push, sessions
from .serializers import DeviceSerializer, DeviceUpdateSerializer, PushTokenSerializer


def _current_device_id(request: Request) -> Any:
    auth = request.auth
    return auth.device.id if isinstance(auth, AuthContext) else None


class DeviceListView(OwnerScopedQuerysetMixin, ListAPIView):  # type: ignore[type-arg]
    serializer_class = DeviceSerializer
    queryset = Device.objects.all()

    def get_queryset(self) -> Any:
        queryset = super().get_queryset()
        include_revoked = self.request.query_params.get("include_revoked", "").lower()
        if include_revoked not in {"1", "true"}:
            queryset = queryset.filter(revoked_at__isnull=True)
        return queryset

    def get_serializer_context(self) -> dict[str, Any]:
        context = dict(super().get_serializer_context())
        context["current_device_id"] = _current_device_id(self.request)
        return context

    @extend_schema(
        operation_id="devices_list",
        tags=["devices"],
        parameters=[
            OpenApiParameter("include_revoked", bool, description="Include revoked devices.")
        ],
    )
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)


class DeviceDetailView(OwnerScopedQuerysetMixin, GenericAPIView):  # type: ignore[type-arg]
    serializer_class = DeviceSerializer
    queryset = Device.objects.all()
    permission_classes = [IsAuthenticated, IsObjectOwner]
    pagination_class = None

    @extend_schema(
        operation_id="devices_update",
        tags=["devices"],
        request=DeviceUpdateSerializer,
        responses={200: DeviceSerializer, 404: ErrorEnvelopeSerializer},
    )
    def patch(self, request: Request, pk: str) -> Response:
        device = self.get_object()
        serializer = DeviceUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sessions.rename_device(
            device, name=serializer.validated_data["name"], ip=client_ip(request._request)
        )
        context = {"current_device_id": _current_device_id(request)}
        return Response(DeviceSerializer(device, context=context).data)

    @extend_schema(
        operation_id="devices_revoke",
        tags=["devices"],
        responses={204: None, 404: ErrorEnvelopeSerializer},
        description="Revoke a device: its tokens stop working immediately. Idempotent.",
    )
    def delete(self, request: Request, pk: str) -> Response:
        device = self.get_object()
        sessions.revoke_device(
            device, actor_device_id=_current_device_id(request), ip=client_ip(request._request)
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class DevicePushTokenView(OwnerScopedQuerysetMixin, GenericAPIView):  # type: ignore[type-arg]
    serializer_class = PushTokenSerializer
    queryset = Device.objects.all()
    permission_classes = [IsAuthenticated, IsObjectOwner]
    pagination_class = None

    def _device(self) -> Device:
        device: Device = self.get_object()
        if device.revoked_at is not None:
            from django.http import Http404

            raise Http404
        return device

    @extend_schema(
        operation_id="devices_push_token_register",
        tags=["devices"],
        request=PushTokenSerializer,
        responses={
            200: DeviceSerializer,
            400: ErrorEnvelopeSerializer,
            404: ErrorEnvelopeSerializer,
        },
        description="Register the push token of this device. The token is stored encrypted and "
        "is never returned. Registering the same token again is harmless.",
    )
    def post(self, request: Request, pk: str) -> Response:
        device = self._device()
        serializer = PushTokenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        push.register(
            device,
            provider=serializer.validated_data["provider"],
            token=serializer.validated_data["token"],
            ip=client_ip(request._request),
        )
        context = {"current_device_id": _current_device_id(request)}
        return Response(DeviceSerializer(device, context=context).data)

    @extend_schema(
        operation_id="devices_push_token_remove",
        tags=["devices"],
        responses={204: None, 404: ErrorEnvelopeSerializer},
        description="Stop push notifications to this device. Idempotent.",
    )
    def delete(self, request: Request, pk: str) -> Response:
        push.clear(self._device(), ip=client_ip(request._request))
        return Response(status=status.HTTP_204_NO_CONTENT)
