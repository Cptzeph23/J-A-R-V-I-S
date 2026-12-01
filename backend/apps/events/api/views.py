from __future__ import annotations

import json
from typing import Any

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.common.errors import ApiError, ErrorEnvelopeSerializer

from .. import webhooks


class WebhookUnauthorizedError(ApiError):
    status_code = status.HTTP_401_UNAUTHORIZED
    default_code = "invalid_webhook_token"
    default_detail = "The webhook token is missing or wrong."


class WebhookView(APIView):
    """Provider webhooks. Authenticated by a shared token, not a bearer; a wrong or missing
    token is a 401 and nothing else about the request is looked at."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "webhook"

    @extend_schema(
        operation_id="webhooks_receive",
        tags=["events"],
        auth=[],
        request=OpenApiTypes.OBJECT,
        parameters=[OpenApiParameter("token", OpenApiTypes.STR, OpenApiParameter.QUERY)],
        responses={204: None, 401: ErrorEnvelopeSerializer, 404: ErrorEnvelopeSerializer},
        description="Google Pub/Sub push for Gmail. A valid message is acknowledged (204) whether "
        "it was new, a duplicate or about an unknown mailbox, so the provider stops redelivering.",
    )
    def post(self, request: Request, provider: str) -> Response:
        if provider not in webhooks.PROVIDERS:
            raise NotFound()
        if not webhooks.token_is_valid(request.query_params.get("token", "")):
            raise WebhookUnauthorizedError()
        raw: Any = request.body if len(request.body) <= webhooks.MAX_BODY_BYTES else b""
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        webhooks.handle_google_pubsub(body)
        return Response(status=status.HTTP_204_NO_CONTENT)
