"""Pure time arithmetic for the calendar. No database, no clock.

Two events conflict when they overlap by at least a moment: back-to-back events (one ends when
the next starts) do not. Only events that block time take part: all-day, free-marked and
declined events never conflict, and a zero-length event conflicts with nothing.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True, slots=True)
class Span:
    key: str
    starts_at: datetime
    ends_at: datetime
    blocks_time: bool = True

    @property
    def counts(self) -> bool:
        return self.blocks_time and self.ends_at > self.starts_at


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def conflicts_with(spans: Iterable[Span], start: datetime, end: datetime) -> list[Span]:
    """Existing spans that a proposed [start, end) would collide with, in start order."""
    if end <= start:
        return []
    hits = [s for s in spans if s.counts and overlaps(s.starts_at, s.ends_at, start, end)]
    return sorted(hits, key=lambda s: (s.starts_at, s.key))


def conflicting_pairs(spans: Iterable[Span]) -> list[tuple[Span, Span]]:
    """Every pair of blocking spans that overlap, earlier-starting first, in start order."""
    ordered = sorted((s for s in spans if s.counts), key=lambda s: (s.starts_at, s.ends_at, s.key))
    pairs: list[tuple[Span, Span]] = []
    for i, first in enumerate(ordered):
        for second in ordered[i + 1 :]:
            if second.starts_at >= first.ends_at:
                break  # sorted by start: nothing later can overlap `first`
            pairs.append((first, second))
    return pairs


def merged(spans: Iterable[Span], window_start: datetime, window_end: datetime) -> list[Span]:
    """Blocking time inside the window with overlaps joined, so nothing is counted twice."""
    clipped = sorted(
        (
            (max(s.starts_at, window_start), min(s.ends_at, window_end))
            for s in spans
            if s.counts and overlaps(s.starts_at, s.ends_at, window_start, window_end)
        ),
    )
    out: list[Span] = []
    for start, end in clipped:
        if out and start <= out[-1].ends_at:
            last = out[-1]
            out[-1] = Span(last.key, last.starts_at, max(last.ends_at, end))
        else:
            out.append(Span(f"busy-{len(out)}", start, end))
    return out


def busy_minutes(spans: Sequence[Span], window_start: datetime, window_end: datetime) -> int:
    total = sum(
        (s.ends_at - s.starts_at for s in merged(spans, window_start, window_end)), timedelta()
    )
    return int(total.total_seconds() // 60)


def free_windows(
    spans: Sequence[Span], window_start: datetime, window_end: datetime, *, min_minutes: int = 30
) -> list[tuple[datetime, datetime]]:
    """Gaps of at least `min_minutes` between blocking events inside the window."""
    gaps: list[tuple[datetime, datetime]] = []
    cursor = window_start
    for busy in merged(spans, window_start, window_end):
        if busy.starts_at - cursor >= timedelta(minutes=min_minutes):
            gaps.append((cursor, busy.starts_at))
        cursor = max(cursor, busy.ends_at)
    if window_end - cursor >= timedelta(minutes=min_minutes):
        gaps.append((cursor, window_end))
    return gaps
