"""Background jobs. Each is idempotent: running one twice changes nothing the second time."""

from __future__ import annotations

import uuid

from celery import shared_task

from .services import metrics, posts


@shared_task(name="social.publish_post")
def publish_post(post_id: str) -> str:
    return posts.execute_publish(uuid.UUID(post_id))


@shared_task(name="social.recover")
def recover() -> dict[str, int]:
    return posts.recover()


@shared_task(name="social.reconcile")
def reconcile() -> int:
    return posts.reconcile_all()


@shared_task(name="social.refresh_metrics")
def refresh_metrics() -> int:
    return metrics.refresh()
