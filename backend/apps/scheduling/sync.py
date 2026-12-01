"""Calendar sync (scenario 12 support, ADR-013).

Each run lists the occurrences inside a rolling window (a little history, a quarter ahead) and
makes the stored rows match: new and changed occurrences are written, occurrences that vanished
from the provider are removed, and rows older than the window are dropped. The provider expands
repeating events and applies exceptions and time zones, so no recurrence rules are interpreted
here. There is no cursor to lose: an interrupted run changes nothing, because the whole
reconciliation happens in one transaction.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.integrations.models import Integration, Kind
from apps.integrations.providers.base import CalendarEventData, ProviderError
from apps.integrations.providers.registry import get_calendar_provider
from apps.integrations.services import syncing
from apps.integrations.services.credentials import access_token_for
from apps.integrations.services.errors import IntegrationUnusableError

from . import store
from .models import CalendarEvent


@dataclass(slots=True)
class SyncResult:
    outcome: str  # synced | partial | busy | unusable | degraded | reauth_required
    stored: int = 0
    deleted: int = 0


def window(now: datetime) -> tuple[datetime, datetime]:
    return (
        now - timedelta(days=settings.CALENDAR_SYNC_PAST_DAYS),
        now + timedelta(days=settings.CALENDAR_SYNC_FUTURE_DAYS),
    )


def run_sync(integration_id: uuid.UUID, *, now: datetime | None = None) -> SyncResult:
    moment = now or timezone.now()
    integration = syncing.claim(integration_id, Kind.CALENDAR, moment)
    if integration is None:
        return SyncResult("busy")
    try:
        return _run(integration, moment)
    finally:
        syncing.release(integration.pk)


def _fetch(
    integration: Integration, token: str, time_min: datetime, time_max: datetime
) -> tuple[list[CalendarEventData], bool]:
    provider = get_calendar_provider(integration.provider)
    cap = settings.CALENDAR_SYNC_MAX_EVENTS
    events: list[CalendarEventData] = []
    page = ""
    while True:
        batch, page = provider.list_events(
            token, time_min=time_min, time_max=time_max, page_token=page
        )
        events.extend(e for e in batch if e.status != "cancelled")
        if len(events) >= cap:
            return events[:cap], bool(page) or len(events) > cap
        if not page:
            return events, False


def _run(integration: Integration, now: datetime) -> SyncResult:
    time_min, time_max = window(now)
    try:
        token = access_token_for(integration, now=now)
        events, truncated = _fetch(integration, token, time_min, time_max)
    except IntegrationUnusableError:
        return SyncResult("unusable")
    except ProviderError as exc:
        return SyncResult(syncing.settle_failure(integration, exc, now))

    result = _reconcile(integration, events, time_min, truncated)
    syncing.settle_success(
        integration, now, next_in_seconds=settings.CALENDAR_SYNC_INTERVAL_SECONDS
    )
    return result


def _reconcile(
    integration: Integration,
    events: list[CalendarEventData],
    time_min: datetime,
    truncated: bool,
) -> SyncResult:
    owner_timezone = integration.owner.timezone
    seen = {e.id for e in events}
    with transaction.atomic():
        known = dict(
            CalendarEvent.objects.filter(integration=integration).values_list(
                "provider_event_id", "etag"
            )
        )
        stored = 0
        for data in events:
            if data.id in known and known[data.id] == data.etag and data.etag:
                continue
            store.upsert(integration, data, owner_timezone)
            stored += 1
        stale = CalendarEvent.objects.filter(integration=integration).exclude(
            provider_event_id__in=seen
        )
        if truncated and events:
            # Only the earliest events were listed: judge rows up to the last one listed.
            last_start = max(store.row_values(e, owner_timezone)["starts_at"] for e in events)  # type: ignore[type-var]
            stale = stale.filter(starts_at__lte=last_start)
        elif truncated:
            stale = stale.none()
        removed = stale.count()
        stale.delete()
        removed += CalendarEvent.objects.filter(
            integration=integration, ends_at__lt=time_min
        ).delete()[0]
    return SyncResult("partial" if truncated else "synced", stored=stored, deleted=removed)
