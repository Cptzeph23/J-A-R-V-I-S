"""Planning: preferences, quiet hours and grouping applied to real rows."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest

from apps.events.models import Event, EventStatus
from apps.events.rules import assess
from apps.events.services import ingest as ev
from apps.notifications.models import (
    Notification,
    NotificationPreference,
    NotificationSettings,
    NotificationState,
)
from apps.notifications.services import planning
from tests.factories import UserFactory

pytestmark = pytest.mark.django_db

DAY = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)  # 12:00 in Nairobi
NIGHT = datetime(2026, 11, 18, 20, 0, tzinfo=UTC)  # 23:00 in Nairobi


def make(owner, *, key="e1", etype="mail.important", payload=None, now=DAY) -> Notification | None:
    payload = payload or {"important": True, "needs_reply": True}
    event = Event.objects.create(
        owner=owner, source="gmail", external_event_id=key, type=etype, payload=payload
    )
    ev.process(event.pk, now=now)
    event.refresh_from_db()
    return event.notification


def test_a_normal_event_becomes_a_ready_notification():
    owner = UserFactory()
    note = make(owner)
    assert note is not None
    assert (note.state, note.priority, note.category) == ("ready", "high", "mail")
    assert note.title == "Important email"


def test_events_that_do_not_matter_create_nothing_but_are_processed():
    owner = UserFactory()
    assert make(owner, payload={"important": False, "needs_reply": False}) is None
    assert Event.objects.get().status == EventStatus.PROCESSED
    assert Notification.objects.count() == 0


def test_a_disabled_category_is_recorded_as_suppressed_not_dropped():
    owner = UserFactory()
    NotificationPreference.objects.create(owner=owner, category="mail", enabled=False)
    note = make(owner)
    assert note is not None
    assert (note.state, note.reason) == ("suppressed", "category_disabled")


def test_quiet_hours_hold_and_release_after_they_end():
    owner = UserFactory(timezone="Africa/Nairobi")
    NotificationSettings.objects.create(owner=owner, quiet_start=time(22), quiet_end=time(7))
    note = make(owner, now=NIGHT)
    assert note is not None
    assert (note.state, note.reason) == ("held", "quiet_hours")
    assert note.scheduled_for == datetime(2026, 11, 19, 4, 0, tzinfo=UTC)

    assert planning.release_due(NIGHT + timedelta(hours=1)) == 0  # still night
    note.refresh_from_db()
    assert note.state == NotificationState.HELD

    assert planning.release_due(datetime(2026, 11, 19, 4, 1, tzinfo=UTC)) == 1
    note.refresh_from_db()
    assert note.state == NotificationState.READY


def test_held_notifications_of_one_kind_are_merged_into_one():
    owner = UserFactory()
    NotificationSettings.objects.create(owner=owner, quiet_start=time(22), quiet_end=time(7))
    first = make(owner, key="a", now=NIGHT)
    second = make(owner, key="b", now=NIGHT + timedelta(minutes=5))
    third = make(owner, key="c", now=NIGHT + timedelta(minutes=9))
    assert first is not None
    assert second is not None
    assert third is not None
    assert first.pk == second.pk == third.pk
    assert Notification.objects.count() == 1
    first.refresh_from_db()
    assert first.group_count == 3
    assert first.title == "3 important emails"
    assert Event.objects.filter(notification=first).count() == 3


def test_merging_keeps_the_highest_priority():
    owner = UserFactory()
    NotificationSettings.objects.create(owner=owner, quiet_start=time(22), quiet_end=time(7))
    low = make(owner, key="a", payload={"important": True}, now=NIGHT)
    assert low is not None
    assert low.priority == "normal"
    make(owner, key="b", payload={"important": True, "needs_reply": True}, now=NIGHT)
    low.refresh_from_db()
    assert low.priority == "high"


def test_quiet_hours_are_the_owners_local_time():
    nairobi = UserFactory(timezone="Africa/Nairobi")
    lagos = UserFactory(timezone="Africa/Lagos")  # one hour behind Nairobi
    for owner in (nairobi, lagos):
        NotificationSettings.objects.create(owner=owner, quiet_start=time(22), quiet_end=time(7))
    at = datetime(2026, 11, 18, 19, 30, tzinfo=UTC)  # 22:30 Nairobi, 20:30 Lagos
    held = make(nairobi, now=at)
    sent = make(lagos, now=at)
    assert held is not None
    assert held.state == "held"
    assert sent is not None
    assert sent.state == "ready"


def test_a_second_notification_right_after_a_sent_one_is_held_then_released():
    owner = UserFactory()
    first = make(owner, key="a")
    assert first is not None
    Notification.objects.filter(pk=first.pk).update(
        state=NotificationState.DISPATCHED, dispatched_at=DAY
    )
    second = make(owner, key="b", now=DAY + timedelta(minutes=3))
    assert second is not None
    assert (second.state, second.reason) == ("held", "grouped")
    assert second.scheduled_for == DAY + timedelta(minutes=10)
    assert planning.release_due(DAY + timedelta(minutes=11)) == 1


def test_a_held_notification_is_suppressed_if_the_owner_turns_the_category_off_meanwhile():
    owner = UserFactory()
    NotificationSettings.objects.create(owner=owner, quiet_start=time(22), quiet_end=time(7))
    note = make(owner, now=NIGHT)
    assert note is not None
    NotificationPreference.objects.create(owner=owner, category="mail", enabled=False)
    planning.release_due(datetime(2026, 11, 19, 5, tzinfo=UTC))
    note.refresh_from_db()
    assert (note.state, note.reason) == ("suppressed", "category_disabled")


def test_processing_twice_makes_one_notification():
    owner = UserFactory()
    event = Event.objects.create(
        owner=owner, source="gmail", external_event_id="x", type="approval.pending", payload={}
    )
    assert ev.process(event.pk, now=DAY) == "processed"
    assert ev.process(event.pk, now=DAY) == "already_processed"
    assert ev.process(event.pk.__class__(int=0), now=DAY) == "missing"
    assert Notification.objects.count() == 1


def test_assessment_and_planning_agree_on_group_key():
    assert assess("mail.important", {"important": True}).group_key == "mail.important"
