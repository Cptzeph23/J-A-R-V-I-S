from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import NotAuthenticated
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.errors import ErrorEnvelopeSerializer
from apps.common.http import client_ip

from ..authentication import AuthContext
from ..services import auth
from ..throttling import LoginRateThrottle, RefreshRateThrottle
from .serializers import LoginRequestSerializer, RefreshRequestSerializer, TokenResponseSerializer

_AUTH_ERRORS = {401: ErrorEnvelopeSerializer, 429: ErrorEnvelopeSerializer}


def _token_response(pair: auth.TokenPair) -> Response:
    context = {"current_device_id": pair.device.id}
    return Response(TokenResponseSerializer(pair, context=context).data)


class LoginView(APIView):
    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [LoginRateThrottle]

    @extend_schema(
        operation_id="auth_login",
        tags=["auth"],
        auth=[],
        request=LoginRequestSerializer,
        responses={200: TokenResponseSerializer, 400: ErrorEnvelopeSerializer, **_AUTH_ERRORS},
    )
    def post(self, request: Request) -> Response:
        serializer = LoginRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        device = data["device"]
        pair = auth.login(
            email=data["email"],
            password=data["password"],
            platform=device["platform"],
            device_name=device["name"],
            app_version=device["app_version"],
            device_id=device.get("id"),
            ip=client_ip(request._request),
        )
        return _token_response(pair)


class RefreshView(APIView):
    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [RefreshRateThrottle]

    @extend_schema(
        operation_id="auth_refresh",
        tags=["auth"],
        auth=[],
        request=RefreshRequestSerializer,
        responses={200: TokenResponseSerializer, 400: ErrorEnvelopeSerializer, **_AUTH_ERRORS},
    )
    def post(self, request: Request) -> Response:
        serializer = RefreshRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        pair = auth.refresh(
            refresh_token=serializer.validated_data["refresh_token"],
            ip=client_ip(request._request),
        )
        return _token_response(pair)


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="auth_logout",
        tags=["auth"],
        request=None,
        responses={204: None, 401: ErrorEnvelopeSerializer},
        description="Revokes the calling device's session.",
    )
    def post(self, request: Request) -> Response:
        context = request.auth
        if not isinstance(context, AuthContext):
            # Unreachable while JWTAuthentication is the only authenticator; fail closed
            # instead of asserting, because asserts are stripped under `python -O`.
            raise NotAuthenticated
        auth.logout(device=context.device, ip=client_ip(request._request))
        return Response(status=status.HTTP_204_NO_CONTENT)
