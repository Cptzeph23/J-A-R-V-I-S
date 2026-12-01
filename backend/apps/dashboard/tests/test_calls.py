"""Calls card: counts equal hand-written ground truth, in the owner's timezone (FR-DSH-003)."""

from __future__ import annotations

import pytest

from apps.accounts.models import User
from tests.auth_fixtures import AuthedClient, authenticate

from .helpers import add_call, enable_collection, utc

pytestmark = pytest.mark.django_db
URL = "/api/v1/dashboard/calls"


def _get(client: AuthedClient, **params: str):
    return client.get(URL, {"range": "custom", "from": "2026-10-26", "to": "2026-10-28", **params})


def test_counts_and_talk_time_equal_the_seeded_ground_truth(owner_a: User, client_a: AuthedClient):
    enable_collection(client_a.device)
    d = client_a.device
    # 26 Oct (Nairobi): 2 incoming (60s + 120s), 1 missed
    add_call(owner_a, d, "incoming", utc(2026, 10, 26, 6, 0), 60)
    add_call(owner_a, d, "incoming", utc(2026, 10, 26, 7, 0), 120)
    add_call(owner_a, d, "missed", utc(2026, 10, 26, 8, 0))
    # 27 Oct: 1 outgoing 300s, 1 rejected
    add_call(owner_a, d, "outgoing", utc(2026, 10, 27, 9, 0), 300)
    add_call(owner_a, d, "rejected", utc(2026, 10, 27, 10, 0))
    # 28 Oct: nothing

    body = _get(client_a).json()

    assert body["available"] is True
    assert (body["received"], body["missed"], body["outgoing"], body["rejected"]) == (2, 1, 1, 1)
    assert body["total_duration_seconds"] == 480
    assert [row["date"] for row in body["by_day"]] == ["2026-10-26", "2026-10-27", "2026-10-28"]
    first, second, third = body["by_day"]
    assert (first["received"], first["missed"], first["duration_seconds"]) == (2, 1, 180)
    assert (second["outgoing"], second["rejected"], second["duration_seconds"]) == (1, 1, 300)
    assert (third["received"], third["missed"], third["outgoing"]) == (0, 0, 0)
    # The per-day rows add up to the headline totals.
    assert sum(r["received"] for r in body["by_day"]) == body["received"]
    assert sum(r["duration_seconds"] for r in body["by_day"]) == body["total_duration_seconds"]


def test_a_call_after_local_midnight_belongs_to_the_next_local_day(
    owner_a: User, client_a: AuthedClient
):
    """21:30Z on the 26th is 00:30 on the 27th in Nairobi (SRS-DSH-01)."""
    enable_collection(client_a.device)
    add_call(owner_a, client_a.device, "missed", utc(2026, 10, 26, 21, 30))

    nairobi = _get(client_a).json()["by_day"]
    assert [r["missed"] for r in nairobi] == [0, 1, 0]

    utc_view = _get(client_a, tz="UTC").json()["by_day"]
    assert [r["missed"] for r in utc_view] == [1, 0, 0]


def test_range_edges_are_inclusive_of_the_first_and_last_local_day(
    owner_a: User, client_a: AuthedClient
):
    enable_collection(client_a.device)
    d = client_a.device
    add_call(owner_a, d, "incoming", utc(2026, 10, 25, 20, 59, 59))  # 23:59:59 on the 25th
    add_call(owner_a, d, "incoming", utc(2026, 10, 25, 21, 0, 0))  # 00:00:00 on the 26th
    add_call(owner_a, d, "incoming", utc(2026, 10, 28, 20, 59, 59))  # 23:59:59 on the 28th
    add_call(owner_a, d, "incoming", utc(2026, 10, 28, 21, 0, 0))  # 00:00:00 on the 29th
    assert _get(client_a).json()["received"] == 2


def test_other_owners_calls_are_never_counted(owner_a: User, owner_b: User, client_a: AuthedClient):
    enable_collection(client_a.device)
    client_b = authenticate(owner_b, name="B phone")
    enable_collection(client_b.device)
    add_call(owner_b, client_b.device, "incoming", utc(2026, 10, 27, 9, 0), 999)
    body = _get(client_a).json()
    assert body["received"] == 0
    assert body["total_duration_seconds"] == 0


def test_unavailable_until_collection_is_enabled_and_has_uploaded(
    owner_a: User, client_a: AuthedClient
):
    """No data is reported as 'not available', never as zero calls."""
    body = _get(client_a).json()
    assert body["available"] is False
    assert body["reason"] == "collection_not_enabled"
    assert "received" not in body

    from apps.phonelog.models import CollectionSettings

    CollectionSettings.objects.create(owner=owner_a, device=client_a.device, enabled=True)
    body = _get(client_a).json()
    assert body["available"] is False
    assert body["reason"] == "no_data_received_yet"


def test_pausing_keeps_existing_data_visible_but_flags_collection_off(
    owner_a: User, client_a: AuthedClient
):
    enable_collection(client_a.device, paused=True)
    add_call(owner_a, client_a.device, "incoming", utc(2026, 10, 27, 9, 0), 10)
    body = _get(client_a).json()
    assert body["available"] is True
    assert body["collecting"] is False
    assert body["received"] == 1


def test_data_as_of_is_the_last_upload_time(owner_a: User, client_a: AuthedClient):
    enable_collection(client_a.device, uploaded_at=utc(2026, 10, 27, 7, 15))
    body = _get(client_a).json()
    assert body["data_as_of"] == "2026-10-27T07:15:00Z"
    assert body["source"] == "phone_collector"
