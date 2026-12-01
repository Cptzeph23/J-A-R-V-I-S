"""Sync behaviour against the in-memory provider (scenarios 3 and 10, cursor resume, logs)."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
import structlog
from django.utils import timezone

from apps.audit.models import AuditEntry
from apps.common import secretbox
from apps.integrations.models import Integration, IntegrationStatus, OAuthCredential
from apps.integrations.providers.base import (
    GrantRevoked,
    ProviderRateLimited,
    ProviderUnavailable,
)
from apps.mailbox import tasks
from apps.mailbox.hashing import sender_hash
from apps.mailbox.models import MailMessage
from apps.mailbox.sync import backoff_seconds, run_sync
from tests.factories import UserFactory
from tests.mail_fixtures import connect

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup(fake_google):
    owner = UserFactory()
    return owner, fake_google, connect(owner)


def _ids() -> set[str]:
    return set(MailMessage.objects.values_list("provider_message_id", flat=True))


def test_full_sync_stores_metadata_and_a_cursor(setup):
    owner, fake, integration = setup
    fake.add_message("m1", subject="Invoice due", sender="Billing <billing@shop.example>")
    fake.add_message("m2", subject="Lunch?", sender="friend@example.org")
    result = run_sync(integration.pk)
    assert (result.outcome, result.stored, result.full) == ("synced", 2, True)
    integration.refresh_from_db()
    assert integration.sync_cursor == str(fake.clock)
    assert integration.status == IntegrationStatus.CONNECTED
    assert integration.last_synced_at
    row = MailMessage.objects.get(provider_message_id="m2")
    assert secretbox.open_sealed(row.subject_sealed, f"mail.subject:{row.pk}") == "Lunch?"
    assert row.owner_id == owner.pk
    assert row.needs_reply
    assert row.is_unread


def test_nothing_readable_is_stored_for_subject_sender_or_body(setup):
    owner, fake, integration = setup
    fake.add_message("m1", subject="Secret plans", sender="alice@example.org", body="the body text")
    run_sync(integration.pk)
    row = MailMessage.objects.get()
    stored = " ".join(str(v) for v in vars(row).values()).lower()
    assert "secret plans" not in stored
    assert "alice@example.org" not in stored
    assert "the body text" not in stored
    assert row.from_hash == sender_hash(owner.pk, "Alice@Example.org")
    assert row.from_hash != sender_hash(UserFactory().pk, "alice@example.org")


def test_incremental_sync_applies_new_changed_and_deleted(setup):
    _, fake, integration = setup
    fake.add_message("m1")
    fake.add_message("m2")
    run_sync(integration.pk)
    fake.add_message("m3", labels=("INBOX",))
    fake.set_labels("m1", ("INBOX",))
    fake.delete_message("m2")
    result = run_sync(integration.pk)
    assert (result.outcome, result.full) == ("synced", False)
    assert _ids() == {"m1", "m3"}
    assert MailMessage.objects.get(provider_message_id="m1").is_unread is False
    assert run_sync(integration.pk).stored == 0


def test_resuming_from_the_cursor_after_a_partial_run(setup, settings):
    _, fake, integration = setup
    fake.add_message("seed")
    run_sync(integration.pk)
    fake.page_size = 2
    settings.MAIL_SYNC_MAX_MESSAGES_PER_RUN = 2
    for i in range(5):
        fake.add_message(f"n{i}")
    first = run_sync(integration.pk)
    assert first.outcome == "partial"
    integration.refresh_from_db()
    assert integration.next_sync_after <= timezone.now()  # picked up again at once
    mid = integration.sync_cursor
    assert _ids() < {"seed", *(f"n{i}" for i in range(5))}
    while run_sync(integration.pk).outcome == "partial":
        pass
    assert _ids() == {"seed", *(f"n{i}" for i in range(5))}
    assert MailMessage.objects.count() == 6
    integration.refresh_from_db()
    assert int(integration.sync_cursor) > int(mid)


def test_a_failure_midway_keeps_what_was_stored_and_resumes(setup):
    _, fake, integration = setup
    fake.add_message("seed")
    run_sync(integration.pk)
    for i in range(3):
        fake.add_message(f"n{i}")
    fake.page_size = 100
    before = integration.__class__.objects.get(pk=integration.pk).sync_cursor
    fake.failures[:] = []
    original = fake.get_metadata
    calls = {"n": 0}

    def flaky(token, message_id):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ProviderUnavailable("boom")
        return original(token, message_id)

    fake.get_metadata = flaky
    assert run_sync(integration.pk).outcome == "degraded"
    integration.refresh_from_db()
    assert integration.sync_cursor == before  # cursor did not skip the unprocessed page
    fake.get_metadata = original
    Integration.objects.filter(pk=integration.pk).update(next_sync_after=None)
    assert run_sync(integration.pk).outcome == "synced"
    assert _ids() == {"seed", "n0", "n1", "n2"}


def test_expired_history_triggers_a_full_resync(setup):
    _, fake, integration = setup
    fake.add_message("m1")
    run_sync(integration.pk)
    fake.add_message("m2")
    fake.delete_message("m1")
    fake.expire_history()
    result = run_sync(integration.pk)
    assert result.full is True
    assert result.outcome == "synced"
    assert _ids() == {"m2"}


def test_scenario_3_provider_outage_backs_off_degrades_and_loses_nothing(setup):
    _, fake, integration = setup
    fake.add_message("m1")
    run_sync(integration.pk)
    now = timezone.now()
    fake.fail_next(ProviderUnavailable("down"))
    assert run_sync(integration.pk, now=now).outcome == "degraded"
    integration.refresh_from_db()
    assert integration.status == IntegrationStatus.DEGRADED
    assert integration.consecutive_failures == 1
    assert integration.last_error == "provider_unavailable"
    assert integration.next_sync_after >= now + timedelta(seconds=15)
    assert _ids() == {"m1"}

    fake.fail_next(ProviderUnavailable("still down"))
    run_sync(integration.pk, now=now)
    integration.refresh_from_db()
    assert integration.consecutive_failures == 2

    fake.add_message("m2")
    assert run_sync(integration.pk, now=now).outcome == "synced"
    integration.refresh_from_db()
    assert integration.status == IntegrationStatus.CONNECTED
    assert integration.consecutive_failures == 0
    assert _ids() == {"m1", "m2"}


def test_rate_limit_retry_after_is_honoured(setup):
    _, fake, integration = setup
    now = timezone.now()
    fake.fail_next(ProviderRateLimited(900))
    run_sync(integration.pk, now=now)
    integration.refresh_from_db()
    assert integration.next_sync_after >= now + timedelta(seconds=900)
    assert integration.last_error == "provider_rate_limited"


def test_a_grant_rejected_during_sync_needs_reconnecting(setup):
    _owner, fake, integration = setup
    fake.fail_next(GrantRevoked("no"))
    assert run_sync(integration.pk).outcome == "reauth_required"
    integration.refresh_from_db()
    assert integration.status == IntegrationStatus.REAUTH_REQUIRED
    assert AuditEntry.objects.filter(action="integration.grant_lost").exists()
    assert run_sync(integration.pk).outcome == "busy"


def test_expired_token_is_refreshed_before_syncing(setup):
    _, fake, integration = setup
    OAuthCredential.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    fake.add_message("m1")
    assert run_sync(integration.pk).outcome == "synced"
    assert fake.refreshes == 1


def test_a_held_lease_blocks_a_second_run_and_a_stale_one_is_reclaimed(setup):
    _, _fake, integration = setup
    Integration.objects.filter(pk=integration.pk).update(
        sync_lease_until=timezone.now() + timedelta(minutes=3)
    )
    assert run_sync(integration.pk).outcome == "busy"
    Integration.objects.filter(pk=integration.pk).update(
        sync_lease_until=timezone.now() - timedelta(minutes=1)
    )
    assert run_sync(integration.pk).outcome == "synced"
    assert Integration.objects.get(pk=integration.pk).sync_lease_until is None


def test_unknown_integration_is_a_noop():
    assert run_sync(uuid.uuid4()).outcome == "busy"


@pytest.mark.parametrize(
    ("failures", "jitter", "retry_after", "low", "high"),
    [
        (0, 1.0, 0, 30, 30),
        (0, 0.0, 0, 15, 15),
        (3, 1.0, 0, 240, 240),
        (20, 1.0, 0, 3600, 3600),
        (1, 0.0, 500, 500, 500),
    ],
)
def test_backoff_is_exponential_capped_jittered(failures, jitter, retry_after, low, high):
    assert low <= backoff_seconds(failures, jitter, retry_after) <= high


def test_sync_due_enqueues_only_due_active_integrations(setup, monkeypatch):
    _, _fake, integration = setup
    other = connect(UserFactory())
    Integration.objects.filter(pk=integration.pk).update(
        next_sync_after=timezone.now() - timedelta(seconds=1)
    )
    Integration.objects.filter(pk=other.pk).update(
        next_sync_after=timezone.now() + timedelta(hours=1)
    )
    queued: list[str] = []
    monkeypatch.setattr(tasks.sync_integration_task, "delay", lambda i: queued.append(i))
    assert tasks.sync_due_task() == 1
    assert queued == [str(integration.pk)]


def test_no_token_code_or_verifier_ever_reaches_the_logs(fake_google, caplog):
    owner = UserFactory()
    fake_google.add_message("m1", subject="private subject")
    with structlog.testing.capture_logs() as captured, caplog.at_level("DEBUG"):
        integration = connect(owner, code="SECRET-AUTH-CODE")
        OAuthCredential.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        run_sync(integration.pk)
        fake_google.fail_next(ProviderUnavailable("down"))
        run_sync(integration.pk)
        fake_google.revoke_fails = True
        from apps.integrations.services import credentials

        credentials.disconnect(owner, integration.pk)
    text = repr(captured) + caplog.text
    verifier = fake_google.exchanged[0][1]
    for secret in (
        "SECRET-AUTH-CODE",
        "fake-access-",
        fake_google.REFRESH,
        verifier,
        "private subject",
        "client-secret",
    ):
        assert secret not in text
