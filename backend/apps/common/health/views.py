"""Liveness and readiness probes (no authentication, no sensitive detail)."""

from __future__ import annotations

from typing import Any

import redis
import structlog
from django.conf import settings
from django.db import connection
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

logger = structlog.get_logger(__name__)


class LiveSerializer(serializers.Serializer[Any]):
    status = serializers.CharField()


class ReadySerializer(serializers.Serializer[Any]):
    status = serializers.CharField()
    checks = serializers.DictField(child=serializers.CharField())


def check_database() -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return True
    except Exception:
        logger.warning("health_database_failed", exc_info=True)
        return False


def check_redis() -> bool:
    client: redis.Redis | None = None
    try:
        client = redis.Redis.from_url(
            settings.REDIS_URL, socket_connect_timeout=1, socket_timeout=1
        )
        return bool(client.ping())
    except Exception:
        logger.warning("health_redis_failed", exc_info=True)
        return False
    finally:
        if client is not None:
            client.close()


class _ProbeView(APIView):
    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]
    throttle_classes: list[Any] = []
    pagination_class = None


class LiveView(_ProbeView):
    @extend_schema(responses=LiveSerializer, auth=[], operation_id="health_live", tags=["health"])
    def get(self, request: Request) -> Response:
        return Response({"status": "ok"})


class ReadyView(_ProbeView):
    @extend_schema(
        responses={200: ReadySerializer, 503: ReadySerializer},
        auth=[],
        operation_id="health_ready",
        tags=["health"],
    )
    def get(self, request: Request) -> Response:
        checks = {
            "database": "ok" if check_database() else "unavailable",
            "redis": "ok" if check_redis() else "unavailable",
        }
        healthy = all(value == "ok" for value in checks.values())
        return Response(
            {"status": "ok" if healthy else "degraded", "checks": checks},
            status=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        )
