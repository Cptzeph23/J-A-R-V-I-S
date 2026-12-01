from __future__ import annotations

from datetime import date

import pytest

from apps.advisor.models import Recommendation
from tests.advisor_db import category, pinned_now, spend, subscription  # noqa: F401

BASE = "/api/v1/advisor"
pytestmark = pytest.mark.django_db


@pytest.fixture
def netflix(owner_a, pinned_now):  # noqa: F811
    subscription(owner_a, "Netflix", 120_000)
    return owner_a


def test_recurring_endpoint_lists_the_charge_with_evidence(client_a, netflix):
    body = client_a.get(f"{BASE}/recurring").json()
    assert [c["merchant"] for c in body["charges"]] == ["Netflix"]
    charge = body["charges"][0]
    assert charge["cadence"] == "monthly"
    assert charge["monthly_equivalent"]["amount_minor"] == 120_000
    assert len(charge["evidence"]) == 6
    assert body["active_monthly_total"]["amount_minor"] == 120_000
    assert body["assumptions"]


def test_recurring_never_includes_another_owners_charges(client_a, client_b, netflix):
    assert client_b.get(f"{BASE}/recurring").json()["charges"] == []


def test_anomalies_endpoint_flags_a_spike_and_reports_short_history(client_a, owner_a, pinned_now):  # noqa: F811
    food, new = category(owner_a, "Food"), category(owner_a, "New")
    for m in (10, 9, 8, 7, 6, 5):
        spend(owner_a, date(2026, m, 10), 300_000, category=food)
    spend(owner_a, date(2026, 11, 8), 900_000, category=food)
    spend(owner_a, date(2026, 11, 9), 900_000, category=new)
    body = client_a.get(f"{BASE}/anomalies?month=2026-11").json()
    assert [a["category"] for a in body["categories"]] == ["Food"]
    assert body["categories"][0]["ratio"] == "3.00"
    assert [c["category"] for c in body["insufficient_history"]] == ["New"]
    assert client_a.get(f"{BASE}/anomalies?month=nope").status_code == 400


def test_refresh_list_accept_reject_flow(client_a, netflix):
    refreshed = client_a.post(f"{BASE}/recommendations/refresh")
    assert refreshed.status_code == 200
    assert refreshed.json()["created"] == 1
    assert client_a.post(f"{BASE}/recommendations/refresh").json()["created"] == 0

    items = client_a.get(f"{BASE}/recommendations").json()["results"]
    assert len(items) == 1
    item = items[0]
    assert item["state"] == "new"
    assert item["estimated_monthly"] == {"amount_minor": 120_000, "currency": "KES"}
    for key in ("data", "assumptions", "impact", "tradeoffs", "uncertainty", "tracking"):
        assert item["payload"][key]

    accepted = client_a.post(f"{BASE}/recommendations/{item['id']}/accept")
    assert accepted.status_code == 200
    assert accepted.json()["state"] == "accepted"
    assert accepted.json()["review_on"] == "2026-12-20"
    assert client_a.post(f"{BASE}/recommendations/{item['id']}/accept").status_code == 200

    rejected = client_a.post(f"{BASE}/recommendations/{item['id']}/reject", {"reason": "disagree"})
    assert rejected.json()["state"] == "rejected"
    again = client_a.post(f"{BASE}/recommendations/{item['id']}/accept")
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "conflict"
    assert (
        client_a.get(f"{BASE}/recommendations?state=rejected").json()["results"][0]["id"]
        == item["id"]
    )
    assert client_a.get(f"{BASE}/recommendations?state=new").json()["results"] == []


def test_reject_validates_the_reason(client_a, netflix):
    client_a.post(f"{BASE}/recommendations/refresh")
    rec = Recommendation.objects.get()
    response = client_a.post(f"{BASE}/recommendations/{rec.pk}/reject", {"reason": "because"})
    assert response.status_code == 400


def test_another_owner_cannot_see_or_decide_my_recommendation(client_a, client_b, netflix):
    client_a.post(f"{BASE}/recommendations/refresh")
    rec = Recommendation.objects.get()
    assert client_b.get(f"{BASE}/recommendations").json()["results"] == []
    for action in ("accept", "reject"):
        assert client_b.post(f"{BASE}/recommendations/{rec.pk}/{action}").status_code == 404
    rec.refresh_from_db()
    assert rec.state == "new"


def test_scenario_endpoint_computes_and_stores_nothing(client_a, owner_a, pinned_now):  # noqa: F811
    food = category(owner_a, "Food")
    for m in (8, 9, 10):
        spend(owner_a, date(2026, m, 1), 1_000_000, kind="income")
        spend(owner_a, date(2026, m, 10), 400_000, category=food)
    body = client_a.post(
        f"{BASE}/scenarios",
        {
            "horizon_months": 6,
            "adjustments": [
                {"kind": "reduce_category", "category_id": str(food.pk), "percent": "25"}
            ],
        },
        format="json",
    ).json()
    assert body["baseline_months"] == 3
    assert body["monthly_change"]["amount_minor"] == 100_000
    assert body["cumulative_change"]["amount_minor"] == 600_000
    assert body["after"]["net"]["amount_minor"] == 700_000
    assert body["assumptions"]
    assert Recommendation.objects.count() == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"adjustments": []},
        {"adjustments": [{"kind": "reduce_category"}]},
        {"adjustments": [{"kind": "wat", "amount_minor": 5}]},
        {"horizon_months": 0, "adjustments": [{"kind": "add_expense", "amount_minor": 5}]},
        {
            "adjustments": [
                {
                    "kind": "add_expense",
                    "amount_minor": 5,
                    "category_id": "00000000-0000-0000-0000-000000000000",
                }
            ]
        },
    ],
)
def test_scenario_validation_errors(client_a, owner_a, pinned_now, payload):  # noqa: F811
    response = client_a.post(f"{BASE}/scenarios", payload, format="json")
    assert response.status_code == 400
    assert response.json()["error"]["code"]


def test_scenario_cannot_reference_another_owners_category(client_a, owner_b, pinned_now):  # noqa: F811
    theirs = category(owner_b, "Theirs")
    response = client_a.post(
        f"{BASE}/scenarios",
        {
            "adjustments": [
                {"kind": "reduce_category", "category_id": str(theirs.pk), "percent": "10"}
            ]
        },
        format="json",
    )
    assert response.status_code == 400


def test_advisor_requires_authentication(db):
    from rest_framework.test import APIClient

    anon = APIClient()
    for path in ("recurring", "anomalies", "recommendations"):
        assert anon.get(f"{BASE}/{path}").status_code in (401, 403)
    assert anon.post(f"{BASE}/scenarios", {}, format="json").status_code in (401, 403)
