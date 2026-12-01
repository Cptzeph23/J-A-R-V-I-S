"""The Gmail push webhook: authentication, acknowledgement and scenario 4."""

from __future__ import annotations

import base64
import json

import pytest
from rest_framework.test import APIClient

from apps.events.models import Event
from apps.integrations.models import Integration, IntegrationStatus
from tests.factories import UserFactory
from tests.mail_fixtures import connect

pytestmark = pytest.mark.django_db

URL = "/api/v1/webhooks/google-pubsub"
SECRET = "pubsub-secret-value-123"


@pytest.fixture(autouse=True)
def _secret(settings):
    settings.WEBHOOK_SHARED_SECRET = SECRET


@pytest.fixture
def syncs(monkeypatch):
    started: list[str] = []
    monkeypatch.setattr(
        "apps.events.webhooks.enqueue_sync_for",
        lambda integration: started.append(str(integration.pk)),
    )
    return started


def push(client: APIClient, address: str, message_id: str, *, token: str = SECRET):
    data = base64.b64encode(json.dumps({"emailAddress": address, "historyId": "99"}).encode())
    body = {"message": {"data": data.decode(), "messageId": message_id}, "subscription": "s"}
    return client.post(f"{URL}?token={token}", body, format="json")


@pytest.fixture
def mailbox(fake_google):
    owner = UserFactory()
    return owner, connect(owner)


def test_a_valid_push_records_one_event_and_starts_one_sync(mailbox, syncs):
    owner, integration = mailbox
    response = push(APIClient(), integration.external_account_id, "101")
    assert response.status_code == 204
    event = Event.objects.get()
    assert (event.owner_id, event.source, event.type) == (owner.pk, "gmail", "mail.push")
    assert event.payload == {"integration_id": str(integration.pk)}
    assert syncs == [str(integration.pk)]


def test_scenario_4_a_webhook_delivered_many_times_is_processed_once(mailbox, syncs):
    _, integration = mailbox
    client = APIClient()
    statuses = [
        push(client, integration.external_account_id, "same-id").status_code for _ in range(4)
    ]
    assert statuses == [204, 204, 204, 204]  # always acknowledged so the provider stops retrying
    event = Event.objects.get()
    assert event.duplicate_count == 3  # counted
    assert len(syncs) == 1  # dropped: one sync, not four


def test_different_message_ids_are_different_events(mailbox, syncs):
    _, integration = mailbox
    client = APIClient()
    push(client, integration.external_account_id, "a")
    push(client, integration.external_account_id, "b")
    assert Event.objects.count() == 2
    assert len(syncs) == 2


def test_the_mailbox_address_matches_case_insensitively(mailbox, syncs):
    _, integration = mailbox
    push(APIClient(), integration.external_account_id.upper(), "c")
    assert len(syncs) == 1


@pytest.mark.parametrize("token", ["", "wrong", SECRET + "x", SECRET[:-1]])
def test_a_wrong_or_missing_token_is_refused_and_nothing_is_recorded(mailbox, syncs, token):
    _, integration = mailbox
    response = push(APIClient(), integration.external_account_id, "d", token=token)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_webhook_token"
    assert Event.objects.count() == 0
    assert syncs == []


def test_without_a_configured_secret_every_request_is_refused(mailbox, settings):
    settings.WEBHOOK_SHARED_SECRET = ""
    _, integration = mailbox
    assert push(APIClient(), integration.external_account_id, "e", token="").status_code == 401


def test_an_unknown_mailbox_is_acknowledged_and_dropped_silently(syncs, fake_google):
    response = push(APIClient(), "nobody@example.com", "f")
    assert response.status_code == 204
    assert (Event.objects.count(), syncs) == (0, [])


def test_a_mailbox_that_needs_reconnecting_is_not_synced(mailbox, syncs):
    _, integration = mailbox
    Integration.objects.filter(pk=integration.pk).update(status=IntegrationStatus.REAUTH_REQUIRED)
    assert push(APIClient(), integration.external_account_id, "g").status_code == 204
    assert (Event.objects.count(), syncs) == (0, [])


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"message": "text"},
        {"message": {"messageId": "1"}},
        {"message": {"messageId": "1", "data": "!!not base64!!"}},
        {"message": {"messageId": "1", "data": base64.b64encode(b"not json").decode()}},
        {"message": {"messageId": "1", "data": base64.b64encode(b"[1]").decode()}},
        {"message": {"data": base64.b64encode(b'{"emailAddress":"a@b.c"}').decode()}},
    ],
)
def test_malformed_bodies_are_acknowledged_without_effect(mailbox, syncs, body):
    response = APIClient().post(f"{URL}?token={SECRET}", body, format="json")
    assert response.status_code == 204
    assert (Event.objects.count(), syncs) == (0, [])


def test_non_json_and_oversized_bodies_do_not_crash(mailbox, syncs):
    client = APIClient()
    assert client.post(f"{URL}?token={SECRET}", "x=y", content_type="text/plain").status_code == 204
    big = "a" * 20000
    assert (
        client.post(
            f"{URL}?token={SECRET}", json.dumps({"x": big}), content_type="application/json"
        )
    ).status_code == 204


def test_unknown_providers_are_404(mailbox):
    response = APIClient().post("/api/v1/webhooks/other?token=" + SECRET, {}, format="json")
    assert response.status_code == 404


def test_the_webhook_is_throttled_at_120_a_minute(fake_google):
    client = APIClient()
    codes = [push(client, "nobody@example.com", f"t{i}").status_code for i in range(122)]
    assert codes[:120] == [204] * 120
    assert codes[120:] == [429, 429]
