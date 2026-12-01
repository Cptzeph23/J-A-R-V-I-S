import threading
from datetime import timedelta

import pytest
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.audit.models import AuditEntry
from apps.common.idempotency import HEADER, REPLAY_HEADER, purge_expired
from apps.common.models import IdempotencyKey
from apps.common.tests import idempotency_urls

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.urls("apps.common.tests.idempotency_urls"),
]

KEY = "key-0001-abcdef"


@pytest.fixture(autouse=True)
def _reset_calls():
    idempotency_urls.CALLS.clear()
    yield
    idempotency_urls.CALLS.clear()


def post(client, path="/create", key=KEY, body=None, **extra):
    headers = {f"HTTP_{HEADER.upper().replace('-', '_')}": key} if key is not None else {}
    return client.post(path, body if body is not None else {"a": 1}, **headers, **extra)


def created_audit_entries():
    return AuditEntry.objects.filter(action="test.created").count()


def test_first_request_runs_and_a_retry_replays_without_running_again(client_a):
    first = post(client_a)
    second = post(client_a)
    assert first.status_code == second.status_code == 201
    assert second.json() == first.json()
    assert second[REPLAY_HEADER] == "true"
    assert REPLAY_HEADER not in first
    assert len(idempotency_urls.CALLS) == 1
    assert created_audit_entries() == 1
    assert IdempotencyKey.objects.count() == 1


def test_replayed_body_is_json_safe_for_uuid_and_datetime(client_a):
    body = post(client_a).json()
    assert body["id"] == "00000000-0000-0000-0000-000000000007"
    assert body["when"].startswith("2026-10-01T12:00:00")


def test_missing_header_is_a_validation_error_and_nothing_runs(client_a):
    response = post(client_a, key=None)
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert HEADER in error["details"]
    assert idempotency_urls.CALLS == []


@pytest.mark.parametrize("bad", ["short", "has space in it!", "x" * 129, "unicode-é-key-1234"])
def test_malformed_keys_are_rejected(client_a, bad):
    try:
        response = post(client_a, key=bad)
    except UnicodeEncodeError:  # some clients cannot even send it; that is also a rejection
        return
    assert response.status_code == 400
    assert idempotency_urls.CALLS == []


def test_same_key_with_a_different_body_is_a_conflict(client_a):
    post(client_a, body={"a": 1})
    response = post(client_a, body={"a": 2})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "idempotency_conflict"
    assert len(idempotency_urls.CALLS) == 1


def test_same_key_with_a_different_query_is_a_conflict(client_a):
    post(client_a, path="/create?x=1")
    assert post(client_a, path="/create?x=2").status_code == 409


def test_query_parameter_order_does_not_matter(client_a):
    post(client_a, path="/create?a=1&b=2")
    assert post(client_a, path="/create?b=2&a=1").status_code == 201
    assert len(idempotency_urls.CALLS) == 1


def test_keys_are_scoped_per_owner(client_a, client_b):
    assert post(client_a).status_code == 201
    assert post(client_b).status_code == 201
    assert len(idempotency_urls.CALLS) == 2
    assert IdempotencyKey.objects.count() == 2


def test_keys_are_scoped_per_endpoint_scope(client_a):
    assert post(client_a, "/create").status_code == 201
    assert post(client_a, "/other").status_code == 201
    assert len(idempotency_urls.CALLS) == 2


def test_failed_request_stores_nothing_and_rolls_back_effects(client_a):
    failed = post(client_a, "/failing", body={"fail": True})
    assert failed.status_code == 400
    assert IdempotencyKey.objects.count() == 0
    assert created_audit_entries() == 0  # the handler's own write was rolled back too


def test_a_failed_key_can_be_retried_with_a_corrected_request(client_a):
    post(client_a, "/failing", body={"fail": True})
    # Same key, corrected body: the failed attempt left no record, so no conflict.
    retried = post(client_a, "/failing", body={"fail": False})
    assert retried.status_code == 201
    assert created_audit_entries() == 1


def test_a_returned_non_success_response_is_not_stored(client_a):
    response = post(client_a, "/nonsuccess")
    assert response.status_code == 400
    assert IdempotencyKey.objects.count() == 0
    assert created_audit_entries() == 0


def test_expired_keys_are_ignored_and_replaced(client_a):
    post(client_a)
    IdempotencyKey.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    again = post(client_a, body={"different": True})  # would conflict if the key were live
    assert again.status_code == 201
    assert len(idempotency_urls.CALLS) == 2
    assert IdempotencyKey.objects.count() == 1


def test_purge_removes_only_expired_keys(client_a):
    post(client_a, key="key-expired-0001")
    post(client_a, key="key-live-000001")
    IdempotencyKey.objects.filter(key="key-expired-0001").update(
        expires_at=timezone.now() - timedelta(hours=1)
    )
    assert purge_expired() == 1
    assert list(IdempotencyKey.objects.values_list("key", flat=True)) == ["key-live-000001"]


def test_anonymous_callers_are_rejected_before_anything_runs():
    response = post(APIClient())
    assert response.status_code == 401
    assert idempotency_urls.CALLS == []


@pytest.mark.django_db(transaction=True)
def test_two_simultaneous_requests_with_one_key_run_the_handler_once(client_a):
    token = client_a.pair.access_token
    results: list[tuple[int, str | None]] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def worker() -> None:
        try:
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
            barrier.wait(timeout=10)
            response = post(client)
            results.append((response.status_code, response.get(REPLAY_HEADER)))
        except BaseException as exc:
            errors.append(exc)
        finally:
            connection.close()

    with override_settings(ROOT_URLCONF="apps.common.tests.idempotency_urls"):
        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

    assert not errors, errors
    assert sorted(status for status, _ in results) == [201, 201]
    assert len(idempotency_urls.CALLS) == 1
    assert sorted(replay or "" for _, replay in results) == ["", "true"]
    assert IdempotencyKey.objects.count() == 1
