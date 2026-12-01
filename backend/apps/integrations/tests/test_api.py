from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.integrations.models import Integration, IntegrationStatus, OAuthCredential
from apps.mailbox import tasks
from tests.auth_fixtures import AuthedClient
from tests.mail_fixtures import make_connected, state_from

pytestmark = pytest.mark.django_db
BASE = "/api/v1/integrations"


def _connect_url(client: AuthedClient) -> str:
    response = client.post(f"{BASE}/connect", {"provider": "google", "kind": "mail"}, format="json")
    assert response.status_code == 200
    return str(response.json()["authorization_url"])


def test_connect_returns_a_consent_url(client_a: AuthedClient, fake_google):
    url = _connect_url(client_a)
    assert url.startswith("https://accounts.google.com/")
    assert state_from(url)


def test_connect_without_server_configuration_is_503(client_a: AuthedClient, settings):
    settings.GOOGLE_OAUTH_CLIENT_ID = ""
    settings.GOOGLE_OAUTH_CLIENT_SECRET = ""
    response = client_a.post(
        f"{BASE}/connect", {"provider": "google", "kind": "mail"}, format="json"
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "provider_not_configured"


@pytest.mark.parametrize(
    "body", [{}, {"provider": "yahoo", "kind": "mail"}, {"provider": "google", "kind": "files"}]
)
def test_connect_validates_input(client_a: AuthedClient, fake_google, body):
    assert client_a.post(f"{BASE}/connect", body, format="json").status_code == 400


def test_callback_needs_no_bearer_token_and_connects_the_state_owner(
    client_a: AuthedClient, fake_google
):
    state = state_from(_connect_url(client_a))
    response = APIClient().get(f"{BASE}/oauth/callback", {"state": state, "code": "abc"})
    assert response.status_code == 200
    assert response.json()["status"] == "connected"
    listed = client_a.get(BASE).json()["results"]
    assert [i["status"] for i in listed] == ["connected"]
    assert listed[0]["external_account_id"] == "owner@example.com"
    assert "token" not in str(listed).lower().replace("granted_scopes", "")


def test_callback_replay_and_garbage_are_400(client_a: AuthedClient, fake_google):
    state = state_from(_connect_url(client_a))
    anonymous = APIClient()
    assert (
        anonymous.get(f"{BASE}/oauth/callback", {"state": state, "code": "abc"}).status_code == 200
    )
    again = anonymous.get(f"{BASE}/oauth/callback", {"state": state, "code": "abc"})
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_oauth_state"
    assert anonymous.get(f"{BASE}/oauth/callback").status_code == 400


def test_callback_redirects_to_the_app_when_configured(
    client_a: AuthedClient, fake_google, settings
):
    settings.OAUTH_POST_CONNECT_URL = "https://app.example.com/connected"
    state = state_from(_connect_url(client_a))
    ok = APIClient().get(f"{BASE}/oauth/callback", {"state": state, "code": "abc"})
    assert ok.status_code == 302
    assert ok["Location"] == "https://app.example.com/connected?status=connected"
    denied = APIClient().get(f"{BASE}/oauth/callback", {"state": "nope", "error": "access_denied"})
    assert denied.status_code == 302
    assert (
        denied["Location"]
        == "https://app.example.com/connected?status=error&reason=invalid_oauth_state"
    )


def test_user_denying_consent_is_a_clean_400(client_a: AuthedClient, fake_google):
    state = state_from(_connect_url(client_a))
    response = APIClient().get(f"{BASE}/oauth/callback", {"state": state, "error": "access_denied"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "oauth_denied"
    assert not Integration.objects.exists()


def test_disconnect_over_http(client_a: AuthedClient, fake_google):
    integration = make_connected(client_a.user, fake_google, sync=False)
    response = client_a.delete(f"{BASE}/{integration.pk}")
    assert response.status_code == 200
    assert response.json()["status"] == "revoked"
    assert not OAuthCredential.objects.exists()
    assert client_a.delete(f"{BASE}/{integration.pk}").status_code == 200


def test_manual_sync_is_accepted_then_rate_limited(
    client_a: AuthedClient, fake_google, monkeypatch, django_capture_on_commit_callbacks
):
    queued: list[str] = []
    monkeypatch.setattr(tasks.sync_integration_task, "delay", lambda i: queued.append(i))
    integration = make_connected(client_a.user, fake_google)
    Integration.objects.filter(pk=integration.pk).update(
        last_synced_at=timezone.now() - timedelta(minutes=5)
    )
    with django_capture_on_commit_callbacks(execute=True):
        first = client_a.post(f"{BASE}/{integration.pk}/sync")
    assert first.status_code == 202
    assert queued == [str(integration.pk)]
    Integration.objects.filter(pk=integration.pk).update(last_synced_at=timezone.now())
    again = client_a.post(f"{BASE}/{integration.pk}/sync")
    assert again.status_code == 429
    assert again.json()["error"]["code"] == "sync_too_soon"


def test_sync_of_a_disconnected_integration_conflicts(client_a: AuthedClient, fake_google):
    integration = make_connected(client_a.user, fake_google, sync=False)
    Integration.objects.filter(pk=integration.pk).update(status=IntegrationStatus.REVOKED)
    assert client_a.post(f"{BASE}/{integration.pk}/sync").status_code == 409


def test_listing_is_owner_scoped_and_authenticated(
    client_a: AuthedClient, client_b: AuthedClient, fake_google
):
    make_connected(client_a.user, fake_google, sync=False)
    assert len(client_a.get(BASE).json()["results"]) == 1
    assert client_b.get(BASE).json()["results"] == []
    assert APIClient().get(BASE).status_code == 401
    assert APIClient().post(f"{BASE}/connect", {}, format="json").status_code == 401
