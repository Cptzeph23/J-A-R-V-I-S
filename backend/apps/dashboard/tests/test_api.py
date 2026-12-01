"""HTTP contract for /api/v1/dashboard/ (SRS-DSH-03, FR-PHN-004)."""

from __future__ import annotations

from datetime import date

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from tests.auth_fixtures import AuthedClient, authenticate
from tests.factories import FinancialAccountFactory, TransactionFactory

from .helpers import add_call, enable_collection, utc

pytestmark = pytest.mark.django_db
BASE = "/api/v1/dashboard"
CARDS = ("summary", "spending", "calls", "messages", "email", "activity")


@pytest.mark.parametrize("card", CARDS)
def test_every_endpoint_requires_authentication(card: str):
    response = APIClient().get(f"{BASE}/{card}")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


@pytest.mark.parametrize("card", CARDS)
def test_endpoints_are_read_only(client_a: AuthedClient, card: str):
    assert client_a.post(f"{BASE}/{card}", {}, format="json").status_code == 405
    assert client_a.delete(f"{BASE}/{card}").status_code == 405


def test_every_card_states_availability_source_and_freshness(owner_a: User, client_a: AuthedClient):
    """SRS-DSH-03, in both the populated and the empty state."""

    def check(body: dict) -> None:
        for name in ("spending", "calls", "messages", "email", "activity"):
            card = body[name]
            assert {"available", "reason", "source", "data_as_of"} <= set(card), name
            assert isinstance(card["available"], bool)
            if not card["available"]:
                assert card["reason"]
                assert card["data_as_of"] is None or card["data_as_of"].endswith("Z")

    empty = client_a.get(f"{BASE}/summary").json()
    check(empty)
    assert not any(empty[n]["available"] for n in ("spending", "calls", "messages"))

    enable_collection(client_a.device)
    add_call(owner_a, client_a.device, "incoming", utc(2026, 10, 27, 9, 0), 30)
    TransactionFactory(owner=owner_a, posted_on=date(2026, 10, 27))
    full = client_a.get(
        f"{BASE}/summary", {"range": "custom", "from": "2026-10-27", "to": "2026-10-27"}
    ).json()
    check(full)
    assert full["spending"]["available"]
    assert full["calls"]["available"]
    assert full["range"]["timezone"] == "Africa/Nairobi"
    assert full["email"]["available"] is False


def test_default_range_is_today_in_the_profile_timezone(client_a: AuthedClient):
    body = client_a.get(f"{BASE}/calls").json()
    assert body["range"]["preset"] == "today"
    assert body["range"]["timezone"] == "Africa/Nairobi"
    assert body["range"]["from_date"] == body["range"]["to_date"]


def test_tz_parameter_overrides_the_profile_timezone(client_a: AuthedClient):
    body = client_a.get(f"{BASE}/spending", {"tz": "America/New_York"}).json()
    assert body["range"]["timezone"] == "America/New_York"


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"range": "decade"}, "range"),
        ({"range": "custom"}, "from"),
        ({"range": "custom", "from": "2026-10-02", "to": "2026-10-01"}, "from"),
        ({"range": "custom", "from": "nope", "to": "2026-10-01"}, "from"),
        ({"tz": "Mars/Olympus"}, "tz"),
        ({"currency": "ZZZ"}, "currency"),
    ],
)
def test_bad_parameters_are_a_400_naming_the_field(client_a: AuthedClient, params, field):
    for card in ("summary", "spending", "calls", "messages"):
        response = client_a.get(f"{BASE}/{card}", params)
        assert response.status_code == 400, (card, response.json())
        assert response.json()["error"]["code"] == "validation_error"
        assert field in response.json()["error"]["details"]


def test_unused_parameters_do_not_break_email_and_activity(client_a: AuthedClient):
    assert client_a.get(f"{BASE}/email", {"range": "nonsense"}).status_code == 200
    assert client_a.get(f"{BASE}/activity", {"tz": "nonsense"}).status_code == 200


def test_one_owner_never_sees_another_owners_numbers(
    owner_a: User, owner_b: User, client_a: AuthedClient
):
    client_b = authenticate(owner_b, name="B phone")
    enable_collection(client_b.device)
    add_call(owner_b, client_b.device, "incoming", utc(2026, 10, 27, 9, 0), 500)
    TransactionFactory(
        owner=owner_b,
        account=FinancialAccountFactory(owner=owner_b),
        posted_on=date(2026, 10, 27),
        amount_minor=-123456,
    )
    params = {"range": "custom", "from": "2026-10-27", "to": "2026-10-27"}
    summary = client_a.get(f"{BASE}/summary", params).json()
    assert summary["spending"]["available"] is False
    assert summary["calls"]["available"] is False
    assert "123456" not in client_a.get(f"{BASE}/summary", params).content.decode()
    # ...while the owner of that data does see it.
    assert client_b.get(f"{BASE}/calls", params).json()["received"] == 1


def test_any_device_platform_can_read_the_dashboard(owner_a: User):
    """FR-PHN-004: iOS, web and desktop display phone stats even though they do not collect."""
    for platform in ("ios", "web", "desktop"):
        client = authenticate(owner_a, name=f"{platform} client", platform=platform)
        assert client.get(f"{BASE}/summary").status_code == 200
