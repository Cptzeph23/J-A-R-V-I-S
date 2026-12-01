"""Reconciliation: find what the event pipeline missed and enqueue it again.

Three gaps are closed. Events recorded but never processed (a worker died, a broker message was
lost) are re-enqueued. Connected integrations whose last successful sync is much older than
their interval (a lost push, a stalled schedule) are synced. Both are idempotent; running the
job more often than needed costs nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.integrations.models import Integration, IntegrationStatus, Kind

from .models import Event, EventStatus

UNPROCESSED_AFTER = timedelta(seconds=60)
GIVE_UP_AFTER = timedelta(days=1)
STALE_FACTOR = 3


@dataclass(frozen=True, slots=True)
class ReconcileReport:
    events_requeued: int
    syncs_requeued: int


def reconcile(now: datetime | None = None) -> ReconcileReport:
    from apps.integrations.services.dispatch import enqueue_sync_for

    from .tasks import process_event_task

    moment = now or timezone.now()
    stuck = list(
        Event.objects.filter(
            status=EventStatus.NEW,
            created_at__lt=moment - UNPROCESSED_AFTER,
            created_at__gt=moment - GIVE_UP_AFTER,
        ).values_list("pk", flat=True)[:500]
    )
    for pk in stuck:
        process_event_task.delay(str(pk))

    syncs = 0
    for kind, interval in (
        (Kind.MAIL, settings.MAIL_SYNC_INTERVAL_SECONDS),
        (Kind.CALENDAR, settings.CALENDAR_SYNC_INTERVAL_SECONDS),
    ):
        overdue = moment - timedelta(seconds=interval * STALE_FACTOR)
        stale = Integration.objects.filter(
            kind=kind, status=IntegrationStatus.CONNECTED, last_synced_at__lt=overdue
        ).filter(Q(next_sync_after__isnull=True) | Q(next_sync_after__lte=moment))
        for integration in stale[:200]:
            enqueue_sync_for(integration)
            syncs += 1
    return ReconcileReport(len(stuck), syncs)
