"""Purge and retention for phone activity (FR-PHN-003).

Both paths delete only phone records (calls, message metadata, SMS parse records). Transactions
that were created from a financial SMS are finance data and are deliberately left alone; the
owner deletes those through the finance API.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import AuditActor
from apps.audit.recorder import record
from apps.common.datastamp import touch

from .models import CallRecord, CollectionSettings, FinancialSmsRecord, MessageRecord

KINDS = ("calls", "messages", "sms")


def purge_records(
    owner: User,
    *,
    before: datetime | None = None,
    kinds: Collection[str] = KINDS,
) -> dict[str, int]:
    """Delete the owner's phone records (all of them, or only those older than `before`)."""
    counts = {"calls": 0, "messages": 0, "sms": 0}
    with transaction.atomic():
        if "calls" in kinds:
            qs = CallRecord.objects.for_owner(owner)
            counts["calls"] = (qs.filter(started_at__lt=before) if before else qs).delete()[0]
        if "messages" in kinds:
            qs2 = MessageRecord.objects.for_owner(owner)
            counts["messages"] = (qs2.filter(occurred_at__lt=before) if before else qs2).delete()[0]
        if "sms" in kinds:
            qs3 = FinancialSmsRecord.objects.for_owner(owner)
            counts["sms"] = (qs3.filter(received_at__lt=before) if before else qs3).delete()[0]
        record(
            "phone.records_purged",
            owner_id=owner.pk,
            detail={
                **counts,
                "before": before.isoformat() if before else "all",
                "kinds": sorted(kinds),
            },
        )
        touch(owner.pk)
    return counts


def purge_expired(now: datetime | None = None) -> dict[str, int]:
    """Apply each device's retention window. Idempotent; safe to run repeatedly."""
    now = now or timezone.now()
    totals = {"calls": 0, "messages": 0, "sms": 0}
    for row in CollectionSettings.objects.all().iterator():
        cutoff = now - timedelta(days=row.retention_days)
        with transaction.atomic():
            c = CallRecord.objects.filter(
                owner_id=row.owner_id, device_id=row.device_id, started_at__lt=cutoff
            ).delete()[0]
            m = MessageRecord.objects.filter(
                owner_id=row.owner_id, device_id=row.device_id, occurred_at__lt=cutoff
            ).delete()[0]
            s = FinancialSmsRecord.objects.filter(
                owner_id=row.owner_id, device_id=row.device_id, received_at__lt=cutoff
            ).delete()[0]
            if c or m or s:
                touch(row.owner_id)
                record(
                    "phone.retention_applied",
                    owner_id=row.owner_id,
                    actor=AuditActor.SYSTEM,
                    device_id=row.device_id,
                    detail={
                        "calls": c,
                        "messages": m,
                        "sms": s,
                        "retention_days": row.retention_days,
                    },
                )
        totals["calls"] += c
        totals["messages"] += m
        totals["sms"] += s
    return totals
