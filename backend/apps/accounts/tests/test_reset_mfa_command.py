"""The break-glass reset for a lost authenticator."""

from __future__ import annotations

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts.models import MfaCredential, MfaRecoveryCode
from apps.accounts.services import auth, mfa
from apps.audit.models import AuditEntry
from apps.devices.models import Device
from tests.auth_fixtures import authenticate, enable_mfa
from tests.factories import DEFAULT_PASSWORD, UserFactory


@pytest.mark.django_db
def test_it_refuses_without_confirmation():
    user = UserFactory()
    enable_mfa(user)
    with pytest.raises(CommandError):
        call_command("reset_mfa", email=user.email)
    assert mfa.is_enabled(user)


@pytest.mark.django_db
def test_it_rejects_an_unknown_email():
    with pytest.raises(CommandError):
        call_command("reset_mfa", email="nobody@example.com", yes=True)


@pytest.mark.django_db
def test_it_removes_two_factor_signs_out_devices_and_audits():
    user, other = UserFactory(), UserFactory()
    client = authenticate(user)  # signed in before two-factor was turned on
    enable_mfa(user)
    enable_mfa(other)
    call_command("reset_mfa", email=user.email.upper(), yes=True)
    assert not mfa.is_enabled(user)
    assert mfa.is_enabled(other), "other owners are untouched"
    assert not MfaCredential.objects.filter(owner=user).exists()
    assert not MfaRecoveryCode.objects.filter(owner=user).exists()
    assert Device.objects.get(id=client.device.id).revoked_at is not None
    entry = AuditEntry.objects.get(action="auth.mfa_reset")
    assert entry.owner_id == user.id
    assert entry.detail == {"devices_signed_out": 1}
    assert isinstance(
        auth.login(email=user.email, password=DEFAULT_PASSWORD, platform="web", device_name="x"),
        auth.TokenPair,
    )
