from __future__ import annotations

import base64
import hashlib
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.audit.models import AuditEntry
from apps.common import secretbox
from apps.integrations.models import (
    Integration,
    IntegrationStatus,
    Kind,
    OAuthCredential,
    OAuthState,
    Provider,
)
from apps.integrations.services import oauth
from apps.integrations.services.errors import (
    InvalidOAuthStateError,
    OAuthDeniedError,
    ProviderNotConfiguredError,
    ScopeNotGrantedError,
)
from tests.factories import UserFactory
from tests.mail_fixtures import connect, state_from

pytestmark = pytest.mark.django_db


def _start(owner):
    return oauth.start_authorization(owner, provider=Provider.GOOGLE, kind=Kind.MAIL)


def test_requested_permissions_are_exactly_gmail_read_and_calendar_events():
    assert oauth.SCOPES == {
        Kind.MAIL: ("https://www.googleapis.com/auth/gmail.readonly",),
        Kind.CALENDAR: ("https://www.googleapis.com/auth/calendar.events",),
    }


def test_state_is_stored_hashed_and_verifier_sealed(fake_google):
    owner = UserFactory()
    url = _start(owner)
    state = state_from(url)
    row = OAuthState.objects.get()
    assert row.state_hash == hashlib.sha256(state.encode()).hexdigest()
    assert state not in row.state_hash
    assert row.code_verifier_sealed.startswith("v1.")
    assert row.expires_at > timezone.now()


def test_connect_stores_sealed_tokens_and_uses_the_pkce_verifier(fake_google):
    owner = UserFactory()
    url = _start(owner)
    challenge_in_url = url.split("cc=")[1]
    integration = oauth.complete_authorization(state=state_from(url), code="auth-code")
    code, verifier = fake_google.exchanged[0]
    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    assert code == "auth-code"
    assert challenge_in_url == expected
    assert integration.owner_id == owner.pk
    assert integration.status == IntegrationStatus.CONNECTED
    assert integration.external_account_id == "owner@example.com"
    cred = OAuthCredential.objects.get()
    assert fake_google.REFRESH not in cred.refresh_token_sealed
    assert "fake-access" not in cred.access_token_sealed
    assert (
        secretbox.open_sealed(cred.refresh_token_sealed, f"oauth.refresh:{cred.pk}")
        == fake_google.REFRESH
    )
    assert AuditEntry.objects.filter(action="integration.connected", owner_id=owner.pk).exists()


def test_state_is_single_use(fake_google):
    owner = UserFactory()
    state = state_from(_start(owner))
    oauth.complete_authorization(state=state, code="c")
    with pytest.raises(InvalidOAuthStateError):
        oauth.complete_authorization(state=state, code="c")
    assert len(fake_google.exchanged) == 1


def test_unknown_and_expired_state_are_refused(fake_google):
    with pytest.raises(InvalidOAuthStateError):
        oauth.complete_authorization(state="never-issued", code="c")
    owner = UserFactory()
    state = state_from(_start(owner))
    OAuthState.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(InvalidOAuthStateError):
        oauth.complete_authorization(state=state, code="c")
    assert not Integration.objects.exists()


def test_the_owner_comes_from_the_state_not_the_caller(fake_google):
    alice, mallory = UserFactory(), UserFactory()
    state = state_from(_start(alice))
    integration = oauth.complete_authorization(state=state, code="c")
    assert integration.owner_id == alice.pk
    assert not Integration.objects.filter(owner=mallory).exists()


def test_denied_consent_stores_nothing_and_burns_the_state(fake_google):
    owner = UserFactory()
    state = state_from(_start(owner))
    with pytest.raises(OAuthDeniedError):
        oauth.complete_authorization(state=state, code="", error="access_denied")
    assert not Integration.objects.exists()
    assert AuditEntry.objects.filter(action="integration.authorization_denied").exists()
    with pytest.raises(InvalidOAuthStateError):
        oauth.complete_authorization(state=state, code="c")


def test_no_refresh_token_means_no_connection(fake_google):
    fake_google.issue_refresh_on_exchange = False
    with pytest.raises(OAuthDeniedError):
        connect(UserFactory())
    assert not Integration.objects.exists()
    assert not OAuthCredential.objects.exists()


def test_missing_permission_is_refused(fake_google):
    fake_google.granted_scopes = ("openid",)
    with pytest.raises(ScopeNotGrantedError):
        connect(UserFactory())
    assert not Integration.objects.exists()


def test_unconfigured_provider_reports_503_error(settings, fake_google):
    settings.GOOGLE_OAUTH_REDIRECT_URI = ""
    with pytest.raises(ProviderNotConfiguredError):
        _start(UserFactory())


def test_reconnecting_a_different_account_discards_the_old_cache(fake_google):
    from apps.mailbox.models import MailMessage
    from apps.mailbox.sync import run_sync

    owner = UserFactory()
    fake_google.add_message("m1")
    integration = connect(owner)
    run_sync(integration.pk)
    assert MailMessage.objects.count() == 1
    fake_google.email = "other@example.com"
    again = connect(owner)
    assert again.pk == integration.pk
    assert again.sync_cursor == ""
    assert MailMessage.objects.count() == 0
