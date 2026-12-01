from __future__ import annotations

from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

import pytest

from apps.notifications.quiet_hours import is_quiet, quiet_ends_at

NAIROBI = ZoneInfo("Africa/Nairobi")  # UTC+3, no daylight saving
LONDON = ZoneInfo("Europe/London")


def utc(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


def test_overnight_window_wraps_midnight():
    start, end = time(22, 0), time(7, 0)
    assert is_quiet(utc(18, 20, 0), NAIROBI, start, end)  # 23:00 local
    assert is_quiet(utc(18, 3, 0), NAIROBI, start, end)  # 06:00 local
    assert not is_quiet(utc(18, 4, 0), NAIROBI, start, end)  # 07:00 local, end is exclusive
    assert not is_quiet(utc(18, 12, 0), NAIROBI, start, end)
    assert is_quiet(utc(18, 19, 0), NAIROBI, start, end)  # 22:00 local, start is inclusive


def test_same_day_window():
    start, end = time(13, 0), time(14, 0)
    assert is_quiet(utc(18, 10, 30), NAIROBI, start, end)
    assert not is_quiet(utc(18, 11, 0), NAIROBI, start, end)


@pytest.mark.parametrize(
    ("start", "end"), [(None, None), (time(9), None), (None, time(9)), (time(9), time(9))]
)
def test_missing_or_equal_bounds_mean_never_quiet(start, end):
    assert not is_quiet(utc(18, 12), NAIROBI, start, end)


def test_ends_at_is_the_next_local_end_time():
    start, end = time(22, 0), time(7, 0)
    assert quiet_ends_at(utc(18, 20), NAIROBI, start, end) == utc(19, 4)  # tomorrow 07:00 local
    assert quiet_ends_at(utc(18, 3), NAIROBI, start, end) == utc(18, 4)  # later today


def test_window_follows_the_zone_across_a_clock_change():
    # London leaves summer time on 2026-10-25: 22:00 local is 22:00 UTC afterwards, 21:00 before.
    start, end = time(22, 0), time(7, 0)
    before = datetime(2026, 10, 24, 21, 30, tzinfo=UTC)  # 22:30 BST
    after = datetime(2026, 10, 25, 21, 30, tzinfo=UTC)  # 21:30 GMT
    assert is_quiet(before, LONDON, start, end)
    assert not is_quiet(after, LONDON, start, end)
