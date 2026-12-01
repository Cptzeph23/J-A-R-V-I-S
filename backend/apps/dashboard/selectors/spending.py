"""Spending card: where (merchant), what (category), when (hour), which account (FR-DSH-001).

All arithmetic is done by `finance.calculators.breakdown`, which shares its inclusion rules
with the monthly report, so a dashboard total and a report total can never disagree.
"""

from __future__ import annotations

import uuid
from typing import Any

from django.db.models import Max

from apps.accounts.models import User
from apps.common.money import Money
from apps.finance.calculators.breakdown import SpendBreakdown, spend_breakdown
from apps.finance.calculators.cashflow import DEFINITION_VERSION, AccountInfo, Policy, TxRecord
from apps.finance.models import AccountingPolicy, Category, FinancialAccount, Transaction

from ..ranges import DashboardRange
from ._collection import unavailable_card

SOURCE = "transactions"
UNCATEGORIZED = "uncategorized"
NO_MERCHANT = "No merchant"


def _records(owner: User, rng: DashboardRange) -> list[TxRecord]:
    rows = (
        Transaction.objects.live_for_owner(owner)
        .filter(posted_on__gte=rng.first, posted_on__lte=rng.last)
        .values_list(
            "id",
            "account_id",
            "posted_on",
            "amount_minor",
            "currency",
            "kind",
            "category_id",
            "merchant__name",
            "verification",
            "posted_at",
            "has_time",
        )
    )
    return [
        TxRecord(
            id=r[0],
            account_id=r[1],
            posted_on=r[2],
            amount=Money(r[3], r[4]),
            kind=r[5],
            category_id=r[6],
            merchant=r[7],
            verified=r[8] == "verified",
            posted_at=r[9],
            has_time=r[10],
        )
        for r in rows
    ]


def _format(
    b: SpendBreakdown,
    rng: DashboardRange,
    names: dict[uuid.UUID, str],
    accounts: dict[uuid.UUID, AccountInfo],
) -> dict[str, Any]:
    zero = Money(0, b.currency)
    by_category = sorted(
        b.by_category.items(),
        key=lambda kv: (-kv[1].amount_minor, kv[0] is None, names.get(kv[0], "") if kv[0] else ""),
    )
    reasons: dict[str, int] = {}
    for e in b.exclusions:
        reasons[e.reason] = reasons.get(e.reason, 0) + 1
    return {
        "currency": b.currency,
        "total": b.total.to_dict(),
        "included_count": b.included_count,
        "by_merchant": [
            {"merchant": m.merchant, "total": m.total.to_dict(), "count": m.count}
            for m in b.by_merchant
        ],
        "by_category": [
            {
                "category_id": str(cid) if cid else None,
                "category": names.get(cid, UNCATEGORIZED) if cid else UNCATEGORIZED,
                "total": money.to_dict(),
            }
            for cid, money in by_category
        ],
        "by_account": [
            {
                "account_id": str(aid),
                "account": accounts[aid].name if aid in accounts else "",
                "total": money.to_dict(),
            }
            for aid, money in sorted(
                b.by_account.items(), key=lambda kv: (-kv[1].amount_minor, str(kv[0]))
            )
        ],
        "by_day": [
            {
                "date": day.isoformat(),
                "total": (b.by_day.get(day, (zero, 0))[0]).to_dict(),
                "count": b.by_day.get(day, (zero, 0))[1],
            }
            for day in rng.days
        ],
        "by_hour": [{"hour": h, "total": b.by_hour[h].to_dict()} for h in sorted(b.by_hour)],
        "untimed": b.untimed.to_dict(),
        "top_transactions": [
            {
                "id": str(t.record.id),
                "posted_on": t.record.posted_on.isoformat(),
                "merchant": t.record.merchant,
                "category": names.get(t.record.category_id, UNCATEGORIZED)
                if t.record.category_id
                else UNCATEGORIZED,
                "amount": t.spend.to_dict(),
            }
            for t in b.top
        ],
        "excluded": {"count": len(b.exclusions), "by_reason": dict(sorted(reasons.items()))},
        "unverified_included": b.unverified_count,
        "definition_version": DEFINITION_VERSION,
    }


def spending_card(owner: User, rng: DashboardRange, *, currency: str) -> dict[str, Any]:
    latest = Transaction.objects.live_for_owner(owner).aggregate(latest=Max("created_at"))["latest"]
    if latest is None:
        return unavailable_card(SOURCE, "no_transactions_recorded")

    accounts = {
        a.pk: AccountInfo(
            id=a.pk, name=a.name, currency=a.currency, include_in_spend=a.include_in_spend
        )
        for a in FinancialAccount.objects.for_owner(owner)
    }
    names: dict[uuid.UUID, str] = dict(Category.objects.for_owner(owner).values_list("pk", "name"))
    # Read, never create: a GET must not write.
    row = AccountingPolicy.objects.for_owner(owner).first()
    policy = Policy(treat_transfers_as_spend=bool(row and row.treat_transfers_as_spend))
    breakdown = spend_breakdown(
        _records(owner, rng),
        accounts,
        policy,
        currency=currency,
        period_start=rng.first,
        period_end=rng.last,
        zone=rng.zone,
    )
    return {
        "available": True,
        "reason": None,
        "source": SOURCE,
        "data_as_of": latest,
        **_format(breakdown, rng, names, accounts),
    }
