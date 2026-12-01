"""The notification planner: one pure decision per notification.

Order of checks: the owner's per-category switch and minimum priority, then quiet hours
(critical gets through only if the owner explicitly allowed it, SRS-NTF-01), then the grouping
cooldown (a second notification of one kind soon after the first is held and merged).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from .models import PRIORITY_ORDER
from .quiet_hours import is_quiet, quiet_ends_at


@dataclass(frozen=True, slots=True)
class Preference:
    enabled: bool = True
    min_priority: str = "low"


@dataclass(frozen=True, slots=True)
class QuietHours:
    start: time | None = None
    end: time | None = None
    critical_overrides: bool = False


@dataclass(frozen=True, slots=True)
class Plan:
    action: Literal["send", "hold", "suppress"]
    reason: str = ""
    until: datetime | None = None


def plan(
    *,
    priority: str,
    preference: Preference,
    quiet: QuietHours,
    now: datetime,
    zone: ZoneInfo,
    last_sent_in_group: datetime | None,
    group_window: timedelta,
) -> Plan:
    if not preference.enabled:
        return Plan("suppress", "category_disabled")
    if PRIORITY_ORDER[priority] < PRIORITY_ORDER[preference.min_priority]:
        return Plan("suppress", "below_min_priority")

    critical_passes = priority == "critical" and quiet.critical_overrides
    if not critical_passes and is_quiet(now, zone, quiet.start, quiet.end):
        return Plan("hold", "quiet_hours", quiet_ends_at(now, zone, quiet.start, quiet.end))

    if (
        priority != "critical"
        and last_sent_in_group is not None
        and now < last_sent_in_group + group_window
    ):
        return Plan("hold", "grouped", last_sent_in_group + group_window)
    return Plan("send")
