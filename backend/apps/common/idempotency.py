"""Idempotency-Key support for mutating endpoints (docs/06-api-contracts.md section 1).

Contract:
- The client sends `Idempotency-Key: <8-128 chars of A-Z a-z 0-9 . _ ~ ->` on a marked POST.
- The first request runs the handler. If it succeeds (2xx) the response is stored.
- A retry with the same key and an identical request replays the stored response with
  `Idempotent-Replay: true` and does NOT run the handler again.
- The same key with a different request (method, path, query, content type or body) is a
  409 `idempotency_conflict`; the key is never silently reinterpreted.
- Failed requests (any exception, or a non-2xx response) store nothing and roll back the
  handler's database writes, so the client can fix the problem and retry with the same key.
- Keys are scoped per owner and per endpoint scope.

The claim, the handler's effects and the stored response share one database transaction.
Concurrent requests with the same key serialise on the unique index: the loser waits for
the winner to commit, then replays its response (or runs normally if the winner failed).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.response import Response

from .errors import ConflictError
from .models import IdempotencyKey

HEADER = "Idempotency-Key"
REPLAY_HEADER = "Idempotent-Replay"
KEY_PATTERN = re.compile(r"[A-Za-z0-9._~-]{8,128}")
TTL = timedelta(hours=24)


class _NotSuccessful(Exception):
    """Carries a non-2xx response out of the transaction so its effects are rolled back."""

    def __init__(self, response: Response) -> None:
        super().__init__()
        self.response = response


class IdempotencyConflictError(ConflictError):
    default_code = "idempotency_conflict"
    default_detail = "This Idempotency-Key was already used with a different request."


def read_key(request: Request) -> str:
    key = request.headers.get(HEADER, "")
    if not key:
        raise ValidationError({HEADER: ["This header is required."]})
    if not KEY_PATTERN.fullmatch(key):
        raise ValidationError(
            {HEADER: ["Use 8 to 128 characters from A-Z, a-z, 0-9, '.', '_', '~' and '-'."]}
        )
    return key


def request_fingerprint(request: Request) -> str:
    """Hash of everything that defines 'the same request'. Must run before request.data."""
    raw = request._request.body
    query = "&".join(sorted(filter(None, request._request.META.get("QUERY_STRING", "").split("&"))))
    digest = hashlib.sha256()
    for part in (
        request.method or "",
        request.path,
        query,
        request.content_type or "",
    ):
        digest.update(part.encode("utf-8"))
        digest.update(b"\x1f")
    digest.update(raw)
    return digest.hexdigest()


def _jsonable(data: Any) -> Any:
    """Round-trip through DRF's encoder so UUIDs, dates and Decimals become JSON types."""
    return json.loads(JSONRenderer().render(data))


def _find(owner_id: uuid.UUID, scope: str, key: str) -> IdempotencyKey | None:
    return (
        IdempotencyKey.objects.select_for_update()
        .filter(owner_id=owner_id, endpoint=scope, key=key)
        .first()
    )


def _replay(row: IdempotencyKey) -> Response:
    return Response(row.response_body, status=row.response_status, headers={REPLAY_HEADER: "true"})


def execute_idempotent(
    request: Request,
    *,
    scope: str,
    handler: Callable[[], Response],
    now: datetime | None = None,
) -> Response:
    """Run `handler` at most once per (owner, scope, key). See the module docstring."""
    key = read_key(request)
    fingerprint = request_fingerprint(request)
    moment = now or timezone.now()
    owner_id = uuid.UUID(str(request.user.pk))  # views using this require authentication

    try:
        return _run(request, scope, key, fingerprint, moment, owner_id, handler)
    except _NotSuccessful as outcome:
        return outcome.response


def _run(
    request: Request,
    scope: str,
    key: str,
    fingerprint: str,
    moment: datetime,
    owner_id: uuid.UUID,
    handler: Callable[[], Response],
) -> Response:
    with transaction.atomic():
        row = _find(owner_id, scope, key)
        if row is not None and row.expires_at <= moment:
            row.delete()
            row = None
        if row is None:
            try:
                with transaction.atomic():
                    placeholder = IdempotencyKey.objects.create(
                        owner_id=owner_id,
                        endpoint=scope,
                        key=key,
                        request_hash=fingerprint,
                        response_status=0,
                        expires_at=moment + TTL,
                    )
            except IntegrityError:
                # Lost a race: the winner has committed by now, so its row is visible.
                row = _find(owner_id, scope, key)
                if row is None:  # winner rolled back and was cleaned up; let the caller retry
                    raise ConflictError("Concurrent request; please retry.") from None
            else:
                response = handler()
                if not 200 <= response.status_code < 300:
                    raise _NotSuccessful(response)  # rolls back the handler's writes as well
                placeholder.response_status = response.status_code
                placeholder.response_body = _jsonable(response.data)
                placeholder.save(update_fields=["response_status", "response_body", "updated_at"])
                return response
        if row.request_hash != fingerprint:
            raise IdempotencyConflictError
        return _replay(row)


def purge_expired(now: datetime | None = None) -> int:
    """Delete expired keys. Returns the number removed. Scheduled by Phase 14 operations."""
    deleted, _ = IdempotencyKey.objects.filter(expires_at__lte=now or timezone.now()).delete()
    return deleted
