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
from ..models import User
from ..services import auth, mfa
from ..throttling import LoginRateThrottle, MfaRateThrottle, RefreshRateThrottle
from .serializers import (
    LoginRequestSerializer,
    MfaChallengeResponseSerializer,
    MfaCodeRequestSerializer,
    MfaDisableRequestSerializer,
    MfaEnrollmentSerializer,
    MfaRecoveryCodesSerializer,
    MfaStatusSerializer,
    MfaVerifyRequestSerializer,
    RefreshRequestSerializer,
    TokenResponseSerializer,
)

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
        description=(
            "Returns 200 with a session. If the owner has two-factor authentication on, returns "
            "202 with an `mfa_token` instead; send it to `/auth/mfa/verify` with a code."
        ),
        responses={
            200: TokenResponseSerializer,
            202: MfaChallengeResponseSerializer,
            400: ErrorEnvelopeSerializer,
            **_AUTH_ERRORS,
        },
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
        if isinstance(pair, auth.MfaChallenge):
            return Response(
                MfaChallengeResponseSerializer(
                    {
                        "mfa_required": True,
                        "mfa_token": pair.token,
                        "mfa_expires_at": pair.expires_at,
                    }
                ).data,
                status=status.HTTP_202_ACCEPTED,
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


def _caller(request: Request) -> User:
    user = request.user
    if not isinstance(user, User):
        raise NotAuthenticated
    return user


class MfaVerifyView(APIView):
    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [MfaRateThrottle]

    @extend_schema(
        operation_id="auth_mfa_verify",
        tags=["auth"],
        auth=[],
        request=MfaVerifyRequestSerializer,
        responses={200: TokenResponseSerializer, 400: ErrorEnvelopeSerializer, **_AUTH_ERRORS},
        description="Second step of login: the challenge token and a code.",
    )
    def post(self, request: Request) -> Response:
        serializer = MfaVerifyRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        pair = mfa.verify_login(
            challenge=serializer.validated_data["mfa_token"],
            code=serializer.validated_data["code"],
            ip=client_ip(request._request),
        )
        return _token_response(pair)


class MfaStatusView(APIView):
    @extend_schema(
        operation_id="auth_mfa_status",
        tags=["auth"],
        responses={200: MfaStatusSerializer, 401: ErrorEnvelopeSerializer},
    )
    def get(self, request: Request) -> Response:
        return Response(MfaStatusSerializer(mfa.status(_caller(request))).data)


class MfaEnrollView(APIView):
    throttle_classes = [MfaRateThrottle]

    @extend_schema(
        operation_id="auth_mfa_enroll",
        tags=["auth"],
        request=None,
        responses={200: MfaEnrollmentSerializer, 409: ErrorEnvelopeSerializer, **_AUTH_ERRORS},
        description="Starts enrolment and returns the secret once. Not active until confirmed.",
    )
    def post(self, request: Request) -> Response:
        enrollment = mfa.begin_enrollment(_caller(request), ip=client_ip(request._request))
        return Response(MfaEnrollmentSerializer(enrollment).data)


class MfaConfirmView(APIView):
    throttle_classes = [MfaRateThrottle]

    @extend_schema(
        operation_id="auth_mfa_confirm",
        tags=["auth"],
        request=MfaCodeRequestSerializer,
        responses={
            200: MfaRecoveryCodesSerializer,
            400: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            **_AUTH_ERRORS,
        },
        description="Turns two-factor on after a first valid code. Returns recovery codes once.",
    )
    def post(self, request: Request) -> Response:
        serializer = MfaCodeRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        codes = mfa.confirm_enrollment(
            _caller(request), code=serializer.validated_data["code"], ip=client_ip(request._request)
        )
        return Response({"recovery_codes": codes})


class MfaRecoveryCodesView(APIView):
    throttle_classes = [MfaRateThrottle]

    @extend_schema(
        operation_id="auth_mfa_recovery_codes",
        tags=["auth"],
        request=MfaCodeRequestSerializer,
        responses={
            200: MfaRecoveryCodesSerializer,
            400: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            **_AUTH_ERRORS,
        },
        description="Replaces all recovery codes (old ones stop working). Needs a current code.",
    )
    def post(self, request: Request) -> Response:
        serializer = MfaCodeRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        codes = mfa.regenerate_recovery_codes(
            _caller(request), code=serializer.validated_data["code"], ip=client_ip(request._request)
        )
        return Response({"recovery_codes": codes})


class MfaDisableView(APIView):
    throttle_classes = [MfaRateThrottle]

    @extend_schema(
        operation_id="auth_mfa_disable",
        tags=["auth"],
        request=MfaDisableRequestSerializer,
        responses={
            204: None,
            400: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
            **_AUTH_ERRORS,
        },
        description="Turns two-factor off. Needs the password and a current or recovery code.",
    )
    def post(self, request: Request) -> Response:
        serializer = MfaDisableRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        mfa.disable(
            _caller(request),
            password=serializer.validated_data["password"],
            code=serializer.validated_data["code"],
            ip=client_ip(request._request),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
