from __future__ import annotations

import uuid
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from apps.notifications.models import NotificationDelivery

from .models import Event
from .reconcile import reconcile
from .services import calendar_reminders, ingest


@shared_task(name="events.process_event", ignore_result=True)
def process_event_task(event_id: str) -> str:
    return ingest.process(uuid.UUID(event_id))


@shared_task(name="events.reconcile", ignore_result=True)
def reconcile_task() -> dict[str, int]:
    report = reconcile()
    return {"events": report.events_requeued, "syncs": report.syncs_requeued}


@shared_task(name="events.scan_calendar", ignore_result=True)
def scan_calendar_task() -> int:
    return calendar_reminders.scan()


@shared_task(name="events.purge", ignore_result=True)
def purge_task() -> dict[str, int]:
    """Retention: events and deliveries are kept 90 days (docs/05)."""
    cutoff = timezone.now() - timedelta(days=settings.EVENT_RETENTION_DAYS)
    deliveries = NotificationDelivery.objects.filter(created_at__lt=cutoff).delete()[0]
    events = Event.objects.filter(created_at__lt=cutoff).delete()[0]
    return {"events": events, "deliveries": deliveries}
