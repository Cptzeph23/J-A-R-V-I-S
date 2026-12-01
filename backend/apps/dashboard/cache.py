"""Short-lived cache for dashboard cards.

Keys carry the owner's data version (`apps.common.datastamp`), so any write that touches
dashboard inputs invalidates that owner's cards immediately; the 60 second TTL only bounds how
stale a card can get from things that have no write to hook (for example the passage of time
inside a "today" range). Owners never share keys. Cache failures degrade to computing.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from typing import Any

import structlog
from django.core.cache import cache

from apps.common import datastamp

logger = structlog.get_logger(__name__)

TTL_SECONDS = 60


def _key(owner_id: uuid.UUID, name: str, params: dict[str, Any], version: int) -> str:
    digest = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:32]
    return f"dash:{owner_id}:{version}:{name}:{digest}"


def cached_card(
    owner_id: uuid.UUID,
    name: str,
    params: dict[str, Any],
    compute: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """Return a JSON-ready card, from cache when a fresh one exists.

    `compute` must return plain JSON types (ISO strings, not datetimes).
    """
    version = datastamp.current(owner_id)
    key = _key(owner_id, name, params, version)
    try:
        hit = cache.get(key)
    except Exception:
        logger.warning("dashboard_cache_read_failed", card=name)
        return compute()
    if isinstance(hit, dict):
        return hit
    value = compute()
    try:
        cache.set(key, value, TTL_SECONDS)
    except Exception:
        logger.warning("dashboard_cache_write_failed", card=name)
    return value
