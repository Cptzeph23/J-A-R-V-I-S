"""Calls card: received, missed, outgoing, rejected, talk time (FR-DSH-003)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from django.db.models import Count, Sum
from django.db.models.functions import TruncDate

from apps.accounts.models import User
from apps.phonelog.models import CallRecord

from ..ranges import DashboardRange
from ._collection import collection_state, unavailable_card

SOURCE = "phone_collector"


def calls_card(owner: User, rng: DashboardRange) -> dict[str, Any]:
    state = collection_state(owner)
    reason = state.unavailable_reason()
    if reason is not None:
        return unavailable_card(SOURCE, reason)

    rows = (
        CallRecord.objects.for_owner(owner)
        .filter(started_at__gte=rng.start_utc, started_at__lt=rng.end_utc)
        .annotate(day=TruncDate("started_at", tzinfo=rng.zone))
        .values("day", "direction")
        .annotate(n=Count("id"), seconds=Sum("duration_seconds"))
        .order_by()
    )
    per_day: dict[Any, dict[str, int]] = defaultdict(
        lambda: {"incoming": 0, "outgoing": 0, "missed": 0, "rejected": 0, "seconds": 0}
    )
    for row in rows:
        bucket = per_day[row["day"]]
        bucket[row["direction"]] += row["n"]
        bucket["seconds"] += row["seconds"] or 0

    totals = {"incoming": 0, "outgoing": 0, "missed": 0, "rejected": 0, "seconds": 0}
    by_day = []
    for day in rng.days:
        bucket = per_day.get(
            day, {"incoming": 0, "outgoing": 0, "missed": 0, "rejected": 0, "seconds": 0}
        )
        for key, value in bucket.items():
            totals[key] += value
        by_day.append(
            {
                "date": day.isoformat(),
                "received": bucket["incoming"],
                "missed": bucket["missed"],
                "outgoing": bucket["outgoing"],
                "rejected": bucket["rejected"],
                "duration_seconds": bucket["seconds"],
            }
        )
    return {
        "available": True,
        "reason": None,
        "source": SOURCE,
        "data_as_of": state.last_upload_at,
        "collecting": state.collecting_now,
        "received": totals["incoming"],
        "missed": totals["missed"],
        "outgoing": totals["outgoing"],
        "rejected": totals["rejected"],
        "total_duration_seconds": totals["seconds"],
        "by_day": by_day,
    }
