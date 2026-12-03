"""Access-token (JWT) and refresh-token primitives. No database access in this module."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from django.conf import settings

ALGORITHM = "HS256"
TOKEN_TYPE = "access"  # noqa: S105  # nosec B105 (a label, not a credential)
MFA_TOKEN_TYPE = "mfa"  # noqa: S105  # nosec B105 (a label, not a credential)
_REQUIRED_CLAIMS = ["exp", "iat", "sub", "jti", "did", "typ"]


class TokenError(Exception):
    """The presented access token is missing, malformed, expired, or otherwise invalid."""


@dataclass(frozen=True, slots=True)
class AccessClaims:
    user_id: uuid.UUID
    device_id: uuid.UUID
    jti: str
    expires_at: datetime


def issue_access_token(
    *, user_id: uuid.UUID, device_id: uuid.UUID, now: datetime | None = None
) -> tuple[str, datetime]:
    """Return (encoded JWT, expiry). `now` exists so tests can mint expired tokens."""
    issued = now or datetime.now(UTC)
    expires = issued + timedelta(seconds=settings.ACCESS_TOKEN_LIFETIME_SECONDS)
    payload = {
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "sub": str(user_id),
        "did": str(device_id),
        "jti": uuid.uuid4().hex,
        "typ": TOKEN_TYPE,
        "iat": int(issued.timestamp()),
        "exp": int(expires.timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SIGNING_KEY, algorithm=ALGORITHM), expires


def decode_access_token(token: str) -> AccessClaims:
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SIGNING_KEY,
            algorithms=[ALGORITHM],  # explicit allow-list: never trust the token's own alg
            audience=settings.JWT_AUDIENCE,
            issuer=settings.JWT_ISSUER,
            options={"require": _REQUIRED_CLAIMS},
        )
        if payload["typ"] != TOKEN_TYPE:
            raise TokenError("Wrong token type.")
        return AccessClaims(
            user_id=uuid.UUID(payload["sub"]),
            device_id=uuid.UUID(payload["did"]),
            jti=str(payload["jti"]),
            expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=UTC),
        )
    except TokenError:
        raise
    except (jwt.PyJWTError, ValueError, KeyError, TypeError) as exc:
        raise TokenError("Invalid access token.") from exc


def new_refresh_secret() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_secret(secret: str) -> str:
    """SHA-256 is appropriate here: the secret is 384 bits of randomness, not a password."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class MfaChallengeClaims:
    user_id: uuid.UUID
    device: dict[str, str]
    expires_at: datetime


def issue_mfa_challenge(
    *, user_id: uuid.UUID, device: dict[str, str], now: datetime | None = None
) -> tuple[str, datetime]:
    """A short-lived token proving the password was right. It carries no `did` claim, so it
    can never pass as an access token, and it grants nothing except the right to submit a code."""
    issued = now or datetime.now(UTC)
    expires = issued + timedelta(seconds=settings.MFA_CHALLENGE_SECONDS)
    payload = {
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "sub": str(user_id),
        "jti": uuid.uuid4().hex,
        "typ": MFA_TOKEN_TYPE,
        "dev": device,
        "iat": int(issued.timestamp()),
        "exp": int(expires.timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SIGNING_KEY, algorithm=ALGORITHM), expires


def decode_mfa_challenge(token: str) -> MfaChallengeClaims:
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SIGNING_KEY,
            algorithms=[ALGORITHM],
            audience=settings.JWT_AUDIENCE,
            issuer=settings.JWT_ISSUER,
            options={"require": ["exp", "iat", "sub", "jti", "typ", "dev"]},
        )
        if payload["typ"] != MFA_TOKEN_TYPE or not isinstance(payload["dev"], dict):
            raise TokenError("Wrong token type.")
        return MfaChallengeClaims(
            user_id=uuid.UUID(payload["sub"]),
            device={str(k): str(v) for k, v in payload["dev"].items()},
            expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=UTC),
        )
    except TokenError:
        raise
    except (jwt.PyJWTError, ValueError, KeyError, TypeError) as exc:
        raise TokenError("Invalid challenge token.") from exc
