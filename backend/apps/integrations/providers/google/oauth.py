"""Google OAuth 2.0 (authorization code with PKCE S256, offline access)."""

from __future__ import annotations

import urllib.parse

from django.conf import settings

from ..base import ProviderNotConfigured, ProviderUnavailable, TokenSet
from . import http

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105  # nosec B105 - public endpoint URL, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"


class GoogleOAuth:
    def __init__(self, opener: http.Opener | None = None) -> None:
        self._opener = opener

    @staticmethod
    def _credentials() -> tuple[str, str]:
        client_id = settings.GOOGLE_OAUTH_CLIENT_ID
        secret = settings.GOOGLE_OAUTH_CLIENT_SECRET
        if not client_id or not secret:
            raise ProviderNotConfigured("Google OAuth is not configured.")
        return client_id, secret

    def build_authorization_url(
        self, *, state: str, code_challenge: str, scopes: tuple[str, ...], redirect_uri: str
    ) -> str:
        client_id, _ = self._credentials()
        query = urllib.parse.urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(scopes),
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "access_type": "offline",
                "prompt": "consent",
                "include_granted_scopes": "true",
            }
        )
        return f"{AUTH_URL}?{query}"

    def _token_request(self, form: dict[str, str]) -> TokenSet:
        client_id, secret = self._credentials()
        body = http.call(
            "POST",
            TOKEN_URL,
            form={**form, "client_id": client_id, "client_secret": secret},
            opener=self._opener,
        )
        access = body.get("access_token")
        expires = body.get("expires_in")
        if not isinstance(access, str) or not access or not isinstance(expires, int):
            raise ProviderUnavailable("token response was incomplete")
        refresh = body.get("refresh_token")
        scope = body.get("scope")
        return TokenSet(
            access_token=access,
            refresh_token=refresh if isinstance(refresh, str) else "",
            expires_in=expires,
            scopes=tuple(scope.split()) if isinstance(scope, str) else (),
        )

    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> TokenSet:
        return self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": code_verifier,
                "redirect_uri": redirect_uri,
            }
        )

    def refresh(self, refresh_token: str) -> TokenSet:
        return self._token_request({"grant_type": "refresh_token", "refresh_token": refresh_token})

    def revoke(self, token: str) -> None:
        http.call("POST", REVOKE_URL, form={"token": token}, opener=self._opener)
