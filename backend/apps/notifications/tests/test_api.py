from __future__ import annotations

from datetime import UTC, datetime

import pytest

from apps.notifications.models import Notification, NotificationDelivery
from apps.notifications.services import delivery
from tests.auth_fixtures import AuthedClient
from tests.notification_fixtures import register_device

pytestmark = pytest.mark.django_db

LIST = "/api/v1/notifications"
PREFS = "/api/v1/notification-preferences"
NOW = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def note(owner, *, state="dispatched", title="Important email", priority="high") -> Notification:
    return Notification.objects.create(
        owner=owner,
        category="mail",
        priority=priority,
        title=title,
        body="An email may need your attention.",
        group_key="mail.important",
        state=state,
    )


def test_list_is_owner_scoped_newest_first_and_shows_delivery_status(
    client_a: AuthedClient, client_b: AuthedClient, fake_push
):
    mine = note(client_a.user, title="first")
    note(client_a.user, title="second")
    note(client_b.user, title="not mine")
    device = register_device(client_a.user)
    row = NotificationDelivery.objects.create(
        owner=client_a.user,
        notification=mine,
        device=device,
        provider="fcm",
        status="failed_retry",
        attempts=2,
        last_error="provider_unavailable",
    )
    body = client_a.get(LIST).json()
    assert [n["title"] for n in body["results"]] == ["second", "first"]
    shown = next(n for n in body["results"] if n["title"] == "first")["deliveries"][0]
    assert (shown["status"], shown["attempts"], shown["last_error"]) == (
        "failed_retry",
        2,
        "provider_unavailable",
    )
    assert shown["device_name"] == device.name
    assert str(row.pk) == shown["id"]


def test_filters_and_validation(client_a: AuthedClient):
    note(client_a.user, title="held", state="held")
    unread = note(client_a.user, title="read")
    Notification.objects.filter(pk=unread.pk).update(read_at=NOW)
    note(client_a.user, title="unread")
    titles = lambda **q: sorted(n["title"] for n in client_a.get(LIST, q).json()["results"])  # noqa: E731
    assert titles(unread="true") == ["held", "unread"]
    assert titles(unread="false") == ["read"]
    assert titles(state="held") == ["held"]
    assert client_a.get(LIST, {"unread": "maybe"}).status_code == 400


def test_unauthenticated_requests_are_refused(client):
    assert client.get(LIST).status_code == 401
    assert client.get(PREFS).status_code == 401


def test_ack_marks_read_and_the_calling_devices_delivery_opened(client_a: AuthedClient, fake_push):
    device = client_a.device
    from apps.devices.services import push

    push.register(device, provider="fcm", token="t" * 30)
    n = note(client_a.user)
    row = delivery.fan_out(n.pk, NOW)  # not ready: nothing happens, so build the row directly
    assert row.created == 0
    d = NotificationDelivery.objects.create(
        owner=client_a.user, notification=n, device=device, provider="fcm", status="sent"
    )
    response = client_a.post(f"/api/v1/notifications/{n.pk}/ack")
    assert response.status_code == 200
    assert response.json()["read_at"] is not None
    d.refresh_from_db()
    assert d.status == "delivered_ack"
    assert client_a.post(f"/api/v1/notifications/{n.pk}/ack").status_code == 200  # idempotent


def test_ack_of_another_owners_notification_is_404(client_a: AuthedClient, client_b: AuthedClient):
    theirs = note(client_b.user)
    assert client_a.post(f"/api/v1/notifications/{theirs.pk}/ack").status_code == 404
    theirs.refresh_from_db()
    assert theirs.read_at is None


def test_preferences_default_to_everything_on_and_no_quiet_hours(client_a: AuthedClient):
    body = client_a.get(PREFS).json()
    assert [p["category"] for p in body["preferences"]] == [
        "mail",
        "calendar",
        "approvals",
        "system",
    ]
    assert all(p["enabled"] and p["min_priority"] == "low" for p in body["preferences"])
    assert body["quiet_hours"] == {
        "start": None,
        "end": None,
        "critical_overrides_quiet": False,
        "timezone": "Africa/Nairobi",
    }


def test_preferences_can_be_changed_partially_and_cleared(client_a: AuthedClient):
    put = client_a.put(
        PREFS,
        {
            "preferences": [{"category": "mail", "enabled": False, "min_priority": "high"}],
            "quiet_hours": {"start": "22:00", "end": "07:00", "critical_overrides_quiet": True},
        },
        format="json",
    )
    assert put.status_code == 200
    body = client_a.get(PREFS).json()
    mail = next(p for p in body["preferences"] if p["category"] == "mail")
    assert (mail["enabled"], mail["min_priority"]) == (False, "high")
    assert body["quiet_hours"]["start"] == "22:00"
    assert body["quiet_hours"]["critical_overrides_quiet"] is True

    client_a.put(PREFS, {"quiet_hours": {"start": None, "end": None}}, format="json")
    cleared = client_a.get(PREFS).json()
    assert cleared["quiet_hours"]["start"] is None
    assert next(p for p in cleared["preferences"] if p["category"] == "mail")["enabled"] is False


@pytest.mark.parametrize(
    "body",
    [
        {"quiet_hours": {"start": "22:00", "end": None}},
        {"quiet_hours": {"start": "25:00", "end": "07:00"}},
        {"preferences": [{"category": "weather", "enabled": True}]},
        {"preferences": [{"category": "mail", "enabled": True, "min_priority": "urgent"}]},
        {
            "preferences": [
                {"category": "mail", "enabled": True},
                {"category": "mail", "enabled": False},
            ]
        },
    ],
)
def test_invalid_preferences_are_rejected_and_change_nothing(client_a: AuthedClient, body):
    assert client_a.put(PREFS, body, format="json").status_code == 400
    assert client_a.get(PREFS).json()["quiet_hours"]["start"] is None


def test_preferences_are_per_owner(client_a: AuthedClient, client_b: AuthedClient):
    client_a.put(PREFS, {"preferences": [{"category": "mail", "enabled": False}]}, format="json")
    mail = next(p for p in client_b.get(PREFS).json()["preferences"] if p["category"] == "mail")
    assert mail["enabled"] is True
