from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apps.events.models import Event, EventStatus
from apps.events.reconcile import reconcile
from apps.integrations.models import Integration, IntegrationStatus, Kind
from tests.factories import UserFactory
from tests.mail_fixtures import connect

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def event(owner, key, age_seconds, status=EventStatus.NEW) -> Event:
    row = Event.objects.create(
        owner=owner, source="system", external_event_id=key, type="approval.pending", status=status
    )
    Event.objects.filter(pk=row.pk).update(created_at=NOW - timedelta(seconds=age_seconds))
    return row


@pytest.fixture
def processed(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(
        "apps.events.tasks.process_event_task.delay", lambda event_id: seen.append(event_id)
    )
    return seen


def test_unprocessed_events_past_the_grace_period_are_requeued(processed):
    owner = UserFactory()
    old = event(owner, "old", 120)
    event(owner, "fresh", 10)
    event(owner, "done", 500, status=EventStatus.PROCESSED)
    report = reconcile(NOW)
    assert processed == [str(old.pk)]
    assert report.events_requeued == 1


def test_events_older_than_a_day_are_left_alone(processed):
    event(UserFactory(), "ancient", 3 * 86400)
    assert reconcile(NOW).events_requeued == 0


def test_stale_connected_integrations_are_synced_and_healthy_ones_are_not(monkeypatch, fake_google):
    queued: list[str] = []
    monkeypatch.setattr(
        "apps.integrations.services.dispatch.enqueue_sync_for", lambda i: queued.append(str(i.pk))
    )
    owner = UserFactory()
    stale = connect(owner)
    healthy = connect(UserFactory())
    calendar = connect(UserFactory(), kind=Kind.CALENDAR)
    Integration.objects.filter(pk=stale.pk).update(
        next_sync_after=None, last_synced_at=NOW - timedelta(hours=1)
    )
    Integration.objects.filter(pk=healthy.pk).update(
        next_sync_after=None, last_synced_at=NOW - timedelta(minutes=2)
    )
    Integration.objects.filter(pk=calendar.pk).update(
        next_sync_after=None, last_synced_at=NOW - timedelta(hours=2)
    )
    queued.clear()  # connecting started its own first sync
    report = reconcile(NOW)
    assert sorted(queued) == sorted([str(stale.pk), str(calendar.pk)])
    assert report.syncs_requeued == 2


def test_integrations_in_backoff_or_needing_reauth_are_not_forced(monkeypatch, fake_google):
    queued: list[str] = []
    monkeypatch.setattr(
        "apps.integrations.services.dispatch.enqueue_sync_for", lambda i: queued.append(str(i.pk))
    )
    backing_off, reauth = connect(UserFactory()), connect(UserFactory())
    old = NOW - timedelta(hours=1)
    Integration.objects.filter(pk=backing_off.pk).update(
        last_synced_at=old, next_sync_after=NOW + timedelta(minutes=30)
    )
    Integration.objects.filter(pk=reauth.pk).update(
        last_synced_at=old, status=IntegrationStatus.REAUTH_REQUIRED
    )
    queued.clear()
    assert reconcile(NOW).syncs_requeued == 0
    assert queued == []
