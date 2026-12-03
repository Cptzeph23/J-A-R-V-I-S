"""IP-based throttles for unauthenticated auth endpoints (SRS-SEC-05)."""

from __future__ import annotations

from rest_framework.request import Request
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.common.http import client_ip


class _ClientIPThrottle(SimpleRateThrottle):
    def get_cache_key(self, request: Request, view: APIView) -> str:
        ident = client_ip(request._request) or "unknown"
        return self.cache_format % {"scope": self.scope, "ident": ident}


class LoginRateThrottle(_ClientIPThrottle):
    scope = "login"


class RefreshRateThrottle(_ClientIPThrottle):
    scope = "refresh"


class MfaRateThrottle(_ClientIPThrottle):
    scope = "mfa"
