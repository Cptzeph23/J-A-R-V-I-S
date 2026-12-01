"""Budget tracking. Pure and deterministic: no database, clock, floats or LLM.

A budget is a monthly spending limit, either for one category (including its sub-categories)
or for everything ("overall"). Spend is exactly the monthly report's expense figure (same
inclusion rules, refunds subtract), so a budget never disagrees with the report.

Definitions (DEFINITION_VERSION = "budgets-v1"):
- used_share = spent / limit, 4 decimal places.
- state: `over` when spent exceeds the limit; `at_risk` when at least 80% is used or the
  projection exceeds the limit; otherwise `ok`. A month that has not started is `not_started`.
- projection (current month only, from the 7th day on): spent x days in month / days elapsed.
  It assumes spending continues at the pace so far; a single large payment early in the month
  makes it too high, and bills due late in the month make it too low. It is an estimate and is
  labelled as one. Before day 7 there is not enough data and no projection is made.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal

from apps.common.money import Money

from .cashflow import AccountInfo, Policy, TxRecord, compute_cashflow

DEFINITION_VERSION = "budgets-v1"
RATE_QUANTUM = Decimal("0.0001")
AT_RISK_SHARE = Decimal("0.8")
MIN_DAYS_FOR_PROJECTION = 7


@dataclass(frozen=True, slots=True)
class BudgetSpec:
    id: uuid.UUID
    limit: Money
    # None means "overall": all spending. Otherwise the category and its sub-categories.
    category_ids: frozenset[uuid.UUID] | None


@dataclass(frozen=True, slots=True)
class BudgetStatus:
    budget_id: uuid.UUID
    limit: Money
    spent: Money
    remaining: Money  # negative when over
    used_share: Decimal
    state: str  # not_started | ok | at_risk | over
    projected: Money | None
    projected_share: Decimal | None
    days_elapsed: int
    days_in_month: int


@dataclass(frozen=True, slots=True)
class BudgetReport:
    currency: str
    month: str
    statuses: tuple[BudgetStatus, ...]
    assumptions: tuple[str, ...]


def _days_in_month(first: date) -> int:
    nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return (nxt - first).days


def _share(numerator: int, denominator: int) -> Decimal:
    return (Decimal(numerator) / Decimal(denominator)).quantize(
        RATE_QUANTUM, rounding=ROUND_HALF_EVEN
    )


def assumptions_for(currency: str) -> tuple[str, ...]:
    return (
        f"Only {currency} spending is counted; no currency conversion is applied.",
        "Spending is counted as in the monthly report: refunds subtract, transfers between "
        "your own accounts are excluded unless your accounting policy says otherwise.",
        "A category budget includes that category's sub-categories.",
        "A projection assumes spending continues at the pace so far this month; it is an "
        "estimate, and is shown only from the 7th day of the month.",
    )


def evaluate_budgets(
    specs: Iterable[BudgetSpec],
    records: Iterable[TxRecord],
    accounts: Mapping[uuid.UUID, AccountInfo],
    policy: Policy,
    *,
    currency: str,
    month_start: date,
    today: date,
) -> BudgetReport:
    month_start = month_start.replace(day=1)
    days = _days_in_month(month_start)
    month_end = month_start.replace(day=days)
    flow = compute_cashflow(
        records,
        accounts,
        policy,
        currency=currency,
        period_start=month_start,
        period_end=month_end,
    )
    if today < month_start:
        elapsed = 0
    elif today > month_end:
        elapsed = days
    else:
        elapsed = (today - month_start).days + 1
    in_progress = month_start <= today <= month_end

    statuses: list[BudgetStatus] = []
    for spec in specs:
        if spec.limit.currency != currency or spec.limit.amount_minor <= 0:
            continue
        if spec.category_ids is None:
            spent = flow.expenses.amount_minor
        else:
            spent = sum(
                m.amount_minor
                for cid, m in flow.expenses_by_category.items()
                if cid is not None and cid in spec.category_ids
            )
        limit = spec.limit.amount_minor
        projected: int | None = None
        if in_progress and elapsed >= MIN_DAYS_FOR_PROJECTION:
            raw = Decimal(spent) * Decimal(days) / Decimal(elapsed)
            projected = int(raw.quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
        if elapsed == 0:
            state = "not_started"
        elif spent > limit:
            state = "over"
        elif Decimal(spent) / Decimal(limit) >= AT_RISK_SHARE or (
            projected is not None and projected > limit
        ):
            state = "at_risk"
        else:
            state = "ok"
        statuses.append(
            BudgetStatus(
                budget_id=spec.id,
                limit=spec.limit,
                spent=Money(spent, currency),
                remaining=Money(limit - spent, currency),
                used_share=_share(spent, limit),
                state=state,
                projected=Money(projected, currency) if projected is not None else None,
                projected_share=_share(projected, limit) if projected is not None else None,
                days_elapsed=elapsed,
                days_in_month=days,
            )
        )
    return BudgetReport(
        currency=currency,
        month=month_start.strftime("%Y-%m"),
        statuses=tuple(statuses),
        assumptions=assumptions_for(currency),
    )
