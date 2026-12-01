"""Spending card against hand-computed ground truth (SRS-DSH-02, FR-DSH-001/002)."""

from __future__ import annotations

from datetime import date

import pytest

from apps.accounts.models import User
from apps.finance.models import AccountingPolicy
from tests.factories import (
    CategoryFactory,
    FinancialAccountFactory,
    MerchantFactory,
    TransactionFactory,
)

from .helpers import utc

pytestmark = pytest.mark.django_db
URL = "/api/v1/dashboard/spending"
RANGE = {"range": "custom", "from": "2026-10-12", "to": "2026-10-13"}


@pytest.fixture
def world(owner_a: User):
    """Every row below is chosen so the expected numbers can be checked by hand."""
    main = FinancialAccountFactory(owner=owner_a, name="Main")
    savings = FinancialAccountFactory(owner=owner_a, name="Savings", include_in_spend=False)
    usd = FinancialAccountFactory(owner=owner_a, name="Dollar", currency="USD")
    food = CategoryFactory(owner=owner_a, name="Food")
    fuel = CategoryFactory(owner=owner_a, name="Fuel")
    naivas = MerchantFactory(owner=owner_a, name="Naivas", normalized_name="naivas")
    shell = MerchantFactory(owner=owner_a, name="Shell", normalized_name="shell")
    mpesa = MerchantFactory(owner=owner_a, name="M-PESA", normalized_name="m-pesa")

    def tx(**kw):
        defaults = {
            "owner": owner_a,
            "account": main,
            "posted_on": date(2026, 10, 12),
            "has_time": True,
            "currency": "KES",
        }
        return TransactionFactory(**{**defaults, **kw})

    rows = {
        # 12 Oct, 09:30 Nairobi
        "naivas": tx(
            amount_minor=-250000, merchant=naivas, category=food, posted_at=utc(2026, 10, 12, 6, 30)
        ),
        # 12 Oct, 18:05 Nairobi
        "shell": tx(
            amount_minor=-120000, merchant=shell, category=fuel, posted_at=utc(2026, 10, 12, 15, 5)
        ),
        # untimed statement row, no merchant, no category
        "untimed": tx(
            amount_minor=-30000, has_time=False, posted_at=utc(2026, 10, 11, 21, 0), kind="expense"
        ),
        # refund of 500 at Naivas, 10:00 Nairobi
        "refund": tx(
            amount_minor=50000,
            kind="refund",
            merchant=naivas,
            category=food,
            posted_at=utc(2026, 10, 12, 7, 0),
        ),
        # unverified M-Pesa fee of 50
        "fee": tx(
            amount_minor=-5000,
            kind="fee",
            merchant=mpesa,
            verification="unverified",
            posted_at=utc(2026, 10, 12, 7, 30),
        ),
        # 00:30 on the 13th in Nairobi (21:30Z on the 12th)
        "late": tx(
            amount_minor=-10000,
            merchant=naivas,
            category=food,
            posted_on=date(2026, 10, 13),
            posted_at=utc(2026, 10, 12, 21, 30),
        ),
        # not spending, or excluded:
        "income": tx(amount_minor=5000000, kind="income", posted_at=utc(2026, 10, 12, 5, 0)),
        "transfer": tx(
            amount_minor=-100000, kind="transfer_out", posted_at=utc(2026, 10, 12, 8, 0)
        ),
        "savings": tx(account=savings, amount_minor=-99900, posted_at=utc(2026, 10, 12, 8, 0)),
        "dollars": tx(
            account=usd, amount_minor=-1000, currency="USD", posted_at=utc(2026, 10, 12, 8, 0)
        ),
        "other_day": tx(
            amount_minor=-77700, posted_on=date(2026, 10, 14), posted_at=utc(2026, 10, 14, 8, 0)
        ),
    }
    return rows


def test_total_and_every_breakdown_equal_the_hand_computed_figures(client_a, world):
    body = client_a.get(URL, RANGE).json()

    # 2500 + 1200 + 300 - 500 + 50 + 100 = 3650.00 KES
    assert body["available"] is True
    assert body["total"] == {"amount_minor": 365000, "currency": "KES"}
    assert body["included_count"] == 6

    by_merchant = {m["merchant"]: m for m in body["by_merchant"]}
    assert by_merchant["Naivas"]["total"]["amount_minor"] == 210000  # 2500 - 500 + 100
    assert by_merchant["Naivas"]["count"] == 2  # the refund is not a purchase
    assert by_merchant["Shell"]["total"]["amount_minor"] == 120000
    assert by_merchant["M-PESA"]["total"]["amount_minor"] == 5000
    assert by_merchant[None]["total"]["amount_minor"] == 30000

    by_category = {c["category"]: c["total"]["amount_minor"] for c in body["by_category"]}
    assert by_category == {"Food": 210000, "Fuel": 120000, "uncategorized": 35000}

    # SRS-DSH-02: each dimension partitions the same total.
    for key in ("by_merchant", "by_category", "by_account", "by_day"):
        assert sum(row["total"]["amount_minor"] for row in body[key]) == 365000, key
    assert body["by_account"][0]["account"] == "Main"


