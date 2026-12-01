"""Scenario 12: a calendar write that is retried creates exactly one event."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from apps.audit.models import AuditEntry
from apps.integrations.providers.base import EventSpec, ProviderUnavailable
from apps.scheduling import store
from apps.scheduling.errors import CalendarError
from apps.scheduling.models import CalendarEvent
from apps.scheduling.services import events as svc
from tests.factories import UserFactory
from tests.mail_fixtures import make_calendar_connected

pytestmark = pytest.mark.django_db

START = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)


def spec(title: str = "Review", start: datetime = START, minutes: int = 60) -> EventSpec:
    return EventSpec(
        title=title, start=start, end=start + timedelta(minutes=minutes), timezone="Africa/Nairobi"
    )


@pytest.fixture
def owner(fake_google):
    user = UserFactory()
    make_calendar_connected(user, fake_google)
    return user


def test_create_makes_one_event_and_records_it(owner, fake_google):
    result = svc.create_event(owner, spec=spec(), idempotency_key="k1")
    assert result.outcome == "created"
    assert result.event is not None
    assert store.title_of(result.event) == "Review"
    assert len(fake_google.inserts) == 1
    assert (
        AuditEntry.objects.filter(action="calendar.event_created", owner_id=owner.pk).count() == 1
    )


def test_scenario_12_retry_with_the_same_key_creates_no_duplicate(owner, fake_google):
    first = svc.create_event(owner, spec=spec(), idempotency_key="same")
    again = svc.create_event(owner, spec=spec(), idempotency_key="same")
    assert again.outcome == "already_created"
    assert again.event is not None
    assert first.event is not None
    assert again.event.pk == first.event.pk
    assert len(fake_google.inserts) == 1
    assert len(fake_google.events) == 1
    assert CalendarEvent.objects.count() == 1


def test_a_lost_response_is_recovered_by_the_retry(owner, fake_google):
    """The provider created the event but the first call failed before we stored it."""
    real = fake_google.insert_event

    def insert_then_fail(token, eid, s):
        real(token, eid, s)
        raise ProviderUnavailable("timeout")

    fake_google.insert_event = insert_then_fail
    with pytest.raises(CalendarError):
        svc.create_event(owner, spec=spec(), idempotency_key="lost")
    fake_google.insert_event = real
    result = svc.create_event(owner, spec=spec(), idempotency_key="lost")
    assert result.outcome == "already_created"
    assert len(fake_google.events) == 1


def test_different_keys_make_different_events(owner, fake_google):
    svc.create_event(owner, spec=spec(), idempotency_key="a")
    svc.create_event(owner, spec=spec(), idempotency_key="b")
    assert len(fake_google.events) == 2


def test_event_ids_are_stable_valid_and_owner_specific():
    a, b = uuid.uuid4(), uuid.uuid4()
    assert svc.event_id_for(a, "k") == svc.event_id_for(a, "k")
    assert svc.event_id_for(a, "k") != svc.event_id_for(b, "k")
    assert svc.event_id_for(a, "k") != svc.event_id_for(a, "j")
    assert len(svc.event_id_for(a, "k")) == 32
    assert set(svc.event_id_for(a, "k")) <= set("0123456789abcdef")


def test_create_without_a_calendar_fails_cleanly():
    with pytest.raises(CalendarError) as info:
        svc.create_event(UserFactory(), spec=spec(), idempotency_key="x")
    assert info.value.code == "calendar_unavailable"


def test_provider_failure_on_create_is_reported_without_provider_text(owner, fake_google):
    fake_google.fail_next(ProviderUnavailable("secret provider detail"))
    with pytest.raises(CalendarError) as info:
        svc.create_event(owner, spec=spec(), idempotency_key="f")
    assert "secret" not in info.value.message
    assert CalendarEvent.objects.count() == 0


def _own_event(owner, fake_google, **kw):
    fake_google.add_event("mine", start=START, end=START + timedelta(hours=1), title="Mine", **kw)
    from apps.integrations.models import Integration
    from apps.scheduling.sync import run_sync

    run_sync(
        Integration.objects.get(owner=owner, kind="calendar").pk, now=START - timedelta(days=1)
    )
    return CalendarEvent.objects.get(provider_event_id="mine")


def test_update_changes_the_event_and_a_replay_is_already_applied(owner, fake_google):
    row = _own_event(owner, fake_google)
    first = svc.update_event(owner, local_id=row.pk, version=row.etag, title="Renamed")
    assert first.outcome == "updated"
    assert fake_google.events["mine"].title == "Renamed"
    replay = svc.update_event(owner, local_id=row.pk, version=row.etag, title="Renamed")
    assert replay.outcome == "already_applied"
    assert fake_google.patches == ["mine"]


def test_update_moves_the_event_keeping_its_length(owner, fake_google):
    row = _own_event(owner, fake_google)
    later = START + timedelta(days=1)
    svc.update_event(owner, local_id=row.pk, version=row.etag, start=later)
    moved = fake_google.events["mine"]
    assert moved.start == later
    assert moved.end == later + timedelta(hours=1)


def test_update_rejects_an_end_before_the_start(owner, fake_google):
    row = _own_event(owner, fake_google)
    with pytest.raises(CalendarError) as info:
        svc.update_event(owner, local_id=row.pk, version=row.etag, end=START - timedelta(hours=1))
    assert info.value.code == "invalid_time"


def test_update_against_a_stale_version_writes_nothing(owner, fake_google):
    row = _own_event(owner, fake_google)
    fake_google.add_event(
        "mine", start=START, end=START + timedelta(hours=1), title="Edited elsewhere"
    )
    with pytest.raises(CalendarError) as info:
        svc.update_event(owner, local_id=row.pk, version=row.etag, title="Mine again")
    assert info.value.code == "event_changed"
    assert fake_google.patches == []
    row.refresh_from_db()
    assert store.title_of(row) == "Edited elsewhere"


def test_events_with_guests_or_owned_by_others_are_not_changed(owner, fake_google):
    fake_google.add_event("guests", start=START, end=START + timedelta(hours=1), attendee_count=2)
    fake_google.add_event("theirs", start=START, end=START + timedelta(hours=1), is_organizer=False)
    from apps.integrations.models import Integration
    from apps.scheduling.sync import run_sync

    run_sync(
        Integration.objects.get(owner=owner, kind="calendar").pk, now=START - timedelta(days=1)
    )
    for pid in ("guests", "theirs"):
        row = CalendarEvent.objects.get(provider_event_id=pid)
        with pytest.raises(CalendarError) as info:
            svc.update_event(owner, local_id=row.pk, version=row.etag, title="x")
        assert info.value.code == "not_allowed"
        with pytest.raises(CalendarError):
            svc.cancel_event(owner, local_id=row.pk, version=row.etag)
    assert fake_google.patches == []
    assert fake_google.deletes == []


def test_all_day_events_are_not_changed(owner, fake_google):
    from datetime import date

    from apps.integrations.models import Integration
    from apps.scheduling.sync import run_sync

    fake_google.add_event("hol", start=date(2026, 11, 20), end=date(2026, 11, 21))
    run_sync(
        Integration.objects.get(owner=owner, kind="calendar").pk, now=START - timedelta(days=1)
    )
    row = CalendarEvent.objects.get(provider_event_id="hol")
    with pytest.raises(CalendarError) as info:
        svc.update_event(owner, local_id=row.pk, version=row.etag, title="x")
    assert info.value.code == "not_allowed"


def test_cancel_deletes_once_and_a_replay_reports_already_gone(owner, fake_google):
    row = _own_event(owner, fake_google)
    first = svc.cancel_event(owner, local_id=row.pk, version=row.etag)
    assert first.outcome == "cancelled"
    assert "mine" not in fake_google.events
    assert not CalendarEvent.objects.filter(pk=row.pk).exists()
    assert AuditEntry.objects.filter(action="calendar.event_cancelled").count() == 1
    with pytest.raises(CalendarError) as info:
        svc.cancel_event(owner, local_id=row.pk, version=row.etag)
    assert info.value.code == "not_found"


def test_cancel_when_already_deleted_at_the_provider_succeeds(owner, fake_google):
    row = _own_event(owner, fake_google)
    fake_google.remove_event("mine")
    assert svc.cancel_event(owner, local_id=row.pk, version=row.etag).outcome == "already_gone"
    assert not CalendarEvent.objects.filter(pk=row.pk).exists()


def test_cancel_stale_version_deletes_nothing(owner, fake_google):
    row = _own_event(owner, fake_google)
    fake_google.add_event("mine", start=START, end=START + timedelta(hours=1))
    with pytest.raises(CalendarError) as info:
        svc.cancel_event(owner, local_id=row.pk, version=row.etag)
    assert info.value.code == "event_changed"
    assert fake_google.deletes == []


def test_another_owner_cannot_touch_the_event(owner, fake_google):
    row = _own_event(owner, fake_google)
    other = UserFactory()
    with pytest.raises(CalendarError) as info:
        svc.cancel_event(other, local_id=row.pk, version=row.etag)
    assert info.value.code == "not_found"
    with pytest.raises(CalendarError):
        svc.update_event(other, local_id=row.pk, version=row.etag, title="x")
