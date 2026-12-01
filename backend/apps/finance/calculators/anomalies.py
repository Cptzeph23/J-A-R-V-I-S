"""Unusual-spending detection. Pure and deterministic: no database, clock, floats or LLM.

Two checks, both against the owner's own history and both robust to a single odd month
(median and median absolute deviation, not mean and standard deviation):

1. Category month: spend in a category this month is far above its usual monthly spend.
2. Single purchase: one purchase is far above the usual purchase in its category.

A flag means "different from your own past", not "wrong". History is required before anything
is flagged: with too little data the result says so instead of guessing.

Definitions (DEFINITION_VERSION = "anomalies-v1"):
- Spend is computed exactly like the monthly report (same inclusion rules, refunds subtract).
- usual = median of the history; spread = 1.4826 x MAD, never below 10% of the usual value.
- Category month is flagged when it exceeds usual by more than 3 x spread, is at least 125%
  of usual, and exceeds usual by at least `min_excess`.
- Single purchase is flagged when it exceeds the usual purchase by more than 4 x spread, is at
  least twice the usual purchase, and exceeds it by at least `min_excess`; it needs at least
  five earlier purchases in the same category.
- A month still in progress is compared as it stands: a flag is real, but a month that is not
  flagged yet may still become unusual.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from apps.common.money import Money

from .cashflow import AccountInfo, Policy, TxRecord, compute_cashflow, exclusion_reason

DEFINITION_VERSION = "anomalies-v1"
MAD_SCALE = Decimal("1.4826")
SPREAD_FLOOR = Decimal("0.10")
MIN_HISTORY_MONTHS = 3
HISTORY_MONTHS = 6
MIN_HISTORY_PURCHASES = 5
CATEGORY_SIGMAS = Decimal(3)
CATEGORY_MIN_RATIO = Decimal("1.25")
PURCHASE_SIGMAS = Decimal(4)
PURCHASE_MIN_RATIO = Decimal(2)
DEFAULT_MIN_EXCESS_MAJOR = Decimal(500)
_SPENDING_KINDS = frozenset({"expense", "fee"})


@dataclass(frozen=True, slots=True)
class CategoryAnomaly:
    category_id: uuid.UUID | None
    month: str
    spent: Money
    usual: Money
    excess: Money
    history_months: int
    ratio: Decimal  # spent / usual, 2 decimal places


@dataclass(frozen=True, slots=True)
class PurchaseAnomaly:
    transaction_id: uuid.UUID
    category_id: uuid.UUID | None
    merchant: str | None
    posted_on: date
    amount: Money
    usual: Money
    history_purchases: int
    ratio: Decimal


@dataclass(frozen=True, slots=True)
class AnomalyReport:
    currency: str
    month: str
    categories: tuple[CategoryAnomaly, ...]
    purchases: tuple[PurchaseAnomaly, ...]
    # Categories skipped because history was too short, so "nothing flagged" is not read
    # as "all normal".
    insufficient_history: tuple[uuid.UUID | None, ...]
    assumptions: tuple[str, ...]


def assumptions_for(currency: str, min_excess: Money) -> tuple[str, ...]:
    return (
        f"Only {currency} spending is considered; no currency conversion is applied.",
        f"A category needs spending in at least {MIN_HISTORY_MONTHS} of the previous "
        f"{HISTORY_MONTHS} months before it can be flagged.",
        "Unusual means different from your own history (median and spread), not wrong.",
        f"Differences smaller than {min_excess.format()} are ignored.",
        "A month in progress is compared as it stands so far.",
    )


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _previous_month_start(day: date) -> date:
    return _month_start(_month_start(day) - timedelta(days=1))


def _month_end(first: date) -> date:
    return (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def _spread(values: list[int], usual: Decimal) -> Decimal:
    mad = Decimal(median(abs(Decimal(v) - usual) for v in values))
    return max(MAD_SCALE * mad, usual * SPREAD_FLOOR)


def detect_anomalies(
    records: Iterable[TxRecord],
    accounts: Mapping[uuid.UUID, AccountInfo],
    policy: Policy,
    *,
    currency: str,
    month_start: date,
    min_excess: Money | None = None,
) -> AnomalyReport:
    month_start = _month_start(month_start)
    excess_floor = min_excess or Money.from_decimal(DEFAULT_MIN_EXCESS_MAJOR, currency)
    rows = list(records)

    # Month windows: the target month and up to HISTORY_MONTHS before it.
    starts = [month_start]
    for _ in range(HISTORY_MONTHS):
        starts.append(_previous_month_start(starts[-1]))
    history_starts = starts[1:]

    def spend_by_category(first: date) -> dict[uuid.UUID | None, int]:
        flow = compute_cashflow(
            rows,
            accounts,
            policy,
            currency=currency,
            period_start=first,
            period_end=_month_end(first),
        )
        return {k: v.amount_minor for k, v in flow.expenses_by_category.items()}

    current = spend_by_category(month_start)
    history = [spend_by_category(first) for first in history_starts]

    categories: list[CategoryAnomaly] = []
    insufficient: list[uuid.UUID | None] = []
    for category_id, spent in current.items():
        if spent <= 0:
            continue
        prior = [h[category_id] for h in history if h.get(category_id, 0) > 0]
        if len(prior) < MIN_HISTORY_MONTHS:
            insufficient.append(category_id)
            continue
        usual = Decimal(median(prior))
        spread = _spread(prior, usual)
        excess = Decimal(spent) - usual
        if (
            excess > CATEGORY_SIGMAS * spread
            and Decimal(spent) >= usual * CATEGORY_MIN_RATIO
            and excess >= excess_floor.amount_minor
        ):
            categories.append(
                CategoryAnomaly(
                    category_id=category_id,
                    month=month_start.strftime("%Y-%m"),
                    spent=Money(spent, currency),
                    usual=Money(int(usual), currency),
                    excess=Money(int(excess), currency),
                    history_months=len(prior),
                    ratio=(Decimal(spent) / usual).quantize(Decimal("0.01")),
                )
            )

    # Single purchases: history is every earlier qualifying purchase in the same category.
    window_start = history_starts[-1]
    prior_amounts: dict[uuid.UUID | None, list[int]] = defaultdict(list)
    in_month: list[TxRecord] = []
    month_end = _month_end(month_start)
    for record in rows:
        if record.kind not in _SPENDING_KINDS:
            continue
        if exclusion_reason(record, accounts, policy, currency, window_start, month_end):
            continue
        if record.posted_on >= month_start:
            in_month.append(record)
        else:
            prior_amounts[record.category_id].append(-record.amount.amount_minor)

    purchases: list[PurchaseAnomaly] = []
    for record in in_month:
        if record.category_id is None:
            continue  # no category, no meaningful peer group
        peers = prior_amounts.get(record.category_id, [])
        if len(peers) < MIN_HISTORY_PURCHASES:
            continue
        usual = Decimal(median(peers))
        amount = -record.amount.amount_minor
        excess = Decimal(amount) - usual
        if (
            excess > PURCHASE_SIGMAS * _spread(peers, usual)
            and Decimal(amount) >= usual * PURCHASE_MIN_RATIO
            and excess >= excess_floor.amount_minor
        ):
            purchases.append(
                PurchaseAnomaly(
                    transaction_id=record.id,
                    category_id=record.category_id,
                    merchant=record.merchant,
                    posted_on=record.posted_on,
                    amount=Money(amount, currency),
                    usual=Money(int(usual), currency),
                    history_purchases=len(peers),
                    ratio=(Decimal(amount) / usual).quantize(Decimal("0.01")),
                )
            )

    categories.sort(key=lambda a: (-a.excess.amount_minor, str(a.category_id)))
    purchases.sort(key=lambda a: (-a.amount.amount_minor, str(a.transaction_id)))
    return AnomalyReport(
        currency=currency,
        month=month_start.strftime("%Y-%m"),
        categories=tuple(categories),
        purchases=tuple(purchases),
        insufficient_history=tuple(sorted(insufficient, key=str)),
        assumptions=assumptions_for(currency, excess_floor),
    )