def test_by_day_uses_local_days_and_covers_every_day_of_the_range(client_a, world):
    body = client_a.get(URL, {**RANGE, "to": "2026-10-14"}).json()
    days = {d["date"]: d for d in body["by_day"]}
    assert list(days) == ["2026-10-12", "2026-10-13", "2026-10-14"]
    assert days["2026-10-12"]["total"]["amount_minor"] == 355000
    # The 00:30 purchase belongs to the 13th, even though its UTC date is the 12th.
    assert days["2026-10-13"]["total"]["amount_minor"] == 10000
    assert days["2026-10-14"]["total"]["amount_minor"] == 77700


def test_by_hour_is_in_the_owners_zone_and_untimed_rows_are_kept_apart(client_a, world):
    body = client_a.get(URL, RANGE).json()
    hours = {h["hour"]: h["total"]["amount_minor"] for h in body["by_hour"]}
    # 00:30 purchase 100; 09:30 purchase 2500; 10:00 refund -500 plus 10:30 fee 50; 18:05 fuel 1200.
    assert hours == {0: 10000, 9: 250000, 10: -45000, 18: 120000}
    assert [h["hour"] for h in body["by_hour"]] == [0, 9, 10, 18]
    assert body["untimed"]["amount_minor"] == 30000
    timed = sum(h["total"]["amount_minor"] for h in body["by_hour"])
    assert timed + body["untimed"]["amount_minor"] == body["total"]["amount_minor"]


def test_exclusions_are_reported_with_reasons_not_silently_dropped(client_a, world):
    body = client_a.get(URL, RANGE).json()
    assert body["excluded"]["by_reason"] == {
        "account_excluded_from_spend": 1,
        "currency_mismatch": 1,
        "transfer_excluded_by_policy": 1,
    }
    assert body["excluded"]["count"] == 3
    assert body["unverified_included"] == 1


def test_transfer_policy_changes_the_total(owner_a: User, client_a, world):
    AccountingPolicy.objects.create(owner=owner_a, treat_transfers_as_spend=True)
    body = client_a.get(URL, RANGE).json()
    assert body["total"]["amount_minor"] == 365000 + 100000
    assert "transfer_excluded_by_policy" not in body["excluded"]["by_reason"]


def test_top_transactions_are_the_largest_purchases_and_never_refunds(client_a, world):
    top = client_a.get(URL, RANGE).json()["top_transactions"]
    assert [t["amount"]["amount_minor"] for t in top] == [250000, 120000, 30000, 10000, 5000]
    assert str(world["refund"].pk) not in {t["id"] for t in top}


def test_other_currency_is_reported_in_its_own_right_when_requested(client_a, world):
    body = client_a.get(URL, {**RANGE, "currency": "usd"}).json()
    assert body["currency"] == "USD"
    assert body["total"] == {"amount_minor": 1000, "currency": "USD"}


def test_dashboard_total_equals_the_monthly_report_for_the_same_period(client_a, world):
    """One definition of spending: the card and the report cannot disagree."""
    card = client_a.get(URL, {"range": "custom", "from": "2026-10-01", "to": "2026-10-31"}).json()
    report = client_a.get("/api/v1/finance/reports/monthly", {"month": "2026-10"}).json()
    assert card["total"]["amount_minor"] == report["totals"]["expenses"]["amount_minor"]


def test_no_transactions_is_unavailable_not_a_measured_zero(client_a):
    body = client_a.get(URL, RANGE).json()
    assert body["available"] is False
    assert body["reason"] == "no_transactions_recorded"
    assert "total" not in body


def test_a_quiet_range_with_data_elsewhere_is_a_true_zero(client_a, world):
    body = client_a.get(URL, {"range": "custom", "from": "2026-01-01", "to": "2026-01-02"}).json()
    assert body["available"] is True
    assert body["total"]["amount_minor"] == 0
    assert body["by_merchant"] == []


def test_data_as_of_and_source_are_present(client_a, world):
    body = client_a.get(URL, RANGE).json()
    assert body["source"] == "transactions"
    assert body["data_as_of"].endswith("Z")
    assert body["definition_version"] == "cashflow-v1"


def test_deleted_transactions_are_not_counted(client_a, world):
    world["naivas"].soft_delete()
    body = client_a.get(URL, RANGE).json()
    assert body["total"]["amount_minor"] == 365000 - 250000


def test_get_never_writes(client_a, world):
    assert not AccountingPolicy.objects.exists()
    client_a.get(URL, RANGE)
    assert not AccountingPolicy.objects.exists()
