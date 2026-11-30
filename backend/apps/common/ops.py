"""Operational health checks behind `manage.py ops_report` (Phase 14).

Each check returns a Finding. The command exits non-zero when any finding fails, so cron,
a systemd timer or an uptime monitor can alert on the exit code. Thresholds are constants here
so they are reviewed like code; `docs/RELEASE_THRESHOLDS.md` explains them.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.db.models import Q

QUEUE_DEPTH_MAX = 100
WORKFLOW_STUCK_AFTER = timedelta(minutes=10)
POST_QUEUED_STUCK_AFTER = timedelta(minutes=5)
POST_UNCERTAIN_AFTER = timedelta(minutes=15)  # reconciler gives up at 10 minutes of grace
DELIVERY_STUCK_AFTER = timedelta(minutes=10)
SYNC_STALE_AFTER = timedelta(hours=6)
BACKUP_MAX_AGE = timedelta(hours=36)


@dataclass(frozen=True)
class Finding:
    name: str
    ok: bool
    value: str
    limit: str


def check_queue_depth() -> Finding:
    import redis

    client = redis.Redis.from_url(settings.REDIS_URL, socket_timeout=3)
    depth = int(client.llen("celery"))
    return Finding("queue_depth", depth <= QUEUE_DEPTH_MAX, str(depth), f"<= {QUEUE_DEPTH_MAX}")


def check_stuck_workflows(now: datetime) -> Finding:
    from apps.agent.state_machine import WorkflowState
    from apps.workflows.models import Workflow

    count = Workflow.objects.filter(
        state__in=[WorkflowState.CREATED, WorkflowState.PLANNING, WorkflowState.RUNNING],
        updated_at__lt=now - WORKFLOW_STUCK_AFTER,
    ).count()
    return Finding("stuck_workflows", count == 0, str(count), "== 0")


def check_social_posts(now: datetime) -> list[Finding]:
    from apps.social.models import PostState, SocialPost

    queued = SocialPost.objects.filter(
        state__in=[PostState.QUEUED, PostState.PUBLISHING],
        updated_at__lt=now - POST_QUEUED_STUCK_AFTER,
    ).count()
    uncertain = SocialPost.objects.filter(
        state=PostState.UNCERTAIN, updated_at__lt=now - POST_UNCERTAIN_AFTER
    ).count()
    return [
        Finding("social_posts_stuck", queued == 0, str(queued), "== 0"),
        Finding("social_posts_uncertain", uncertain == 0, str(uncertain), "== 0"),
    ]


def check_stuck_deliveries(now: datetime) -> Finding:
    from apps.notifications.models import DeliveryStatus, NotificationDelivery

    cutoff = now - DELIVERY_STUCK_AFTER
    count = NotificationDelivery.objects.filter(
        Q(status=DeliveryStatus.QUEUED, created_at__lt=cutoff)
        | Q(status=DeliveryStatus.FAILED_RETRY, next_attempt_at__lt=cutoff)
    ).count()
    return Finding("stuck_notifications", count == 0, str(count), "== 0")


def check_sync_staleness(now: datetime) -> Finding:
    from apps.integrations.models import Integration, IntegrationStatus

    cutoff = now - SYNC_STALE_AFTER
    count = (
        Integration.objects.filter(
            status__in=[IntegrationStatus.CONNECTED, IntegrationStatus.DEGRADED]
        )
        .filter(
            Q(last_synced_at__lt=cutoff) | Q(last_synced_at__isnull=True, created_at__lt=cutoff)
        )
        .count()
    )
    return Finding("stale_syncs", count == 0, str(count), "== 0")


def check_reauth_needed() -> Finding:
    from apps.integrations.models import Integration, IntegrationStatus

    count = Integration.objects.filter(status=IntegrationStatus.REAUTH_REQUIRED).count()
    return Finding("integrations_needing_reconnect", count == 0, str(count), "== 0")


def check_backup_age(now: datetime, directory: str | None = None) -> Finding:
    raw = directory if directory is not None else os.environ.get("BACKUP_DIR", "")
    limit = f"<= {int(BACKUP_MAX_AGE.total_seconds() // 3600)} h"
    if not raw:
        return Finding("backup_age", False, "BACKUP_DIR not set", limit)
    files = sorted(Path(raw).glob("jarvis-*.dump.age"), key=lambda p: p.stat().st_mtime)
    if not files:
        return Finding("backup_age", False, "no backup found", limit)
    age = now.timestamp() - files[-1].stat().st_mtime
    hours = age / 3600
    return Finding("backup_age", age <= BACKUP_MAX_AGE.total_seconds(), f"{hours:.1f} h", limit)


def run_all(now: datetime, backup_dir: str | None = None) -> list[Finding]:
    findings: list[Finding] = [
        check_queue_depth(),
        check_stuck_workflows(now),
        *check_social_posts(now),
        check_stuck_deliveries(now),
        check_sync_staleness(now),
        check_reauth_needed(),
        check_backup_age(now, backup_dir),
    ]
    return findings
