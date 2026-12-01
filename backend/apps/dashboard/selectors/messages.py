"""Messages card: SMS sent and received, counts only (FR-DSH-004)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from django.db.models import Count
from django.db.models.functions import TruncDate

from apps.accounts.models import User
from apps.phonelog.models import MessageRecord

from ..ranges import DashboardRange
from ._collection import collection_state, unavailable_card

SOURCE = "phone_collector"


def messages_card(owner: User, rng: DashboardRange) -> dict[str, Any]:
    state = collection_state(owner)
    reason = state.unavailable_reason()
    if reason is not None:
        return unavailable_card(SOURCE, reason)

    rows = (
        MessageRecord.objects.for_owner(owner)
        .filter(occurred_at__gte=rng.start_utc, occurred_at__lt=rng.end_utc)
        .annotate(day=TruncDate("occurred_at", tzinfo=rng.zone))
        .values("day", "direction")
        .annotate(n=Count("id"))
        .order_by()
    )
    per_day: dict[Any, dict[str, int]] = defaultdict(lambda: {"incoming": 0, "outgoing": 0})
    for row in rows:
        per_day[row["day"]][row["direction"]] += row["n"]

    sent = received = 0
    by_day = []
    for day in rng.days:
        bucket = per_day.get(day, {"incoming": 0, "outgoing": 0})
        sent += bucket["outgoing"]
        received += bucket["incoming"]
        by_day.append(
            {"date": day.isoformat(), "sent": bucket["outgoing"], "received": bucket["incoming"]}
        )
    return {
        "available": True,
        "reason": None,
        "source": SOURCE,
        "data_as_of": state.last_upload_at,
        "collecting": state.collecting_now,
        "sent": sent,
        "received": received,
        "by_day": by_day,
    }
