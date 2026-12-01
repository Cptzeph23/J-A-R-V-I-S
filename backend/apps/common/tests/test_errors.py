import json

import pytest
import structlog
from django.test import RequestFactory
from rest_framework.test import APIClient

from apps.common import errors

ENVELOPE_KEYS = {"code", "message", "details", "request_id"}


@pytest.fixture(autouse=True)
def error_urls(settings):
    settings.ROOT_URLCONF = "apps.common.tests.error_urls"


def assert_envelope(response, status, code):
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == ENVELOPE_KEYS
    assert body["error"]["code"] == code
    assert body["error"]["request_id"] == response["X-Request-ID"]
    return body["error"]


def test_validation_error_lists_fields(api_client):
    response = api_client.post("/validation", {"amount": "abc"})
    error = assert_envelope(response, 400, "validation_error")
    assert "amount" in error["details"]
    assert "name" in error["details"]
    assert isinstance(error["details"]["name"][0], str)


def test_default_permission_denies_everything_not_opened(api_client):
    response = api_client.get("/default-denied")
    assert_envelope(response, 401, "unauthenticated")
    assert response["WWW-Authenticate"].startswith("Bearer")


def test_forbidden(api_client):
    assert_envelope(api_client.get("/forbidden"), 403, "forbidden")


def test_unauthenticated(api_client):
    assert_envelope(api_client.get("/unauthenticated"), 401, "unauthenticated")


def test_http404_maps_to_not_found(api_client):
    assert_envelope(api_client.get("/not-found"), 404, "not_found")


def test_django_permission_denied_maps_to_forbidden(api_client):
    assert_envelope(api_client.get("/django-forbidden"), 403, "forbidden")


def test_unknown_url_returns_envelope(api_client):
    assert_envelope(api_client.get("/no-such-route"), 404, "not_found")


def test_conflict_carries_details(api_client):
    error = assert_envelope(api_client.get("/conflict"), 409, "conflict")
    assert error["message"] == "Duplicate key."
    assert error["details"] == {"field": "key"}


def test_approval_required_includes_approval_id(api_client):
    error = assert_envelope(api_client.get("/approval"), 422, "approval_required")
    assert error["details"] == {"approval_id": "11111111-1111-1111-1111-111111111111"}


def test_provider_error(api_client):
    assert_envelope(api_client.get("/provider"), 502, "provider_error")


def test_degraded(api_client):
    assert_envelope(api_client.get("/degraded"), 503, "degraded")


def test_throttled_sets_retry_after(api_client):
    response = api_client.get("/throttled")
    error = assert_envelope(response, 429, "rate_limited")
    assert response["Retry-After"] == "7"
    assert error["details"] == {"retry_after_seconds": 7}


def test_method_not_allowed(api_client):
    assert_envelope(api_client.post("/get-only", {}), 405, "method_not_allowed")


@pytest.mark.parametrize(
    ("view_name", "status", "code"),
    [
        ("bad_request_view", 400, "bad_request"),
        ("permission_denied_view", 403, "forbidden"),
        ("not_found_view", 404, "not_found"),
    ],
)
def test_django_level_handlers_return_envelope(view_name, status, code):
    request = RequestFactory().get("/x")
    response = getattr(errors, view_name)(request, Exception("hidden"))
    body = json.loads(response.content)
    assert response.status_code == status
    assert body["error"]["code"] == code
    assert "hidden" not in response.content.decode()


def test_server_error_view_returns_envelope():
    response = errors.server_error_view(RequestFactory().get("/x"))
    assert response.status_code == 500
    assert json.loads(response.content)["error"]["code"] == "internal_error"


def test_unhandled_exception_is_generic_and_logged():
    # The handler signals got_request_exception (for error tracking), which makes the
    # Django test client re-raise by default; production does not, so disable it here.
    client = APIClient(raise_request_exception=False)
    with structlog.testing.capture_logs() as logs:
        response = client.get("/boom")
    error = assert_envelope(response, 500, "internal_error")
    assert "secret-internal-detail" not in response.content.decode()
    assert error["message"] == "An unexpected error occurred."
    assert any(entry["event"] == "unhandled_exception" for entry in logs)
