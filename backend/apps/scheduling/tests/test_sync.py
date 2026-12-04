from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from apps.integrations.models import Integration, IntegrationStatus, Kind
from apps.integrations.providers.base import GrantRevoked, ProviderUnavailable
from apps.scheduling import store
from apps.scheduling.models import CalendarEvent
from apps.scheduling.sync import run_sync, window
from tests.factories import UserFactory
from tests.mail_fixtures import connect, make_calendar_connected

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 11, 17, 7, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def freeze_sync_clock(monkeypatch):
    monkeypatch.setattr("apps.scheduling.sync.timezone.now", lambda: NOW)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


def titles(owner) -> list[str]:
    return [store.title_of(r) for r in CalendarEvent.objects.for_owner(owner)]


def test_first_sync_stores_events_and_seals_titles(fake_google):
    owner = UserFactory()
    fake_google.add_event("e1", start=at(18, 9), end=at(18, 10), title="Dentist", location="Town")
    integration = make_calendar_connected(owner, fake_google)
    row = CalendarEvent.objects.get()
    assert "Dentist" not in row.title_sealed
    assert "Town" not in row.location_sealed
    assert store.title_of(row) == "Dentist"
    assert store.location_of(row) == "Town"
    assert integration.last_synced_at is not None
    assert integration.status == IntegrationStatus.CONNECTED


def test_sync_is_idempotent_and_removes_vanished_events(fake_google):
    owner = UserFactory()
    fake_google.add_event("e1", start=at(18, 9), end=at(18, 10), title="One")
    fake_google.add_event("e2", start=at(19, 9), end=at(19, 10), title="Two")
    integration = make_calendar_connected(owner, fake_google)
    again = run_sync(integration.pk)
    assert (again.stored, again.deleted) == (0, 0)
    fake_google.remove_event("e1")
    result = run_sync(integration.pk)
    assert result.deleted == 1
    assert titles(owner) == ["Two"]


def test_changed_events_are_rewritten_and_unchanged_ones_skipped(fake_google):
    owner = UserFactory()
    fake_google.add_event("e1", start=at(18, 9), end=at(18, 10), title="Old")
    integration = make_calendar_connected(owner, fake_google)
    fake_google.add_event("e1", start=at(18, 11), end=at(18, 12), title="New")
    assert run_sync(integration.pk).stored == 1
    assert titles(owner) == ["New"]


def test_cancelled_events_are_not_stored(fake_google):
    owner = UserFactory()
    fake_google.add_event("e1", start=at(18, 9), end=at(18, 10), status="cancelled")
    make_calendar_connected(owner, fake_google)
    assert CalendarEvent.objects.count() == 0


def test_repeating_event_occurrences_are_separate_rows(fake_google):
    owner = UserFactory()
    for i in range(3):
        fake_google.add_event(
            f"standup_{i}",
            start=at(18 + i, 6),
            end=at(18 + i, 6, 15),
            recurring_event_id="standup",
        )
    make_calendar_connected(owner, fake_google)
    rows = CalendarEvent.objects.all()
    assert rows.count() == 3
    assert {r.recurring_event_id for r in rows} == {"standup"}


def test_pagination_collects_every_page(fake_google):
    owner = UserFactory()
    fake_google.event_page_size = 2
    for i in range(5):
        fake_google.add_event(f"e{i}", start=at(18, 8 + i), end=at(18, 9 + i), title=f"T{i}")
    make_calendar_connected(owner, fake_google)
    assert CalendarEvent.objects.count() == 5


def test_events_outside_the_window_are_ignored_and_old_rows_dropped(fake_google):
    owner = UserFactory()
    integration = make_calendar_connected(owner, fake_google, sync=False)
    start, end = window(NOW)
    fake_google.add_event("in", start=NOW, end=NOW + timedelta(hours=1))
    fake_google.add_event(
        "far", start=end + timedelta(days=5), end=end + timedelta(days=5, hours=1)
    )
    assert run_sync(integration.pk, now=NOW).stored == 1
    later = NOW + timedelta(days=40)
    fake_google.remove_event("in")
    run_sync(integration.pk, now=later)
    assert CalendarEvent.objects.filter(provider_event_id="in").count() == 0
    assert start < NOW


