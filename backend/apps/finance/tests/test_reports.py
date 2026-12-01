import json
import uuid
from datetime import UTC, date, datetime

import pytest

from apps.common.money import Money
from apps.finance.calculators.cashflow import AccountInfo, Policy, TxRecord
from apps.finance.reports import (
    MAX_LISTED_EXCLUSIONS,
    InvalidMonthError,
    build_monthly_report,
    month_bounds,
)

BANK, SAVINGS = uuid.UUID(int=1), uuid.UUID(int=3)
GROCERIES = uuid.UUID(int=101)
ACCOUNTS = {
    BANK: AccountInfo(BANK, "Bank", "KES"),
    SAVINGS: AccountInfo(SAVINGS, "Savings", "KES", include_in_spend=False),
}
NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
DEFAULT_POLICY = Policy()


def rec(kind, minor, *, n, account=BANK, category=None, currency="KES", verified=True, day=10):
    sign = 1 if kind in {"income", "refund", "transfer_in"} else -1
    return TxRecord(
        id=uuid.UUID(int=n),
        account_id=account,
        posted_on=date(2026, 10, day),
        amount=Money(sign * minor, currency),
        kind=kind,
        category_id=category,
        verified=verified,
    )


def report(records, policy=DEFAULT_POLICY, accounts=ACCOUNTS, as_of=None):
    return build_monthly_report(
        month="2026-10",
        records=records,
        accounts=accounts,
        policy=policy,
        currency="KES",
        category_names={GROCERIES: "Groceries"},
        data_as_of=as_of,
        generated_at=NOW,
    )


def codes(result):
    return {w["code"] for w in result["warnings"]}


@pytest.mark.parametrize(
    ("month", "expected"),
    [
        ("2026-10", (date(2026, 10, 1), date(2026, 10, 31))),
        ("2026-02", (date(2026, 2, 1), date(2026, 2, 28))),
        ("2028-02", (date(2028, 2, 1), date(2028, 2, 29))),
        ("2026-12", (date(2026, 12, 1), date(2026, 12, 31))),
    ],
)
def test_month_bounds(month, expected):
    assert month_bounds(month) == expected


@pytest.mark.parametrize(
    "bad",
    ["", "2026-13", "2026-00", "2026-1", "26-10", "1999-12", "2026-10-01", " 2026-10", "2026/10"],
)
def test_invalid_months_are_rejected(bad):
    with pytest.raises(InvalidMonthError):
        month_bounds(bad)


def test_report_states_everything_the_contract_requires():
    result = report([rec("income", 100_000, n=1), rec("expense", 25_000, n=2, category=GROCERIES)])
    for key in (
        "definition_version",
        "period",
        "currency",
        "accounts",
        "included_count",
        "excluded",
        "totals",
        "by_category",
        "definitions",
        "assumptions",
        "reconciliation",
        "warnings",
        "data_as_of",
        "generated_at",
    ):
        assert key in result, key
    assert result["period"] == {"start": "2026-10-01", "end": "2026-10-31"}
    assert result["totals"]["income"] == {"amount_minor": 100_000, "currency": "KES"}
    assert result["totals"]["expenses"] == {"amount_minor": 25_000, "currency": "KES"}
    assert result["totals"]["net"] == {"amount_minor": 75_000, "currency": "KES"}
    assert result["totals"]["savings_rate"] == "0.7500"
    assert result["by_category"][0]["category"] == "Groceries"
    assert result["reconciliation"] == {"status": "all_verified", "unverified_count": 0}
    json.dumps(result)  # must be JSON-serialisable as is


def test_no_data_is_reported_as_no_data_not_as_a_measured_zero():
    result = report([])
    assert "NO_TRANSACTIONS" in codes(result)
    assert result["totals"]["savings_rate"] is None
    assert result["included_count"] == 0
    assert result["data_as_of"] is None


def test_income_missing_suppresses_the_rate_with_a_warning():
    result = report([rec("expense", 100, n=1)])
    assert "NO_INCOME_RECORDED" in codes(result)
    assert result["totals"]["savings_rate"] is None


def test_unverified_records_change_the_reconciliation_status():
    result = report([rec("income", 100, n=1), rec("expense", 10, n=2, verified=False)])
    assert result["reconciliation"] == {"status": "contains_unverified", "unverified_count": 1}
    assert "UNVERIFIED_RECORDS" in codes(result)


def test_excluded_records_are_listed_with_reasons_and_capped():
    many = [rec("transfer_out", 5, n=1000 + i) for i in range(MAX_LISTED_EXCLUSIONS + 50)]
    result = report([rec("income", 100, n=1), *many])
    assert result["excluded"]["count"] == MAX_LISTED_EXCLUSIONS + 50
    assert result["excluded"]["by_reason"] == {
        "transfer_excluded_by_policy": MAX_LISTED_EXCLUSIONS + 50
    }
    assert len(result["excluded"]["records"]) == MAX_LISTED_EXCLUSIONS
    assert result["excluded"]["truncated"] is True


def test_assumptions_reflect_the_transfer_policy():
    default = " ".join(report([])["assumptions"])
    counted = " ".join(report([], Policy(treat_transfers_as_spend=True))["assumptions"])
    assert "excluded from income and expenses" in default
    assert "counted as spending and income" in counted


def test_other_currency_and_quiet_accounts_raise_warnings():
    accounts = {**ACCOUNTS, uuid.UUID(int=4): AccountInfo(uuid.UUID(int=4), "Old card", "KES")}
    result = report(
        [rec("income", 100, n=1), rec("expense", 5, n=2, currency="USD")], accounts=accounts
    )
    assert {"CURRENCY_EXCLUDED", "ACCOUNT_NO_ACTIVITY"} <= codes(result)
    quiet = next(w for w in result["warnings"] if w["code"] == "ACCOUNT_NO_ACTIVITY")
    assert "Old card" in quiet["message"]
    assert "Savings" not in quiet["message"]  # excluded from spend on purpose


def test_many_uncategorized_warning_threshold():
    mostly_categorized = [rec("expense", 90, n=1, category=GROCERIES), rec("expense", 10, n=2)]
    mostly_uncategorized = [rec("expense", 10, n=3, category=GROCERIES), rec("expense", 90, n=4)]
    assert "MANY_UNCATEGORIZED" not in codes(report(mostly_categorized))
    assert "MANY_UNCATEGORIZED" in codes(report(mostly_uncategorized))


def test_accounts_section_explains_exclusions():
    entry = next(a for a in report([])["accounts"] if a["name"] == "Savings")
    assert entry == {
        "id": str(SAVINGS),
        "name": "Savings",
        "currency": "KES",
        "included": False,
        "exclusion_reason": "account_excluded_from_spend",
    }


def test_data_freshness_is_reported_in_utc():
    result = report([rec("income", 1, n=1)], as_of=datetime(2026, 10, 19, 9, 30, tzinfo=UTC))
    assert result["data_as_of"] == "2026-10-19T09:30:00Z"
    assert result["generated_at"] == "2026-10-20T12:00:00Z"


def test_category_rows_are_sorted_largest_first_and_include_uncategorized():
    result = report([rec("expense", 50, n=1, category=GROCERIES), rec("expense", 80, n=2)])
    assert [row["category"] for row in result["by_category"]] == ["Uncategorized", "Groceries"]
