"""The single entry point for writing audit entries.

Callers pass structured facts; this module redacts anything that looks like a secret
before it is persisted, so a careless caller cannot leak a token into the audit log.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from .models import AuditActor, AuditEntry

REDACTED = "[redacted]"
MAX_STRING_LENGTH = 500
MAX_DEPTH = 6

_ACTION_PATTERN = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)+$")
# Any key containing one of these fragments has its value replaced (fail-safe, so
# "tokens_used" is redacted too; rename the key if the number must be visible).
_SENSITIVE_FRAGMENTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "api_key",
    "apikey",
    "cookie",
    "credential",
    "otp",
    "private_key",
)


def _is_sensitive(key: str) -> bool:
    lowered = key.lower()
    return any(fragment in lowered for fragment in _SENSITIVE_FRAGMENTS)


def scrub(value: Any, _depth: int = 0) -> Any:
    """Return a JSON-safe copy of value with sensitive keys redacted."""
    if _depth >= MAX_DEPTH:
        return "[truncated]"
    if isinstance(value, dict):
        return {
            str(k): (REDACTED if _is_sensitive(str(k)) else scrub(v, _depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [scrub(v, _depth + 1) for v in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    text = str(value)
    return text if len(text) <= MAX_STRING_LENGTH else text[:MAX_STRING_LENGTH] + "..."


def _as_uuid(value: uuid.UUID | str | None) -> uuid.UUID | None:
    if value is None or isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def record(
    action: str,
    *,
    owner_id: uuid.UUID | str | None = None,
    actor: str = AuditActor.USER,
    target_type: str = "",
    target_id: uuid.UUID | str = "",
    device_id: uuid.UUID | str | None = None,
    ip: str | None = None,
    detail: dict[str, Any] | None = None,
) -> AuditEntry:
    """Persist one audit entry.

    `action` must look like `domain.event_name` (for example `auth.login_failed`).
    The write joins the caller's transaction if one is open; callers that must keep the
    entry even when they then raise must write it outside their atomic block.
    """
    if not _ACTION_PATTERN.match(action):
        raise ValueError(f"Invalid audit action {action!r}; use 'domain.event_name'.")
    if actor not in AuditActor.values:
        raise ValueError(f"Invalid audit actor {actor!r}.")
    return AuditEntry.objects.create(
        owner_id=_as_uuid(owner_id),
        actor=actor,
        action=action,
        target_type=target_type[:64],
        target_id=str(target_id)[:64],
        device_id=_as_uuid(device_id),
        ip=ip or None,
        detail=scrub(detail or {}),
    )
