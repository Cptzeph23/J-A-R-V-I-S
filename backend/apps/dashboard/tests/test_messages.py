"""Messages card: SMS counts only (FR-DSH-004)."""

from __future__ import annotations

import pytest

from apps.accounts.models import User
from tests.auth_fixtures import AuthedClient

from .helpers import add_message, enable_collection, utc

pytestmark = pytest.mark.django_db
URL = "/api/v1/dashboard/messages"


def test_sent_and_received_equal_the_seeded_ground_truth(owner_a: User, client_a: AuthedClient):
    enable_collection(client_a.device)
    d = client_a.device
    for hour in (6, 7, 8):
        add_message(owner_a, d, "incoming", utc(2026, 10, 27, hour, 0))
    add_message(owner_a, d, "outgoing", utc(2026, 10, 27, 9, 0))
    add_message(owner_a, d, "outgoing", utc(2026, 10, 28, 9, 0))
    add_message(owner_a, d, "incoming", utc(2026, 10, 20, 9, 0))  # outside the range

    body = client_a.get(URL, {"range": "custom", "from": "2026-10-27", "to": "2026-10-28"}).json()

    assert (body["sent"], body["received"]) == (2, 3)
    assert body["by_day"] == [
        {"date": "2026-10-27", "sent": 1, "received": 3},
        {"date": "2026-10-28", "sent": 1, "received": 0},
    ]


def test_a_message_after_local_midnight_lands_on_the_next_local_day(
    owner_a: User, client_a: AuthedClient
):
    enable_collection(client_a.device)
    add_message(owner_a, client_a.device, "outgoing", utc(2026, 10, 27, 21, 5))  # 00:05 on 28th
    body = client_a.get(URL, {"range": "custom", "from": "2026-10-27", "to": "2026-10-28"}).json()
    assert [r["sent"] for r in body["by_day"]] == [0, 1]


def test_unavailable_without_collection(client_a: AuthedClient):
    body = client_a.get(URL).json()
    assert body["available"] is False
    assert body["reason"] == "collection_not_enabled"
    assert "sent" not in body


def test_message_card_never_exposes_content_or_counterparts(owner_a: User, client_a: AuthedClient):
    enable_collection(client_a.device)
    add_message(owner_a, client_a.device, "incoming", utc(2026, 10, 27, 9, 0))
    text = client_a.get(URL).content.decode()
    for forbidden in ("counterpart", "hash", "body", "length"):
        assert forbidden not in text
