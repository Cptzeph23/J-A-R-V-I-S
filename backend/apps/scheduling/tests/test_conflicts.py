from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apps.scheduling import conflicts
from apps.scheduling.conflicts import Span

BASE = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)


def span(key: str, start_min: int, end_min: int, blocks: bool = True) -> Span:
    return Span(key, BASE + timedelta(minutes=start_min), BASE + timedelta(minutes=end_min), blocks)


def at(minutes: int) -> datetime:
    return BASE + timedelta(minutes=minutes)


def test_back_to_back_events_do_not_conflict():
    assert conflicts.conflicts_with([span("a", 0, 60)], at(60), at(90)) == []


def test_overlap_by_a_minute_conflicts():
    assert [s.key for s in conflicts.conflicts_with([span("a", 0, 60)], at(59), at(90))] == ["a"]


def test_non_blocking_and_zero_length_events_never_conflict():
    spans = [span("free", 0, 120, blocks=False), span("point", 30, 30)]
    assert conflicts.conflicts_with(spans, at(10), at(100)) == []
    assert conflicts.conflicting_pairs(spans) == []


def test_empty_or_reversed_proposal_has_no_conflicts():
    assert conflicts.conflicts_with([span("a", 0, 60)], at(30), at(30)) == []
    assert conflicts.conflicts_with([span("a", 0, 60)], at(40), at(30)) == []


def test_pairs_are_found_in_start_order_and_stop_early():
    spans = [span("c", 200, 260), span("a", 0, 60), span("b", 30, 90)]
    pairs = conflicts.conflicting_pairs(spans)
    assert [(x.key, y.key) for x, y in pairs] == [("a", "b")]


def test_a_long_event_conflicts_with_each_event_inside_it():
    spans = [span("long", 0, 300), span("x", 10, 20), span("y", 100, 110)]
    assert {(a.key, b.key) for a, b in conflicts.conflicting_pairs(spans)} == {
        ("long", "x"),
        ("long", "y"),
    }


def test_busy_minutes_counts_overlapping_time_once():
    spans = [span("a", 0, 60), span("b", 30, 90), span("c", 120, 150)]
    assert conflicts.busy_minutes(spans, at(0), at(600)) == 120


def test_busy_minutes_clips_to_the_window():
    assert conflicts.busy_minutes([span("a", -30, 30)], at(0), at(600)) == 30


def test_free_windows_respect_the_minimum_length():
    spans = [span("a", 0, 60), span("b", 80, 120)]
    assert conflicts.free_windows(spans, at(0), at(180), min_minutes=30) == [(at(120), at(180))]
    assert conflicts.free_windows(spans, at(0), at(180), min_minutes=15) == [
        (at(60), at(80)),
        (at(120), at(180)),
    ]


def test_free_windows_of_an_empty_day_is_the_whole_window():
    assert conflicts.free_windows([], at(0), at(480)) == [(at(0), at(480))]


@pytest.mark.parametrize(
    ("a", "b", "expected"), [((0, 10), (10, 20), False), ((0, 11), (10, 20), True)]
)
def test_overlaps_is_half_open(a, b, expected):
    assert conflicts.overlaps(at(a[0]), at(a[1]), at(b[0]), at(b[1])) is expected
