from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apps.scheduling.sync import run_sync
from tests.auth_fixtures import AuthedClient
from tests.mail_fixtures import make_calendar_connected

pytestmark = pytest.mark.django_db
EVENTS = "/api/v1/calendar/events"
SUMMARY = "/api/v1/calendar/summary"


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


@pytest.fixture
def synced(client_a: AuthedClient, fake_google):
    fake_google.add_event("e1", start=at(18, 6), end=at(18, 7), title="Standup", location="Zoom")
    fake_google.add_event("e2", start=at(18, 6, 30), end=at(18, 7, 30), title="Clash")
    integration = make_calendar_connected(client_a.user, fake_google, sync=False)
    run_sync(integration.pk, now=at(17, 8))
    return client_a


def test_events_in_a_range_are_decrypted_for_the_owner(synced):
    body = synced.get(EVENTS, {"from": "2026-11-18", "to": "2026-11-18"}).json()
    assert body["available"] is True
    assert [e["title"] for e in body["events"]] == ["Standup", "Clash"]
    assert body["events"][0]["location"] == "Zoom"
    assert body["events"][0]["version"]
    assert "description" not in body["events"][0]


def test_range_uses_the_owners_local_days(synced):
    # 06:00 UTC is 09:00 in Nairobi on the 18th, so the 17th is empty and the 18th is not.
    assert synced.get(EVENTS, {"from": "2026-11-17", "to": "2026-11-17"}).json()["events"] == []
    assert len(synced.get(EVENTS, {"from": "2026-11-18", "to": "2026-11-18"}).json()["events"]) == 2


def test_not_connected_is_explicit(client_a: AuthedClient):
    body = client_a.get(EVENTS, {"from": "2026-11-18", "to": "2026-11-18"}).json()
    assert body["available"] is False
    assert body["reason"] == "calendar_not_connected"
    assert body["events"] == []


def test_bad_ranges_are_rejected(client_a: AuthedClient):
    assert client_a.get(EVENTS).status_code == 400
    assert client_a.get(EVENTS, {"from": "x", "to": "2026-11-18"}).status_code == 400
    assert client_a.get(EVENTS, {"from": "2026-11-19", "to": "2026-11-18"}).status_code == 400
    far = (datetime(2026, 11, 1) + timedelta(days=200)).date().isoformat()
    assert client_a.get(EVENTS, {"from": "2026-11-01", "to": far}).status_code == 400


def test_other_owners_see_nothing(synced, client_b: AuthedClient):
    body = client_b.get(EVENTS, {"from": "2026-11-18", "to": "2026-11-18"}).json()
    assert body["events"] == []
    assert client_b.get(SUMMARY, {"date": "2026-11-18"}).json()["available"] is False


def test_unauthenticated_requests_are_refused(client):
    assert client.get(EVENTS, {"from": "2026-11-18", "to": "2026-11-18"}).status_code == 401
    assert client.get(SUMMARY).status_code == 401


def test_day_summary_reports_busy_time_conflicts_and_free_windows(synced, monkeypatch):
    # The view reads the wall clock; pin it so past free time is not trimmed away.
    monkeypatch.setattr("django.utils.timezone.now", lambda: at(17, 8))
    body = synced.get(SUMMARY, {"scope": "day", "date": "2026-11-18"}).json()
    assert body["available"] is True
    assert body["event_count"] == 2
    assert body["busy_minutes"] == 90  # 09:00-10:30 local, overlap counted once
    assert len(body["conflicts"]) == 1
    assert body["conflicts"][0]["overlap_minutes"] == 30
    assert body["free_windows"][0]["starts_at"].startswith("2026-11-18T07:30")
    assert body["assumptions"]


def test_week_summary_covers_monday_to_sunday(synced):
    body = synced.get(SUMMARY, {"scope": "week", "date": "2026-11-19"}).json()
    assert (body["from"], body["to"]) == ("2026-11-16", "2026-11-22")
    assert len(body["days"]) == 7


def test_summary_validates_input(client_a: AuthedClient):
    assert client_a.get(SUMMARY, {"scope": "year"}).status_code == 400
    assert client_a.get(SUMMARY, {"date": "nope"}).status_code == 400
    assert client_a.get(SUMMARY, {"date": "2030-01-01"}).status_code == 400
