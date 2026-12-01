from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from apps.notifications.planner import Plan, Preference, QuietHours, plan

NAIROBI = ZoneInfo("Africa/Nairobi")
DAY = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)  # 12:00 local
NIGHT = datetime(2026, 11, 18, 20, 0, tzinfo=UTC)  # 23:00 local
WINDOW = timedelta(minutes=10)
QUIET = QuietHours(time(22, 0), time(7, 0))


def decide(priority="normal", *, preference=None, quiet=None, now=DAY, last=None) -> Plan:
    return plan(
        priority=priority,
        preference=preference or Preference(),
        quiet=quiet or QuietHours(),
        now=now,
        zone=NAIROBI,
        last_sent_in_group=last,
        group_window=WINDOW,
    )


def test_plain_notification_is_sent():
    assert decide() == Plan("send")


def test_disabled_category_is_suppressed_with_the_reason():
    assert decide(preference=Preference(enabled=False)) == Plan("suppress", "category_disabled")


def test_below_minimum_priority_is_suppressed():
    verdict = decide("normal", preference=Preference(min_priority="high"))
    assert verdict == Plan("suppress", "below_min_priority")
    assert decide("high", preference=Preference(min_priority="high")).action == "send"


def test_quiet_hours_hold_until_they_end():
    verdict = decide("high", quiet=QUIET, now=NIGHT)
    assert verdict.action == "hold"
    assert verdict.reason == "quiet_hours"
    assert verdict.until == datetime(2026, 11, 19, 4, 0, tzinfo=UTC)  # 07:00 local


def test_critical_passes_quiet_hours_only_when_the_owner_allowed_it():
    assert decide("critical", quiet=QUIET, now=NIGHT).action == "hold"
    allowed = QuietHours(time(22, 0), time(7, 0), critical_overrides=True)
    assert decide("critical", quiet=allowed, now=NIGHT).action == "send"
    assert decide("high", quiet=allowed, now=NIGHT).action == "hold"


def test_a_second_notification_soon_after_the_first_is_held_for_grouping():
    last = DAY - timedelta(minutes=4)
    verdict = decide(last=last)
    assert verdict == Plan("hold", "grouped", last + WINDOW)


def test_grouping_window_expires_and_critical_is_never_delayed_by_it():
    assert decide(last=DAY - timedelta(minutes=11)).action == "send"
    assert decide("critical", last=DAY - timedelta(minutes=1)).action == "send"


def test_suppression_wins_over_holding():
    verdict = decide("low", preference=Preference(min_priority="high"), quiet=QUIET, now=NIGHT)
    assert verdict.action == "suppress"
