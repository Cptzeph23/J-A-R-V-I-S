"""Firebase Cloud Messaging, HTTP v1 (service-account OAuth, no legacy server key).

STATUS: written from Google's documented REST shapes; NOT yet exercised against the live
service (this environment cannot reach it). Tests inject an opener. Send one real push to a
real device before relying on it.
"""

from __future__ import annotations

import json
import time
from typing import Any

import jwt
from django.conf import settings

from apps.integrations.providers.base import BadAuthorization, ProviderError
from apps.integrations.providers.google import http

from .base import (
    ProviderNotConfigured,
    ProviderRateLimited,
    ProviderUnavailable,
    PushMessage,
    PushRejected,
    PushTokenInvalid,
)

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105  # nosec B105 - public URL
SEND_URL = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"
_TOKEN_LIFETIME = 3000  # seconds; Google issues one hour
_cache: dict[str, Any] = {"token": "", "expires": 0.0}  # nosec B105


def _map_status(status: int, retry_after: str, error_name: str) -> ProviderError:
    if status == 404 or error_name == "UNREGISTERED":
        return PushTokenInvalid("token is no longer registered")
    if status == 400 and error_name == "INVALID_ARGUMENT":
        return PushTokenInvalid("token or message shape was refused")
    if status in {401, 403}:
        return BadAuthorization(f"credentials refused ({status})")
    if status == 429 or error_name == "QUOTA_EXCEEDED":
        seconds = int(retry_after) if retry_after.isdigit() else 0
        return ProviderRateLimited(min(seconds, 3600))
    if status >= 500:
        return ProviderUnavailable(f"provider error {status}")
    return PushRejected(f"message refused ({status})")


class FcmProvider:
    name = "fcm"

    def __init__(self, opener: http.Opener | None = None) -> None:
        self._opener = opener

    @staticmethod
    def _account() -> dict[str, str]:
        raw = settings.FCM_SERVICE_ACCOUNT_JSON
        if not raw or not settings.FCM_PROJECT_ID:
            raise ProviderNotConfigured("FCM is not configured.")
        try:
            account = json.loads(raw)
            return {"email": str(account["client_email"]), "key": str(account["private_key"])}
        except (ValueError, KeyError, TypeError):
            raise ProviderNotConfigured("FCM service account is unreadable.") from None

    def _access_token(self) -> str:
        now = time.time()
        if _cache["token"] and now < float(_cache["expires"]):
            return str(_cache["token"])
        account = self._account()
        assertion = jwt.encode(
            {
                "iss": account["email"],
                "scope": SCOPE,
                "aud": TOKEN_URL,
                "iat": int(now),
                "exp": int(now) + 3600,
            },
            account["key"],
            algorithm="RS256",
        )
        reply = http.call(
            "POST",
            TOKEN_URL,
            form={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
            opener=self._opener,
            error_mapper=lambda s, r, n: (
                BadAuthorization(f"token request refused ({s})")
                if s in {400, 401, 403}
                else _map_status(s, r, n)
            ),
        )
        token = reply.get("access_token")
        if not isinstance(token, str) or not token:
            raise ProviderUnavailable("token response had no access token")
        _cache.update(token=token, expires=now + _TOKEN_LIFETIME)
        return token

    def send(self, token: str, message: PushMessage) -> None:
        if not token:
            raise PushTokenInvalid("empty token")
        body: dict[str, Any] = {
            "token": token,
            "notification": {"title": message.title, "body": message.body},
            "data": dict(message.data),
            "android": {
                "priority": "HIGH" if message.high_priority else "NORMAL",
                **({"collapse_key": message.collapse_key} if message.collapse_key else {}),
            },
        }
        try:
            http.call(
                "POST",
                SEND_URL.format(project=settings.FCM_PROJECT_ID),
                bearer=self._access_token(),
                json_body={"message": body},
                opener=self._opener,
                error_mapper=_map_status,
            )
        except BadAuthorization:
            _cache.update(token="", expires=0.0)  # a rejected credential is fetched afresh  # nosec B106
            raise


def reset_token_cache() -> None:
    _cache.update(token="", expires=0.0)  # nosec B106
