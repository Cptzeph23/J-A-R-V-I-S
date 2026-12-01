from __future__ import annotations

import uuid
from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from .models import Notification, NotificationState
from .services import delivery, planning

READY_GRACE_SECONDS = 30


@shared_task(name="notifications.dispatch", ignore_result=True)
def dispatch_task(notification_id: str) -> int:
    """Create the per-device deliveries and send them. Safe to run twice."""
    fanned = delivery.fan_out(uuid.UUID(notification_id))
    for delivery_id in fanned.delivery_ids:
        send_delivery_task.delay(str(delivery_id))
    return len(fanned.delivery_ids)


@shared_task(name="notifications.send_delivery", ignore_result=True)
def send_delivery_task(delivery_id: str) -> str:
    return delivery.send_delivery(uuid.UUID(delivery_id))


@shared_task(name="notifications.recover", ignore_result=True)
def recover_task() -> dict[str, int]:
    """Resume anything a restart interrupted: held notifications whose time came, ready ones that
    were never fanned out, and deliveries that are due or whose worker died holding the lease.
    Every step is idempotent, so running it often is harmless."""
    now = timezone.now()
    released = planning.release_due(now)
    stuck = list(
        Notification.objects.filter(
            state=NotificationState.READY,
            created_at__lt=now - timedelta(seconds=READY_GRACE_SECONDS),
        ).values_list("pk", flat=True)[:200]
    )
    for pk in stuck:
        dispatch_task.delay(str(pk))
    due = delivery.due_delivery_ids(now)
    for delivery_id in due:
        send_delivery_task.delay(str(delivery_id))
    return {"released": released, "redispatched": len(stuck), "deliveries": len(due)}
