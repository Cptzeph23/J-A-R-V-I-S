"""Quiet hours: a daily window in the owner's local time, possibly crossing midnight."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo


def _local(now: datetime, zone: ZoneInfo) -> datetime:
    return now.astimezone(zone)


def is_quiet(now: datetime, zone: ZoneInfo, start: time | None, end: time | None) -> bool:
    """True when `now` falls in [start, end). Equal or missing bounds mean no quiet hours."""
    if start is None or end is None or start == end:
        return False
    current = _local(now, zone).time().replace(tzinfo=None)
    if start < end:
        return start <= current < end
    return current >= start or current < end


def quiet_ends_at(now: datetime, zone: ZoneInfo, start: time | None, end: time | None) -> datetime:
    """The next instant (UTC) at which quiet hours end. Only meaningful while `is_quiet`."""
    if start is None or end is None or start == end:
        return now
    local = _local(now, zone)
    candidate = datetime.combine(local.date(), end, tzinfo=zone)
    if candidate <= local:
        candidate = datetime.combine(local.date() + timedelta(days=1), end, tzinfo=zone)
    return candidate.astimezone(UTC)
