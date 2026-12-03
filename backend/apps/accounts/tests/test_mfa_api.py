"""Two-factor over HTTP: the 202 challenge, the verify step and the management endpoints."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier

import pytest
from django.db import connection
from rest_framework.test import APIClient

from apps.accounts.services import mfa
from apps.audit.models import AuditEntry
from tests.auth_fixtures import enable_mfa
from tests.factories import DEFAULT_PASSWORD, UserFactory

LOGIN = "/api/v1/auth/login"
VERIFY = "/api/v1/auth/mfa/verify"
BASE = "/api/v1/auth/mfa"
ME_DEVICES = "/api/v1/devices"


def do_login(email: str, password: str = DEFAULT_PASSWORD):
    return APIClient().post(
        LOGIN,
        {"email": email, "password": password, "device": {"platform": "web", "name": "Laptop"}},
        format="json",
    )


def now_code(secret: bytes) -> str:
    return mfa.totp_at(secret, datetime.now(UTC))


@pytest.mark.django_db
def test_login_without_two_factor_is_unchanged():
    user = UserFactory()
    response = do_login(user.email)
    assert response.status_code == 200
    assert {"access_token", "refresh_token", "device"} <= set(response.json())


@pytest.mark.django_db
def test_login_with_two_factor_returns_202_and_no_tokens():
    user = UserFactory()
    enable_mfa(user)
    response = do_login(user.email)
    assert response.status_code == 202
    body = response.json()
    assert body["mfa_required"] is True
    assert body["mfa_token"]
    assert body["mfa_expires_at"]
    assert "access_token" not in body
    assert "refresh_token" not in body


@pytest.mark.django_db
def test_the_challenge_token_cannot_call_the_api():
    user = UserFactory()
    enable_mfa(user)
    token = do_login(user.email).json()["mfa_token"]
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert client.get(ME_DEVICES).status_code == 401


@pytest.mark.django_db
def test_verify_completes_login_and_the_session_works():
    user = UserFactory()
    secret, _ = enable_mfa(user)
    token = do_login(user.email).json()["mfa_token"]
    response = APIClient().post(
        VERIFY, {"mfa_token": token, "code": now_code(secret)}, format="json"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["device"]["platform"] == "web"
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {body['access_token']}")
    assert client.get(ME_DEVICES).status_code == 200


@pytest.mark.django_db
def test_verify_with_a_wrong_code_is_401_in_the_error_envelope():
    user = UserFactory()
    enable_mfa(user)
    token = do_login(user.email).json()["mfa_token"]
    response = APIClient().post(VERIFY, {"mfa_token": token, "code": "000000"}, format="json")
    assert response.status_code == 401
    assert "error" in response.json()


@pytest.mark.django_db
def test_verify_validates_its_input():
    response = APIClient().post(VERIFY, {"mfa_token": "x"}, format="json")
    assert response.status_code == 400


@pytest.mark.django_db
def test_verify_locks_after_repeated_failures_with_retry_after():
    user = UserFactory()
    secret, _ = enable_mfa(user)
    token = do_login(user.email).json()["mfa_token"]
    for _ in range(5):
        APIClient().post(VERIFY, {"mfa_token": token, "code": "000000"}, format="json")
    locked = APIClient().post(VERIFY, {"mfa_token": token, "code": now_code(secret)}, format="json")
    assert locked.status_code == 429
    assert locked.headers.get("Retry-After")


@pytest.mark.django_db(transaction=True)
def test_a_code_submitted_twice_at_once_gives_exactly_one_session():
    user = UserFactory()
    secret, _ = enable_mfa(user)
    code = now_code(secret)
    tokens = [do_login(user.email).json()["mfa_token"] for _ in range(2)]
    barrier = Barrier(2)

    def attempt(token: str) -> int:
        try:
            barrier.wait(timeout=10)
            return (
                APIClient()
                .post(VERIFY, {"mfa_token": token, "code": code}, format="json")
                .status_code
            )
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        statuses = sorted(pool.map(attempt, tokens))
    assert statuses == [200, 401]


@pytest.fixture
def authed(client_a):
    return client_a


@pytest.mark.django_db
def test_status_reports_off_then_pending_then_on(authed):
    assert authed.get(BASE).json() == {
        "enabled": False,
        "enrollment_pending": False,
        "recovery_codes_remaining": 0,
    }
    enrollment = authed.post(f"{BASE}/enroll").json()
    assert enrollment["secret"]
    assert enrollment["otpauth_uri"].startswith("otpauth://totp/")
    assert authed.get(BASE).json()["enrollment_pending"] is True
    secret = base64.b32decode(enrollment["secret"] + "=" * (-len(enrollment["secret"]) % 8))
    confirm = authed.post(f"{BASE}/confirm", {"code": now_code(secret)}, format="json")
    assert confirm.status_code == 200
    assert len(confirm.json()["recovery_codes"]) == 10
    assert authed.get(BASE).json() == {
        "enabled": True,
        "enrollment_pending": False,
        "recovery_codes_remaining": 10,
    }


@pytest.mark.django_db
def test_confirm_with_a_wrong_code_leaves_it_off(authed):
    authed.post(f"{BASE}/enroll")
    response = authed.post(f"{BASE}/confirm", {"code": "000000"}, format="json")
    assert response.status_code == 401
    assert authed.get(BASE).json()["enabled"] is False


@pytest.mark.django_db
def test_enrolling_when_already_on_is_409(authed):
    enable_mfa(authed.user)
    assert authed.post(f"{BASE}/enroll").status_code == 409


@pytest.mark.django_db
def test_management_endpoints_need_authentication():
    client = APIClient()
    assert client.get(BASE).status_code == 401
    for path in ("enroll", "confirm", "recovery-codes", "disable"):
        assert client.post(f"{BASE}/{path}", {}, format="json").status_code == 401, path


@pytest.mark.django_db
def test_recovery_codes_can_be_regenerated_with_a_current_code(authed):
    secret, old = enable_mfa(authed.user)
    response = authed.post(f"{BASE}/recovery-codes", {"code": now_code(secret)}, format="json")
    assert response.status_code == 200
    assert not set(response.json()["recovery_codes"]) & set(old)


@pytest.mark.django_db
def test_disable_needs_password_and_code(authed):
    secret, _ = enable_mfa(authed.user)
    wrong_pw = authed.post(
        f"{BASE}/disable", {"password": "nope-nope-nope", "code": now_code(secret)}, format="json"
    )
    assert wrong_pw.status_code == 401
    ok = authed.post(
        f"{BASE}/disable", {"password": DEFAULT_PASSWORD, "code": now_code(secret)}, format="json"
    )
    assert ok.status_code == 204
    assert authed.get(BASE).json()["enabled"] is False
    assert do_login(authed.user.email).status_code == 200


@pytest.mark.django_db
def test_one_owner_cannot_see_or_change_anothers_two_factor(client_a, client_b):
    enable_mfa(client_a.user)
    assert client_b.get(BASE).json()["enabled"] is False
    assert client_b.post(f"{BASE}/enroll").status_code == 200
    assert mfa.is_enabled(client_a.user)
    assert not mfa.is_enabled(client_b.user)


@pytest.mark.django_db
def test_no_response_or_audit_entry_leaks_the_secret_after_enrolment(authed):
    enrollment = authed.post(f"{BASE}/enroll").json()
    secret = base64.b32decode(enrollment["secret"] + "=" * (-len(enrollment["secret"]) % 8))
    authed.post(f"{BASE}/confirm", {"code": now_code(secret)}, format="json")
    assert "secret" not in authed.get(BASE).json()
    dump = " ".join(str(e.detail) for e in AuditEntry.objects.all())
    assert enrollment["secret"] not in dump
