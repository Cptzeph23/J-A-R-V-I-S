from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apps.events.models import Event
from apps.events.services import calendar_reminders
from apps.events.services.ingest import ingest, safe_ingest
from apps.scheduling.sync import run_sync
from tests.factories import UserFactory
from tests.mail_fixtures import make_calendar_connected

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def test_the_first_ingest_creates_the_event_and_a_repeat_is_counted_and_dropped():
    owner = UserFactory()
    first = ingest(owner.pk, "gmail", "m-1", "mail.important", {"important": True})
    again = ingest(owner.pk, "gmail", "m-1", "mail.important", {"important": True})
    third = ingest(owner.pk, "gmail", "m-1", "mail.important", {"important": False})
    assert (first.created, again.created, third.created) == (True, False, False)
    event = Event.objects.get()
    assert event.duplicate_count == 2
    assert event.payload == {"important": True}  # the first one wins


def test_the_same_external_id_for_different_owners_or_sources_is_not_a_duplicate():
    a, b = UserFactory(), UserFactory()
    ingest(a.pk, "gmail", "x", "mail.push")
    ingest(b.pk, "gmail", "x", "mail.push")
    ingest(a.pk, "calendar", "x", "calendar.conflict")
    assert Event.objects.count() == 3


def test_safe_ingest_never_raises(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("database on fire")

    monkeypatch.setattr("apps.events.services.ingest.ingest", boom)
    safe_ingest(UserFactory().pk, "gmail", "x", "mail.push")  # does not raise


def test_overlong_external_ids_are_truncated_consistently():
    owner = UserFactory()
    ingest(owner.pk, "system", "k" * 500, "approval.pending")
    again = ingest(owner.pk, "system", "k" * 500, "approval.pending")
    assert again.created is False
    assert Event.objects.count() == 1


def test_calendar_reminders_cover_only_upcoming_blocking_events_once(fake_google, settings):
    settings.CALENDAR_REMINDER_MINUTES = 15
    owner = UserFactory()
    soon = NOW + timedelta(minutes=10)
    fake_google.add_event("soon", start=soon, end=soon + timedelta(hours=1))
    fake_google.add_event("later", start=NOW + timedelta(hours=2), end=NOW + timedelta(hours=3))
    fake_google.add_event("past", start=NOW - timedelta(minutes=5), end=NOW + timedelta(hours=1))
    fake_google.add_event("free", start=soon, end=soon + timedelta(hours=1), transparent=True)
    integration = make_calendar_connected(owner, fake_google, sync=False)
    run_sync(integration.pk, now=NOW - timedelta(minutes=1))

    assert calendar_reminders.scan(NOW) == 1
    calendar_reminders.scan(NOW + timedelta(minutes=2))  # a later scan must not repeat it
    event = Event.objects.get()
    assert event.type == "calendar.starting_soon"
    assert event.payload["minutes"] == 10
    assert event.duplicate_count >= 1


def test_a_moved_event_is_reminded_again(fake_google):
    owner = UserFactory()
    first = NOW + timedelta(minutes=10)
    fake_google.add_event("e", start=first, end=first + timedelta(hours=1))
    integration = make_calendar_connected(owner, fake_google, sync=False)
    run_sync(integration.pk, now=NOW - timedelta(minutes=1))
    calendar_reminders.scan(NOW)
    moved = NOW + timedelta(minutes=12)
    fake_google.add_event("e", start=moved, end=moved + timedelta(hours=1))
    run_sync(integration.pk, now=NOW)
    calendar_reminders.scan(NOW)
    assert Event.objects.count() == 2


def test_reminders_for_a_reauth_required_integration_are_not_sent(fake_google):
    from apps.integrations.models import Integration, IntegrationStatus

    owner = UserFactory()
    soon = NOW + timedelta(minutes=5)
    fake_google.add_event("e", start=soon, end=soon + timedelta(hours=1))
    integration = make_calendar_connected(owner, fake_google, sync=False)
    run_sync(integration.pk, now=NOW - timedelta(minutes=1))
    Integration.objects.filter(pk=integration.pk).update(status=IntegrationStatus.REAUTH_REQUIRED)
    assert calendar_reminders.scan(NOW) == 0
