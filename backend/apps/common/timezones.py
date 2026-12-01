"""Small timestamp helpers shared by read models."""

from __future__ import annotations

from datetime import UTC, datetime


def iso_utc(value: datetime) -> str:
    """ISO 8601 in UTC with a `Z` suffix, the same shape DRF uses for datetime fields."""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