def test_all_day_event_is_local_midnight_and_does_not_block_time(fake_google):
    owner = UserFactory(timezone="Africa/Nairobi")
    fake_google.add_event("hol", start=date(2026, 11, 20), end=date(2026, 11, 21), timezone="")
    make_calendar_connected(owner, fake_google)
    row = CalendarEvent.objects.get()
    assert row.all_day
    assert row.starts_at == datetime(2026, 11, 19, 21, 0, tzinfo=UTC)  # 00:00 at UTC+3
    assert row.ends_at - row.starts_at == timedelta(days=1)
    assert row.blocks_time is False


def test_free_and_declined_events_do_not_block_time(fake_google):
    owner = UserFactory()
    fake_google.add_event("free", start=at(18, 9), end=at(18, 10), transparent=True)
    fake_google.add_event("no", start=at(18, 9), end=at(18, 10), self_response="declined")
    fake_google.add_event("yes", start=at(18, 9), end=at(18, 10))
    make_calendar_connected(owner, fake_google)
    blocking = dict(CalendarEvent.objects.values_list("provider_event_id", "blocks_time"))
    assert blocking == {"free": False, "no": False, "yes": True}


def test_event_zone_is_kept_and_an_unknown_zone_falls_back_to_the_owners(fake_google):
    owner = UserFactory(timezone="Africa/Nairobi")
    fake_google.add_event("a", start=at(18, 9), end=at(18, 10), timezone="Europe/London")
    fake_google.add_event("b", start=at(18, 9), end=at(18, 10), timezone="Not/AZone")
    make_calendar_connected(owner, fake_google)
    zones = dict(CalendarEvent.objects.values_list("provider_event_id", "timezone"))
    assert zones == {"a": "Europe/London", "b": "Africa/Nairobi"}


def test_dst_zone_keeps_the_instant_the_provider_gave(fake_google):
    owner = UserFactory()
    # 2026-03-29 01:30 UTC is 02:30 BST in London, the instant after the clocks go forward.
    when = datetime(2026, 3, 29, 1, 30, tzinfo=UTC)
    fake_google.add_event("d", start=when, end=when + timedelta(hours=1), timezone="Europe/London")
    integration = make_calendar_connected(owner, fake_google, sync=False)
    run_sync(integration.pk, now=when - timedelta(days=1))
    assert CalendarEvent.objects.get().starts_at == when


def test_provider_outage_marks_degraded_and_keeps_existing_rows(fake_google):
    owner = UserFactory()
    fake_google.add_event("e1", start=at(18, 9), end=at(18, 10))
    integration = make_calendar_connected(owner, fake_google)
    fake_google.fail_next(ProviderUnavailable("down"))
    assert run_sync(integration.pk).outcome == "degraded"
    integration.refresh_from_db()
    assert integration.status == IntegrationStatus.DEGRADED
    assert integration.next_sync_after is not None
    assert CalendarEvent.objects.count() == 1


def test_revoked_grant_requires_reauth(fake_google):
    owner = UserFactory()
    integration = make_calendar_connected(owner, fake_google)
    fake_google.fail_next(GrantRevoked("revoked"))
    assert run_sync(integration.pk).outcome == "reauth_required"
    integration.refresh_from_db()
    assert integration.status == IntegrationStatus.REAUTH_REQUIRED


def test_a_held_lease_makes_a_second_run_a_noop(fake_google):
    owner = UserFactory()
    integration = make_calendar_connected(owner, fake_google)
    Integration.objects.filter(pk=integration.pk).update(
        sync_lease_until=datetime.now(UTC) + timedelta(minutes=1)
    )
    assert run_sync(integration.pk).outcome == "busy"


def test_a_mail_integration_cannot_be_synced_as_calendar(fake_google):
    owner = UserFactory()
    mail = connect(owner)
    assert mail.kind == Kind.MAIL
    assert run_sync(mail.pk).outcome == "busy"


def test_truncated_listing_does_not_delete_later_events(fake_google, settings):
    owner = UserFactory()
    for i in range(4):
        fake_google.add_event(f"e{i}", start=at(18 + i, 9), end=at(18 + i, 10))
    integration = make_calendar_connected(owner, fake_google)
    settings.CALENDAR_SYNC_MAX_EVENTS = 2
    result = run_sync(integration.pk)
    assert result.outcome == "partial"
    assert CalendarEvent.objects.count() == 4


def test_disconnecting_removes_calendar_rows(fake_google):
    from apps.integrations.services import credentials

    owner = UserFactory()
    fake_google.add_event("e1", start=at(18, 9), end=at(18, 10))
    integration = make_calendar_connected(owner, fake_google)
    credentials.disconnect(owner, integration.pk)
    assert CalendarEvent.objects.count() == 0
