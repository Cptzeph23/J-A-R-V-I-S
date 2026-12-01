"""SRS-DSH-01: daily boundaries follow the owner's timezone, not the server's."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from apps.dashboard.ranges import MAX_RANGE_DAYS, RangeError, parse_zone, resolve_range

NAIROBI = parse_zone("Africa/Nairobi", "UTC")
NEW_YORK = parse_zone("America/New_York", "UTC")
NOW = datetime(2026, 10, 27, 9, 30, tzinfo=UTC)  # a Tuesday


def _range(preset: str | None, zone=NAIROBI, **kw):
    return resolve_range(
        preset, date_from=kw.get("date_from"), date_to=kw.get("date_to"), zone=zone, now=NOW
    )


def test_today_is_the_local_calendar_day_not_the_utc_day():
    late = datetime(2026, 10, 27, 22, 30, tzinfo=UTC)  # 01:30 on the 28th in Nairobi
    rng = resolve_range(None, date_from=None, date_to=None, zone=NAIROBI, now=late)
    assert rng.first == rng.last == date(2026, 10, 28)
    assert rng.start_utc == datetime(2026, 10, 27, 21, 0, tzinfo=UTC)
    assert rng.end_utc == datetime(2026, 10, 28, 21, 0, tzinfo=UTC)


def test_week_is_monday_to_sunday_and_month_is_the_whole_month():
    week = _range("week")
    assert (week.first, week.last) == (date(2026, 10, 26), date(2026, 11, 1))
    month = _range("month")
    assert (month.first, month.last) == (date(2026, 10, 1), date(2026, 10, 31))
    assert len(month.days) == 31


@pytest.mark.parametrize(
    ("today", "last"),
    [
        (datetime(2026, 12, 15, tzinfo=UTC), date(2026, 12, 31)),
        (datetime(2028, 2, 10, tzinfo=UTC), date(2028, 2, 29)),  # leap year
        (datetime(2027, 2, 10, tzinfo=UTC), date(2027, 2, 28)),
    ],
)
def test_month_end_handles_december_and_leap_years(today, last):
    rng = resolve_range("month", date_from=None, date_to=None, zone=NAIROBI, now=today)
    assert rng.last == last


def test_a_daylight_saving_day_is_25_hours_long():
    rng = resolve_range(
        "custom", date_from="2026-11-01", date_to="2026-11-01", zone=NEW_YORK, now=NOW
    )
    assert rng.end_utc - rng.start_utc == timedelta(hours=25)
    spring = resolve_range(
        "custom", date_from="2026-03-08", date_to="2026-03-08", zone=NEW_YORK, now=NOW
    )
    assert spring.end_utc - spring.start_utc == timedelta(hours=23)


def test_to_dict_reports_local_offsets_and_the_last_second_of_the_range():
    body = _range("today").to_dict()
    assert body["from"] == "2026-10-27T00:00:00+03:00"
    assert body["to"] == "2026-10-27T23:59:59+03:00"
    assert body["timezone"] == "Africa/Nairobi"
    assert (body["from_date"], body["to_date"]) == ("2026-10-27", "2026-10-27")


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [
        ({"preset": "fortnight"}, "range"),
        ({"preset": "custom"}, "from"),
        ({"preset": "custom", "date_from": "2026-10-01"}, "to"),
        ({"preset": "custom", "date_from": "10/01/2026", "date_to": "2026-10-02"}, "from"),
        ({"preset": "custom", "date_from": "2026-10-05", "date_to": "2026-10-01"}, "from"),
        ({"preset": "custom", "date_from": "2024-01-01", "date_to": "2026-10-01"}, "to"),
    ],
)
def test_invalid_ranges_name_the_offending_field(kwargs, field):
    with pytest.raises(RangeError) as caught:
        _range(**kwargs)
    assert caught.value.field == field


def test_range_length_limit_is_inclusive():
    ok = _range("custom", date_from="2026-01-01", date_to="2026-12-31")
    assert len(ok.days) <= MAX_RANGE_DAYS
    with pytest.raises(RangeError):
        _range("custom", date_from="2025-01-01", date_to="2026-01-02")


@pytest.mark.parametrize("name", ["Not/AZone", "../etc/passwd", "A" * 80, "UTC;drop", "a b"])
def test_unknown_or_hostile_timezone_names_are_rejected(name):
    with pytest.raises(RangeError):
        parse_zone(name, "UTC")


def test_blank_timezone_falls_back_to_the_default():
    assert parse_zone("", "Africa/Nairobi").key == "Africa/Nairobi"
    assert parse_zone(None, "UTC").key == "UTC"
