"""Monthly financial report (SRS-FIN-05, docs/04-SRS.md and master prompt section 9).

Every report states its period, currency, included accounts, what was excluded and why,
the definitions and assumptions used, reconciliation status and data freshness, and it
raises explicit warnings when data is missing. A report built from no data says so; it
never presents "zero" as if it were a measured result.
"""

from __future__ import annotations

import re
import uuid
from calendar import monthrange
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from apps.common.money import Money
from apps.common.timezones import iso_utc

from .calculators.cashflow import (
    DEFINITION_VERSION,
    EXCL_ACCOUNT,
    AccountInfo,
    CashFlow,
    Policy,
    TxRecord,
    compute_cashflow,
)

MAX_LISTED_EXCLUSIONS = 200
MANY_UNCATEGORIZED_SHARE = Decimal("0.25")
_MONTH = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")

DEFINITIONS = {
    "income": "Sum of income transactions (plus transfers in only if the transfer policy says so).",
    "expenses": (
        "Sum of expense and fee transactions (plus transfers out only if the transfer policy "
        "says so), minus refunds. Can be negative if refunds exceed spending."
    ),
    "net": "income minus expenses.",
    "savings_rate": "net divided by income, 4 decimal places; null when income is zero.",
}


class InvalidMonthError(ValueError):
    pass


def month_bounds(month: str) -> tuple[date, date]:
    """'2026-10' -> (2026-10-01, 2026-10-31). Strict YYYY-MM, year 2000 or later."""
    match = _MONTH.fullmatch(month)
    if match is None:
        raise InvalidMonthError("month must look like YYYY-MM.")
    year, mon = int(match.group(1)), int(match.group(2))
    if year < 2000:
        raise InvalidMonthError("month must be in 2000 or later.")
    return date(year, mon, 1), date(year, mon, monthrange(year, mon)[1])


def _assumptions(policy: Policy, currency: str) -> list[str]:
    transfers = (
        "Transfers between accounts are counted as spending and income (owner policy)."
        if policy.treat_transfers_as_spend
        else "Transfers between your own accounts are excluded from income and expenses."
    )
    return [
        transfers,
        f"Only {currency} transactions are included; no currency conversion is applied.",
        "Amounts are as recorded; balances are not estimated by this report.",
        "Transactions are assigned to a month by their local calendar date.",
    ]


def _warnings(
    flow: CashFlow,
    accounts: Mapping[uuid.UUID, AccountInfo],
) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    if flow.included_count == 0:
        warnings.append(
            {
                "code": "NO_TRANSACTIONS",
                "message": (
                    "No transactions are recorded for this period. Zero totals mean there is "
                    "no data, not that nothing was spent."
                ),
            }
        )
    elif flow.income.amount_minor == 0:
        warnings.append(
            {
                "code": "NO_INCOME_RECORDED",
                "message": "No income is recorded for this period, so no savings rate is shown.",
            }
        )
    if flow.unverified_count:
        warnings.append(
            {
                "code": "UNVERIFIED_RECORDS",
                "message": (
                    f"{flow.unverified_count} included transaction(s) are unverified "
                    "(not yet matched to a statement)."
                ),
            }
        )
    reasons = Counter(e.reason for e in flow.exclusions)
    if reasons.get("currency_mismatch"):
        warnings.append(
            {
                "code": "CURRENCY_EXCLUDED",
                "message": (
                    f"{reasons['currency_mismatch']} transaction(s) in another currency were "
                    "excluded; no conversion is applied."
                ),
            }
        )
    expenses = flow.expenses.amount_minor
    uncategorized = flow.expenses_by_category.get(None, Money.zero(flow.currency)).amount_minor
    if expenses > 0 and Decimal(uncategorized) / Decimal(expenses) >= MANY_UNCATEGORIZED_SHARE:
        warnings.append(
            {
                "code": "MANY_UNCATEGORIZED",
                "message": (
                    "A large share of expenses is uncategorized, so the category breakdown "
                    "is incomplete."
                ),
            }
        )
    quiet = sorted(
        a.name
        for a in accounts.values()
        if a.include_in_spend
        and a.currency == flow.currency
        and a.id not in flow.active_account_ids
    )
    if quiet and flow.included_count > 0:
        warnings.append(
            {
                "code": "ACCOUNT_NO_ACTIVITY",
                "message": "No transactions this period for: " + ", ".join(quiet) + ". "
                "Records may be missing.",
            }
        )
    return warnings


def build_monthly_report(
    *,
    month: str,
    records: Iterable[TxRecord],
    accounts: Mapping[uuid.UUID, AccountInfo],
    policy: Policy,
    currency: str,
    category_names: Mapping[uuid.UUID, str],
    data_as_of: datetime | None,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    start, end = month_bounds(month)
    record_list = list(records)
    flow = compute_cashflow(
        record_list, accounts, policy, currency=currency, period_start=start, period_end=end
    )
    reasons = Counter(e.reason for e in flow.exclusions)
    category_rows: list[tuple[int, str, dict[str, Any]]] = []
    for cid, money in flow.expenses_by_category.items():
        name = category_names.get(cid, "Unknown") if cid else "Uncategorized"
        category_rows.append(
            (
                money.amount_minor,
                name,
                {
                    "category_id": str(cid) if cid else None,
                    "category": name,
                    "total": money.to_dict(),
                },
            )
        )
    category_rows.sort(key=lambda row: (-row[0], row[1]))
    by_category = [row[2] for row in category_rows]
    return {
        "definition_version": DEFINITION_VERSION,
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "currency": currency,
        "accounts": [
            {
                "id": str(a.id),
                "name": a.name,
                "currency": a.currency,
                "included": a.include_in_spend and a.currency == currency,
                "exclusion_reason": (
                    EXCL_ACCOUNT
                    if not a.include_in_spend
                    else ("currency_mismatch" if a.currency != currency else None)
                ),
            }
            for a in sorted(accounts.values(), key=lambda a: (a.name, str(a.id)))
        ],
        "included_count": flow.included_count,
        "excluded": {
            "count": len(flow.exclusions),
            "by_reason": dict(sorted(reasons.items())),
            "records": [
                {"transaction_id": str(e.transaction_id), "reason": e.reason}
                for e in flow.exclusions[:MAX_LISTED_EXCLUSIONS]
            ],
            "truncated": len(flow.exclusions) > MAX_LISTED_EXCLUSIONS,
        },
        "totals": {
            "income": flow.income.to_dict(),
            "expenses": flow.expenses.to_dict(),
            "net": flow.net.to_dict(),
            "savings_rate": None if flow.savings_rate is None else str(flow.savings_rate),
        },
        "by_category": by_category,
        "definitions": DEFINITIONS,
        "assumptions": _assumptions(policy, currency),
        "reconciliation": {
            "status": "contains_unverified" if flow.unverified_count else "all_verified",
            "unverified_count": flow.unverified_count,
        },
        "warnings": _warnings(flow, accounts),
        "data_as_of": iso_utc(data_as_of) if data_as_of else None,
        "generated_at": iso_utc(generated_at or datetime.now(UTC)),
    }
