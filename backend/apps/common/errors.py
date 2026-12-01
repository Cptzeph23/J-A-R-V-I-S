"""Uniform error envelope: {"error": {"code", "message", "details", "request_id"}}."""

from __future__ import annotations

import math
from typing import Any

import structlog
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import RequestDataTooBig, TooManyFieldsSent
from django.core.signals import got_request_exception
from django.http import Http404, HttpRequest, JsonResponse
from rest_framework import exceptions as drf_exceptions
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import set_rollback

from .middleware import get_request_id

logger = structlog.get_logger(__name__)


class ApiError(drf_exceptions.APIException):
    """Base class for domain errors that map onto the documented envelope."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    default_code = "internal_error"
    default_detail = "An unexpected error occurred."

    def __init__(self, message: str | None = None, *, details: Any = None) -> None:
        super().__init__(detail=message)
        self.details = details


class ConflictError(ApiError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "conflict"
    default_detail = "The request conflicts with the current state."


class ApprovalRequiredError(ApiError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_code = "approval_required"
    default_detail = "This action requires approval."

    def __init__(self, approval_id: str, message: str | None = None) -> None:
        super().__init__(message, details={"approval_id": approval_id})


class ProviderError(ApiError):
    status_code = status.HTTP_502_BAD_GATEWAY
    default_code = "provider_error"
    default_detail = "An external provider failed."


class DegradedError(ApiError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "degraded"
    default_detail = "A required dependency is unavailable."


class ErrorBodySerializer(serializers.Serializer[Any]):
    """OpenAPI description of the envelope body."""

    code = serializers.CharField()
    message = serializers.CharField()
    details = serializers.JSONField(allow_null=True)
    request_id = serializers.CharField(allow_null=True)


class ErrorEnvelopeSerializer(serializers.Serializer[Any]):
    error = ErrorBodySerializer()


_GENERIC_CODES = {
    status.HTTP_400_BAD_REQUEST: "bad_request",
    status.HTTP_405_METHOD_NOT_ALLOWED: "method_not_allowed",
    status.HTTP_406_NOT_ACCEPTABLE: "not_acceptable",
    status.HTTP_415_UNSUPPORTED_MEDIA_TYPE: "unsupported_media_type",
}


def _plain(detail: Any) -> Any:
    """Convert DRF ErrorDetail structures into plain JSON-safe types."""
    if isinstance(detail, dict):
        return {str(k): _plain(v) for k, v in detail.items()}
    if isinstance(detail, list | tuple):
        return [_plain(v) for v in detail]
    return str(detail)


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details,
            "request_id": get_request_id(),
        }
    }


def _classify(exc: Exception) -> tuple[int, str, str, Any, dict[str, str]]:
    """Return (status, code, message, details, headers) for an exception."""
    headers: dict[str, str] = {}
    if isinstance(exc, Http404):
        exc = drf_exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = drf_exceptions.PermissionDenied()

    if isinstance(exc, RequestDataTooBig):
        return 413, "payload_too_large", "The request body is too large.", None, headers
    if isinstance(exc, TooManyFieldsSent):
        return 400, "validation_error", "The request has too many fields.", None, headers

    if isinstance(exc, drf_exceptions.ValidationError):
        return 400, "validation_error", "Request validation failed.", _plain(exc.detail), headers
    if isinstance(exc, drf_exceptions.NotAuthenticated | drf_exceptions.AuthenticationFailed):
        # DRF attaches the scheme challenge to the exception; a 401 must advertise it.
        challenge = getattr(exc, "auth_header", None)
        if challenge:
            headers["WWW-Authenticate"] = str(challenge)
        return 401, "unauthenticated", "Authentication is required or invalid.", None, headers
    if isinstance(exc, drf_exceptions.PermissionDenied):
        return 403, "forbidden", "You do not have permission to perform this action.", None, headers
    if isinstance(exc, drf_exceptions.NotFound):
        return 404, "not_found", "Resource not found.", None, headers
    if isinstance(exc, drf_exceptions.Throttled):
        details: dict[str, Any] | None = None
        wait: float | None = getattr(exc, "wait", None)
        if wait is not None:
            retry_after = math.ceil(wait)
            headers["Retry-After"] = str(retry_after)
            details = {"retry_after_seconds": retry_after}
        return 429, "rate_limited", "Too many requests.", details, headers
    if isinstance(exc, ApiError):
        return exc.status_code, str(exc.default_code), str(exc.detail), exc.details, headers
    if isinstance(exc, drf_exceptions.APIException):
        code = _GENERIC_CODES.get(exc.status_code, str(exc.get_codes()))
        return exc.status_code, code, str(exc.detail), None, headers
    return 500, "internal_error", "An unexpected error occurred.", None, headers


def api_exception_handler(exc: Exception, context: dict[str, Any]) -> Response:
    """DRF exception handler producing the documented envelope.

    Unhandled exceptions are logged with a traceback and returned as a generic 500;
    exception text is never exposed to the client.
    """
    status_code, code, message, details, headers = _classify(exc)
    if status_code == 500 and not isinstance(exc, ApiError):
        logger.error("unhandled_exception", exc_info=exc)
        got_request_exception.send(sender=None, request=context.get("request"))
    set_rollback()
    return Response(error_body(code, message, details), status=status_code, headers=headers)


def _json_error(status_code: int, code: str, message: str) -> JsonResponse:
    return JsonResponse(error_body(code, message), status=status_code)


def bad_request_view(request: HttpRequest, exception: Exception) -> JsonResponse:
    return _json_error(400, "bad_request", "Bad request.")


def permission_denied_view(request: HttpRequest, exception: Exception) -> JsonResponse:
    return _json_error(403, "forbidden", "You do not have permission to perform this action.")


def not_found_view(request: HttpRequest, exception: Exception) -> JsonResponse:
    return _json_error(404, "not_found", "Resource not found.")


def server_error_view(request: HttpRequest) -> JsonResponse:
    return _json_error(500, "internal_error", "An unexpected error occurred.")
