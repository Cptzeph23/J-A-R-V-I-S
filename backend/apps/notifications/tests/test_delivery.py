"""Delivery: fan-out, retry with backoff, permanent failures, and scenario 13."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apps.audit.models import AuditEntry
from apps.devices.models import Device
from apps.notifications.models import (
    DeliveryStatus,
    Notification,
    NotificationDelivery,
    NotificationState,
)
from apps.notifications.providers.base import (
    ProviderNotConfigured,
    ProviderRateLimited,
    ProviderUnavailable,
    PushRejected,
    PushTokenInvalid,
)
from apps.notifications.services import delivery
from tests.factories import UserFactory
from tests.notification_fixtures import register_device, retry_time

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def ready(owner, **kw) -> Notification:
    return Notification.objects.create(
        owner=owner,
        category="mail",
        priority=kw.pop("priority", "high"),
        title="Important email",
        body="An email may need your attention.",
        data={"screen": "mail"},
        group_key="mail.important",
        state=NotificationState.READY,
    )


def sent_to(owner, notification) -> NotificationDelivery:
    delivery.fan_out(notification.pk, NOW)
    return NotificationDelivery.objects.get(notification=notification)


def test_fan_out_creates_one_delivery_per_device_with_a_token():
    owner = UserFactory()
    register_device(owner)
    register_device(owner)
    Device.objects.create(owner=owner, platform="web", name="no push")  # no token
    revoked = register_device(owner)
    Device.objects.filter(pk=revoked.pk).update(revoked_at=NOW)
    note = ready(owner)
    result = delivery.fan_out(note.pk, NOW)
    assert result.created == 2
    note.refresh_from_db()
    assert (note.state, note.dispatched_at) == ("dispatched", NOW)


def test_fan_out_is_idempotent():
    owner = UserFactory()
    register_device(owner)
    note = ready(owner)
    assert delivery.fan_out(note.pk, NOW).created == 1
    again = delivery.fan_out(note.pk, NOW)
    assert (again.created, again.delivery_ids) == (0, [])
    assert NotificationDelivery.objects.count() == 1


def test_other_owners_devices_are_never_targeted():
    owner, other = UserFactory(), UserFactory()
    register_device(other)
    note = ready(owner)
    assert delivery.fan_out(note.pk, NOW).created == 0


def test_a_successful_send_records_status_and_sends_generic_content(fake_push):
    owner = UserFactory()
    register_device(owner, token="the-device-token-" + "x" * 20)
    note = ready(owner)
    row = sent_to(owner, note)
    assert delivery.send_delivery(row.pk, NOW) == "sent"
    row.refresh_from_db()
    assert (row.status, row.attempts, row.sent_at, row.last_error) == ("sent", 1, NOW, "")
    token, message = fake_push.sent[0]
    assert token.startswith("the-device-token-")
    assert (message.title, message.collapse_key) == ("Important email", str(note.pk))
    assert message.high_priority is True
    assert message.data["notification_id"] == str(note.pk)


def test_a_sent_delivery_is_never_sent_again(fake_push):
    owner = UserFactory()
    register_device(owner)
    row = sent_to(owner, ready(owner))
    delivery.send_delivery(row.pk, NOW)
    assert delivery.send_delivery(row.pk, NOW + timedelta(hours=1)) == "skipped"
    assert len(fake_push.sent) == 1


def test_scenario_13_provider_outage_retries_with_backoff_then_delivers_once(fake_push):
    owner = UserFactory()
    register_device(owner)
    row = sent_to(owner, ready(owner))
    fake_push.fail_next(ProviderUnavailable("down"), ProviderUnavailable("down"))

    assert delivery.send_delivery(row.pk, NOW) == "failed_retry"
    first_wait = retry_time(row) - NOW
    assert (row.status, row.attempts, row.last_error) == ("failed_retry", 1, "provider_unavailable")
    assert timedelta(seconds=15) <= first_wait <= timedelta(seconds=30)  # visible, not lost

    assert delivery.send_delivery(row.pk, NOW + timedelta(seconds=1)) == "skipped"  # too early
    later = retry_time(row) + timedelta(seconds=1)
    assert delivery.send_delivery(row.pk, later) == "failed_retry"
    row.refresh_from_db()
    assert row.attempts == 2
    assert retry_time(row) - later >= timedelta(seconds=30)  # backoff grew

    recovered = retry_time(row) + timedelta(seconds=1)
    assert delivery.send_delivery(row.pk, recovered) == "sent"
    assert len(fake_push.sent) == 1  # no duplicate on recovery
    row.refresh_from_db()
    assert (row.status, row.attempts) == ("sent", 3)


def test_retry_after_from_the_provider_is_honoured(fake_push):
    owner = UserFactory()
    register_device(owner)
    row = sent_to(owner, ready(owner))
    fake_push.fail_next(ProviderRateLimited(900))
    delivery.send_delivery(row.pk, NOW)
    assert retry_time(row) - NOW >= timedelta(seconds=900)
    assert row.last_error == "provider_rate_limited"


def test_gives_up_after_the_attempt_limit_and_says_so(fake_push, settings):
    settings.NOTIFICATION_MAX_ATTEMPTS = 3
    owner = UserFactory()
    register_device(owner)
    row = sent_to(owner, ready(owner))
    fake_push.always_fail = ProviderUnavailable("down")
    when = NOW
    for _ in range(3):
        delivery.send_delivery(row.pk, when)
        row.refresh_from_db()
        when = (row.next_attempt_at or when) + timedelta(seconds=1)
    assert (row.status, row.last_error, row.attempts) == ("failed_permanent", "gave_up", 3)
    assert delivery.due_delivery_ids(when + timedelta(days=1)) == []


def test_an_invalid_token_fails_permanently_and_is_forgotten(fake_push):
    owner = UserFactory()
    device = register_device(owner)
    row = sent_to(owner, ready(owner))
    fake_push.fail_next(PushTokenInvalid("gone"))
    assert delivery.send_delivery(row.pk, NOW) == "failed_permanent"
    row.refresh_from_db()
    device.refresh_from_db()
    assert row.last_error == "token_invalid"
    assert (device.push_token_hash, device.push_token_sealed, device.push_provider) == ("", "", "")
    assert AuditEntry.objects.filter(action="device.push_token_dropped").count() == 1
    assert delivery.fan_out(ready(owner).pk, NOW).created == 0  # no longer targeted


@pytest.mark.parametrize(
    ("error", "code"),
    [(ProviderNotConfigured("no"), "provider_not_configured"), (PushRejected("no"), "rejected")],
)
def test_non_retryable_errors_fail_permanently(fake_push, error, code):
    owner = UserFactory()
    register_device(owner)
    row = sent_to(owner, ready(owner))
    fake_push.fail_next(error)
    assert delivery.send_delivery(row.pk, NOW) == "failed_permanent"
    row.refresh_from_db()
    assert (row.last_error, row.attempts) == (code, 1)


def test_an_unexpected_provider_bug_is_retried_not_lost(fake_push):
    owner = UserFactory()
    register_device(owner)
    row = sent_to(owner, ready(owner))
    fake_push.fail_next(RuntimeError("boom"))
    assert delivery.send_delivery(row.pk, NOW) == "failed_retry"
    row.refresh_from_db()
    assert row.last_error == "runtimeerror"


def test_apns_registrations_fail_visibly_until_ios_exists():
    owner = UserFactory()
    register_device(owner, provider="apns")
    row = sent_to(owner, ready(owner))
    assert delivery.send_delivery(row.pk, NOW) == "failed_permanent"
    row.refresh_from_db()
    assert row.last_error == "provider_not_configured"


def test_a_revoked_device_is_not_sent_to(fake_push):
    owner = UserFactory()
    device = register_device(owner)
    row = sent_to(owner, ready(owner))
    Device.objects.filter(pk=device.pk).update(revoked_at=NOW)
    assert delivery.send_delivery(row.pk, NOW) == "failed_permanent"
    assert fake_push.sent == []


def test_a_worker_that_died_holding_the_lease_is_retried_after_the_lease_expires(fake_push):
    owner = UserFactory()
    register_device(owner)
    row = sent_to(owner, ready(owner))
    NotificationDelivery.objects.filter(pk=row.pk).update(lease_until=NOW + timedelta(minutes=2))
    assert delivery.send_delivery(row.pk, NOW + timedelta(seconds=30)) == "skipped"
    assert row.pk not in delivery.due_delivery_ids(NOW + timedelta(seconds=30))
    after = NOW + timedelta(minutes=3)
    assert row.pk in delivery.due_delivery_ids(after)
    assert delivery.send_delivery(row.pk, after) == "sent"


def test_acknowledge_marks_read_once_and_the_device_delivery_opened(fake_push):
    owner = UserFactory()
    device = register_device(owner)
    note = ready(owner)
    row = sent_to(owner, note)
    delivery.send_delivery(row.pk, NOW)
    delivery.acknowledge(note, device.pk, NOW)
    delivery.acknowledge(note, device.pk, NOW + timedelta(hours=1))
    note.refresh_from_db()
    row.refresh_from_db()
    assert note.read_at == NOW
    assert (row.status, row.acked_at) == (DeliveryStatus.DELIVERED_ACK, NOW)


@pytest.mark.parametrize(("attempts", "low", "high"), [(1, 15, 30), (2, 30, 60), (5, 240, 480)])
def test_backoff_grows_and_is_capped(attempts, low, high):
    assert low <= delivery.backoff_seconds(attempts, 0.0) <= high
    assert delivery.backoff_seconds(attempts, 1.0) == high
    assert delivery.backoff_seconds(40, 1.0) == delivery.MAX_BACKOFF_SECONDS
