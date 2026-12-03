"""TOTP second factor (RFC 6238) with single-use recovery codes.

Design rules (ADR-019):
- Implemented with the standard library (HMAC-SHA1, 6 digits, 30 s steps), so there is no new
  dependency to version or audit. SHA-1 is the algorithm every authenticator app supports; HMAC
  does not suffer from SHA-1's collision weakness.
- A code is accepted for the previous, current or next step (clock drift), and never twice:
  `last_used_step` only moves forward and is advanced under a row lock.
- Wrong codes feed the same per-account lockout as passwords, under a separate key, so brute
  forcing six digits is bounded to LOGIN_MAX_FAILURES attempts per lockout window.
- Recovery codes are 50 bits of randomness, stored as SHA-256 digests, each usable once.
- Every state change is audited; secrets and codes never appear in the audit detail.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING
from urllib.parse import quote

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed, Throttled

from apps.audit.recorder import record
from apps.common import secretbox
from apps.common.errors import ConflictError

from .. import lockout, tokens
from ..models import MfaCredential, MfaRecoveryCode, User

if TYPE_CHECKING:
    from .auth import TokenPair

STEP_SECONDS = 30
DIGITS = 6
SECRET_BYTES = 20  # 160 bits, the RFC 4226 recommendation
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no look-alike characters


def _context(owner_id: uuid.UUID) -> str:
    return f"mfa-secret:{owner_id}"


def lock_key(owner_id: uuid.UUID) -> str:
    return f"mfa:{owner_id}"


def _hotp(secret: bytes, counter: int) -> str:
    digest = hmac.new(secret, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def totp_at(secret: bytes, moment: datetime) -> str:
    """The code an authenticator shows at `moment`. Exposed for tests and drills."""
    return _hotp(secret, int(moment.timestamp()) // STEP_SECONDS)


def matching_step(secret: bytes, code: str, now: datetime) -> int | None:
    """The step the code belongs to (previous, current or next), or None."""
    if len(code) != DIGITS or not (code.isascii() and code.isdigit()):
        return None
    current = int(now.timestamp()) // STEP_SECONDS
    found: int | None = None
    for step in (current - 1, current, current + 1):
        # Compare every candidate so timing does not reveal which step matched.
        if hmac.compare_digest(_hotp(secret, step), code) and found is None:
            found = step
    return found


def _new_secret() -> bytes:
    return secrets.token_bytes(SECRET_BYTES)


def _b32(secret: bytes) -> str:
    return base64.b32encode(secret).decode().rstrip("=")


def _open_secret(credential: MfaCredential) -> bytes:
    text = secretbox.open_sealed(credential.secret_sealed, _context(credential.owner_id))
    return base64.b32decode(text + "=" * (-len(text) % 8))


def _normalize_code(code: str) -> str:
    return code.strip().replace(" ", "").replace("-", "").lower()


def _digest(code: str) -> str:
    return hashlib.sha256(_normalize_code(code).encode()).hexdigest()


def _new_recovery_code() -> str:
    raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
    return f"{raw[:5]}-{raw[5:]}"


def is_enabled(user: User) -> bool:
    return MfaCredential.objects.for_owner(user).filter(confirmed_at__isnull=False).exists()


@dataclass(frozen=True, slots=True)
class Status:
    enabled: bool
    enrollment_pending: bool
    recovery_codes_remaining: int


def status(user: User) -> Status:
    credential = MfaCredential.objects.for_owner(user).first()
    enabled = credential is not None and credential.confirmed_at is not None
    remaining = (
        MfaRecoveryCode.objects.for_owner(user).filter(used_at__isnull=True).count()
        if enabled
        else 0
    )
    return Status(enabled, credential is not None and not enabled, remaining)


@dataclass(frozen=True, slots=True)
class Enrollment:
    secret: str
    otpauth_uri: str


def begin_enrollment(user: User, *, ip: str | None = None) -> Enrollment:
    """Create (or replace) a pending credential and return the secret once."""
    if is_enabled(user):
        raise ConflictError("Two-factor authentication is already on.")
    secret = _new_secret()
    with transaction.atomic():
        MfaCredential.objects.for_owner(user).delete()
        MfaCredential.objects.create(
            owner=user,
            secret_sealed=secretbox.seal(_b32(secret), _context(user.id)),
        )
        record("auth.mfa_enrollment_started", owner_id=user.id, ip=ip)
    issuer = quote(settings.MFA_ISSUER, safe="")
    label = quote(f"{settings.MFA_ISSUER}:{user.email}", safe="")
    uri = (
        f"otpauth://totp/{label}?secret={_b32(secret)}&issuer={issuer}"
        f"&algorithm=SHA1&digits={DIGITS}&period={STEP_SECONDS}"
    )
    return Enrollment(_b32(secret), uri)


def _check_not_locked(user: User, ip: str | None) -> None:
    remaining = lockout.locked_seconds_remaining(lock_key(user.id))
    if remaining:
        record("auth.mfa_locked", owner_id=user.id, actor="system", ip=ip)
        raise Throttled(wait=float(remaining))


def _fail(user: User, ip: str | None, reason: str) -> AuthenticationFailed:
    failures = lockout.register_failure(lock_key(user.id))
    record(
        "auth.mfa_failed",
        owner_id=user.id,
        ip=ip,
        detail={"reason": reason, "consecutive_failures": failures},
    )
    return AuthenticationFailed("Invalid code.")


def _consume_totp(user: User, code: str, now: datetime, *, pending: bool = False) -> bool:
    """Accept a TOTP code once. The row lock makes two simultaneous submissions of the same
    code race to a single winner."""
    with transaction.atomic():
        credential = (
            MfaCredential.objects.for_owner(user)
            .select_for_update()
            .filter(confirmed_at__isnull=pending)
            .first()
        )
        if credential is None:
            return False
        step = matching_step(_open_secret(credential), _normalize_code(code), now)
        if step is None or step <= credential.last_used_step:
            return False
        credential.last_used_step = step
        credential.save(update_fields=["last_used_step", "updated_at"])
        return True


def _consume_recovery(user: User, code: str, now: datetime) -> bool:
    updated = (
        MfaRecoveryCode.objects.for_owner(user)
        .filter(code_hash=_digest(code), used_at__isnull=True)
        .update(used_at=now)
    )
    return updated == 1


def _issue_recovery_codes(user: User) -> list[str]:
    MfaRecoveryCode.objects.for_owner(user).delete()
    codes = [_new_recovery_code() for _ in range(settings.MFA_RECOVERY_CODE_COUNT)]
    MfaRecoveryCode.objects.bulk_create(
        [MfaRecoveryCode(owner=user, code_hash=_digest(c)) for c in codes]
    )
    return codes


def confirm_enrollment(
    user: User, *, code: str, ip: str | None = None, now: datetime | None = None
) -> list[str]:
    """Turn a pending credential on after the owner proves the app works. Returns the recovery
    codes, shown once."""
    moment = now or timezone.now()
    _check_not_locked(user, ip)
    if is_enabled(user):
        raise ConflictError("Two-factor authentication is already on.")
    if not MfaCredential.objects.for_owner(user).exists():
        raise ConflictError("Start enrolment first.")
    if not _consume_totp(user, code, moment, pending=True):
        raise _fail(user, ip, "enrollment_code")
    with transaction.atomic():
        MfaCredential.objects.for_owner(user).update(confirmed_at=moment)
        codes = _issue_recovery_codes(user)
        record("auth.mfa_enabled", owner_id=user.id, ip=ip)
    lockout.reset(lock_key(user.id))
    return codes


def verify_login(
    *, challenge: str, code: str, ip: str | None = None, now: datetime | None = None
) -> TokenPair:
    """Second step of login: a challenge token plus a TOTP or recovery code."""
    from . import auth

    moment = now or timezone.now()
    try:
        claims = tokens.decode_mfa_challenge(challenge)
    except tokens.TokenError as exc:
        raise AuthenticationFailed("Invalid or expired challenge.") from exc
    user = User.objects.filter(pk=claims.user_id, is_active=True).first()
    if user is None or not is_enabled(user):
        raise AuthenticationFailed("Invalid or expired challenge.")
    _check_not_locked(user, ip)

    if _consume_totp(user, code, moment):
        method = "totp"
    elif _consume_recovery(user, code, moment):
        method = "recovery_code"
    else:
        raise _fail(user, ip, "login_code")

    lockout.reset(lock_key(user.id))
    record("auth.mfa_succeeded", owner_id=user.id, ip=ip, detail={"method": method})
    raw_id = claims.device.get("id", "")
    return auth.complete_login(
        user,
        platform=claims.device["platform"],
        device_name=claims.device["name"],
        app_version=claims.device.get("app_version", ""),
        device_id=uuid.UUID(raw_id) if raw_id else None,
        ip=ip,
    )


def regenerate_recovery_codes(
    user: User, *, code: str, ip: str | None = None, now: datetime | None = None
) -> list[str]:
    moment = now or timezone.now()
    _check_not_locked(user, ip)
    if not is_enabled(user):
        raise ConflictError("Two-factor authentication is not on.")
    if not _consume_totp(user, code, moment):
        raise _fail(user, ip, "regenerate_code")
    with transaction.atomic():
        codes = _issue_recovery_codes(user)
        record("auth.mfa_recovery_codes_regenerated", owner_id=user.id, ip=ip)
    return codes


def disable(
    user: User, *, password: str, code: str, ip: str | None = None, now: datetime | None = None
) -> None:
    """Turning the factor off needs both the password and a current code."""
    moment = now or timezone.now()
    _check_not_locked(user, ip)
    if not is_enabled(user):
        raise ConflictError("Two-factor authentication is not on.")
    if not user.check_password(password):
        raise _fail(user, ip, "disable_password")
    if not (_consume_totp(user, code, moment) or _consume_recovery(user, code, moment)):
        raise _fail(user, ip, "disable_code")
    with transaction.atomic():
        MfaCredential.objects.for_owner(user).delete()
        MfaRecoveryCode.objects.for_owner(user).delete()
        record("auth.mfa_disabled", owner_id=user.id, ip=ip)
    lockout.reset(lock_key(user.id))
