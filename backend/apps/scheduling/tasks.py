from __future__ import annotations

import uuid

from celery import shared_task
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.integrations.models import Integration, IntegrationStatus, Kind

from .sync import run_sync


def enqueue_sync(integration_id: uuid.UUID) -> None:
    transaction.on_commit(lambda: sync_integration_task.delay(str(integration_id)))


@shared_task(name="scheduling.sync_integration", ignore_result=True)
def sync_integration_task(integration_id: str) -> str:
    """One sync run. Safe to deliver twice: a held lease makes the duplicate a no-op."""
    return run_sync(uuid.UUID(integration_id)).outcome


@shared_task(name="scheduling.sync_due", ignore_result=True)
def sync_due_task() -> int:
    now = timezone.now()
    ids = list(
        Integration.objects.filter(
            kind=Kind.CALENDAR,
            status__in=[IntegrationStatus.CONNECTED, IntegrationStatus.DEGRADED],
        )
        .filter(Q(next_sync_after__isnull=True) | Q(next_sync_after__lte=now))
        .values_list("pk", flat=True)
    )
    for integration_id in ids:
        sync_integration_task.delay(str(integration_id))
    return len(ids)
