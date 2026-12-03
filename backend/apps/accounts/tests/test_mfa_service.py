"""TOTP primitives, replay protection, recovery codes and the lockout (threat T01)."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta

import pytest
from rest_framework.exceptions import AuthenticationFailed, Throttled

from apps.accounts.models import MfaCredential, MfaRecoveryCode
from apps.accounts.services import auth, mfa
from apps.audit.models import AuditEntry
from apps.common import secretbox
from apps.common.errors import ConflictError
from tests.auth_fixtures import enable_mfa
from tests.factories import DEFAULT_PASSWORD, UserFactory

RFC_SECRET = b"12345678901234567890"


@pytest.mark.parametrize(
    ("unix_time", "expected"),
    [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
    ],
)
def test_totp_matches_the_rfc_6238_vectors(unix_time, expected):
    # RFC 6238 appendix B (SHA-1), truncated to six digits.
    assert mfa.totp_at(RFC_SECRET, datetime.fromtimestamp(unix_time, tz=UTC)) == expected


def test_a_code_is_accepted_one_step_either_side_but_not_two():
    now = datetime(2026, 12, 1, 9, 0, 10, tzinfo=UTC)
    step = int(now.timestamp()) // 30
    for offset, accepted in [(-2, False), (-1, True), (0, True), (1, True), (2, False)]:
        at = datetime.fromtimestamp((step + offset) * 30, tz=UTC)
        found = mfa.matching_step(RFC_SECRET, mfa.totp_at(RFC_SECRET, at), now)
        assert (found is not None) is accepted, offset


@pytest.mark.parametrize(
    "bad", ["", "12345", "1234567", "abcdef", "12 3456", "\uff11\uff12\uff13\uff14\uff15\uff16"]
)
def test_malformed_codes_never_match(bad):
    assert mfa.matching_step(RFC_SECRET, bad, datetime.now(UTC)) is None


@pytest.mark.django_db
def test_enrolment_stores_a_sealed_secret_and_returns_it_once():
    user = UserFactory()
    enrollment = mfa.begin_enrollment(user)
    credential = MfaCredential.objects.get(owner=user)
    assert enrollment.secret not in credential.secret_sealed
    assert secretbox.open_sealed(credential.secret_sealed, f"mfa-secret:{user.id}") == (
        enrollment.secret
    )
    assert enrollment.otpauth_uri.startswith("otpauth://totp/")
    assert f"secret={enrollment.secret}" in enrollment.otpauth_uri
    assert "digits=6" in enrollment.otpauth_uri
    assert "period=30" in enrollment.otpauth_uri
    assert credential.confirmed_at is None
    assert not mfa.is_enabled(user)
    assert mfa.status(user).enrollment_pending


@pytest.mark.django_db
def test_a_sealed_secret_is_bound_to_its_owner():
    first, second = UserFactory(), UserFactory()
    mfa.begin_enrollment(first)
    sealed = MfaCredential.objects.get(owner=first).secret_sealed
    with pytest.raises(secretbox.SecretBoxError):
        secretbox.open_sealed(sealed, f"mfa-secret:{second.id}")


@pytest.mark.django_db
def test_a_pending_enrolment_does_not_change_login():
    user = UserFactory()
    mfa.begin_enrollment(user)
    result = auth.login(
        email=user.email, password=DEFAULT_PASSWORD, platform="web", device_name="Laptop"
    )
    assert isinstance(result, auth.TokenPair)


@pytest.mark.django_db
def test_confirmation_needs_a_valid_code_and_returns_ten_recovery_codes():
    user = UserFactory()
    enrollment = mfa.begin_enrollment(user)
    secret = base64.b32decode(enrollment.secret + "=" * (-len(enrollment.secret) % 8))
    now = datetime.now(UTC)
    with pytest.raises(AuthenticationFailed):
        mfa.confirm_enrollment(user, code="000000", now=now)
    assert not mfa.is_enabled(user)
    codes = mfa.confirm_enrollment(user, code=mfa.totp_at(secret, now), now=now)
    assert mfa.is_enabled(user)
    assert len(codes) == len(set(codes)) == 10
    assert all(len(c) == 11 and c[5] == "-" for c in codes)
    assert mfa.status(user).recovery_codes_remaining == 10
    stored = set(MfaRecoveryCode.objects.values_list("code_hash", flat=True))
    assert not stored & set(codes), "codes must be stored only as digests"


@pytest.mark.django_db
def test_enrolling_again_while_on_is_refused():
    user = UserFactory()
    enable_mfa(user)
    with pytest.raises(ConflictError):
        mfa.begin_enrollment(user)


@pytest.mark.django_db
def test_login_with_two_factor_returns_a_challenge_not_a_session():
    user = UserFactory()
    enable_mfa(user)
    result = auth.login(
        email=user.email, password=DEFAULT_PASSWORD, platform="android", device_name="Pixel"
    )
    assert isinstance(result, auth.MfaChallenge)
    assert user.devices.count() == 0 if hasattr(user, "devices") else True


@pytest.mark.django_db
def test_a_wrong_password_never_reaches_the_challenge():
    user = UserFactory()
    enable_mfa(user)
    with pytest.raises(AuthenticationFailed):
        auth.login(email=user.email, password="wrong-password", platform="web", device_name="x")


def challenge_for(user, **device):
    result = auth.login(
        email=user.email,
        password=DEFAULT_PASSWORD,
        platform=device.get("platform", "android"),
        device_name=device.get("name", "Pixel"),
    )
    assert isinstance(result, auth.MfaChallenge)
    return result.token


@pytest.mark.django_db
def test_a_valid_code_completes_login_and_creates_the_device():
    user = UserFactory()
    secret, _ = enable_mfa(user)
    now = datetime.now(UTC)
    pair = mfa.verify_login(challenge=challenge_for(user), code=mfa.totp_at(secret, now), now=now)
    assert pair.device.platform == "android"
    assert pair.device.name == "Pixel"
    assert pair.access_token
    actions = list(AuditEntry.objects.values_list("action", flat=True))
    assert "auth.mfa_succeeded" in actions
    assert "auth.login_succeeded" in actions


@pytest.mark.django_db
def test_a_code_cannot_be_used_twice():
    user = UserFactory()
    secret, _ = enable_mfa(user)
    now = datetime.now(UTC)
    code = mfa.totp_at(secret, now)
    mfa.verify_login(challenge=challenge_for(user), code=code, now=now)
    with pytest.raises(AuthenticationFailed):
        mfa.verify_login(challenge=challenge_for(user), code=code, now=now)
    # The previous step's code is also dead once a newer step was used.
    older = mfa.totp_at(secret, now - timedelta(seconds=30))
    with pytest.raises(AuthenticationFailed):
        mfa.verify_login(challenge=challenge_for(user), code=older, now=now)


@pytest.mark.django_db
def test_a_recovery_code_works_once_and_is_not_case_or_dash_sensitive():
    user = UserFactory()
    _, codes = enable_mfa(user)
    pair = mfa.verify_login(challenge=challenge_for(user), code=codes[0].upper().replace("-", " "))
    assert pair.access_token
    assert mfa.status(user).recovery_codes_remaining == 9
    with pytest.raises(AuthenticationFailed):
        mfa.verify_login(challenge=challenge_for(user), code=codes[0])
    assert any(
        e.detail.get("method") == "recovery_code"
        for e in AuditEntry.objects.filter(action="auth.mfa_succeeded")
    )


@pytest.mark.django_db
def test_another_owners_recovery_code_does_not_work():
    mine, theirs = UserFactory(), UserFactory()
    enable_mfa(mine)
    _, their_codes = enable_mfa(theirs)
    with pytest.raises(AuthenticationFailed):
        mfa.verify_login(challenge=challenge_for(mine), code=their_codes[0])


@pytest.mark.django_db
def test_repeated_wrong_codes_lock_the_factor_even_for_the_right_code():
    user = UserFactory()
    secret, _ = enable_mfa(user)
    now = datetime.now(UTC)
    token = challenge_for(user)
    for _ in range(5):
        with pytest.raises(AuthenticationFailed):
            mfa.verify_login(challenge=token, code="000000", now=now)
    with pytest.raises(Throttled):
        mfa.verify_login(challenge=token, code=mfa.totp_at(secret, now), now=now)
    assert AuditEntry.objects.filter(action="auth.mfa_locked").exists()


@pytest.mark.django_db
def test_failures_are_audited_without_the_attempted_code():
    user = UserFactory()
    enable_mfa(user)
    with pytest.raises(AuthenticationFailed):
        mfa.verify_login(challenge=challenge_for(user), code="123456")
    entry = AuditEntry.objects.get(action="auth.mfa_failed")
    assert "123456" not in str(entry.detail)
    assert entry.owner_id == user.id


@pytest.mark.django_db
def test_audit_never_holds_secrets_or_recovery_codes():
    user = UserFactory()
    enrollment = mfa.begin_enrollment(user)
    secret = base64.b32decode(enrollment.secret + "=" * (-len(enrollment.secret) % 8))
    now = datetime.now(UTC)
    codes = mfa.confirm_enrollment(user, code=mfa.totp_at(secret, now), now=now)
    dump = " ".join(str(e.detail) for e in AuditEntry.objects.all())
    assert enrollment.secret not in dump
    assert not any(c in dump for c in codes)


@pytest.mark.django_db
@pytest.mark.parametrize("break_it", ["expired", "tampered", "wrong_type", "inactive"])
def test_a_bad_challenge_is_refused(break_it):
    from apps.accounts import tokens

    user = UserFactory()
    secret, _ = enable_mfa(user)
    now = datetime.now(UTC)
    code = mfa.totp_at(secret, now)
    device = {"platform": "web", "name": "x", "app_version": "", "id": ""}
    if break_it == "expired":
        token, _ = tokens.issue_mfa_challenge(
            user_id=user.id, device=device, now=now - timedelta(hours=1)
        )
    elif break_it == "tampered":
        token, _ = tokens.issue_mfa_challenge(user_id=user.id, device=device)
        token = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    elif break_it == "wrong_type":
        token, _ = tokens.issue_access_token(user_id=user.id, device_id=user.id)
    else:
        token, _ = tokens.issue_mfa_challenge(user_id=user.id, device=device)
        user.is_active = False
        user.save(update_fields=["is_active"])
    with pytest.raises(AuthenticationFailed):
        mfa.verify_login(challenge=token, code=code, now=now)


@pytest.mark.django_db
def test_a_challenge_token_is_not_an_access_token():
    from apps.accounts import tokens

    user = UserFactory()
    enable_mfa(user)
    token = challenge_for(user)
    with pytest.raises(tokens.TokenError):
        tokens.decode_access_token(token)


@pytest.mark.django_db
def test_disabling_needs_password_and_code_and_removes_everything():
    user = UserFactory()
    secret, codes = enable_mfa(user)
    now = datetime.now(UTC)
    code = mfa.totp_at(secret, now)
    with pytest.raises(AuthenticationFailed):
        mfa.disable(user, password="wrong-password", code=code, now=now)
    with pytest.raises(AuthenticationFailed):
        mfa.disable(user, password=DEFAULT_PASSWORD, code="000000", now=now)
    assert mfa.is_enabled(user)
    mfa.disable(user, password=DEFAULT_PASSWORD, code=code, now=now)
    assert not mfa.is_enabled(user)
    assert not MfaCredential.objects.exists()
    assert not MfaRecoveryCode.objects.exists()
    assert isinstance(
        auth.login(email=user.email, password=DEFAULT_PASSWORD, platform="web", device_name="x"),
        auth.TokenPair,
    )
    assert codes  # the old codes are gone with the credential


@pytest.mark.django_db
def test_regenerating_recovery_codes_kills_the_old_ones():
    user = UserFactory()
    secret, old = enable_mfa(user)
    now = datetime.now(UTC)
    new = mfa.regenerate_recovery_codes(user, code=mfa.totp_at(secret, now), now=now)
    assert len(new) == 10
    assert not set(new) & set(old)
    with pytest.raises(AuthenticationFailed):
        mfa.verify_login(challenge=challenge_for(user), code=old[0])


@pytest.mark.django_db
def test_two_factor_belongs_to_one_owner_only():
    first, second = UserFactory(), UserFactory()
    secret, _ = enable_mfa(first)
    assert not mfa.is_enabled(second)
    now = datetime.now(UTC)
    # First owner's code is useless against the second owner's account.
    enable_mfa(second)
    with pytest.raises(AuthenticationFailed):
        mfa.verify_login(challenge=challenge_for(second), code=mfa.totp_at(secret, now), now=now)
