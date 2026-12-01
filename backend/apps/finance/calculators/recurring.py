"""Recurring-charge detection. Pure and deterministic: no database, clock, floats or LLM.

A charge is "recurring" when the same merchant is paid at a steady interval, at least
`MIN_OCCURRENCES` times, for a steady amount. This is a pattern in the data, not knowledge of
a contract: the owner may have cancelled, or the pattern may be a habit rather than a
subscription. Every result carries the evidence (count, dates, amounts) so it can be checked.

Definitions (DEFINITION_VERSION = "recurring-v1"):
- Only spending records count: `expense` and `fee` outflows in the report currency, from
  accounts included in spend. Transfers, income and refunds are ignored.
- Same-day charges at one merchant are summed into one occurrence.
- Cadence is chosen from the median gap between occurrences (weekly 7 days, biweekly 14,
  monthly 28 to 33, quarterly 88 to 95, yearly 360 to 370). At least 75% of gaps must sit in
  the cadence's window, otherwise the merchant is not reported.
- Amount pattern: `fixed` when every amount is within 10% of the median amount, `variable`
  when at least 75% are within 25%; anything more erratic is not reported.
- Active: the next charge is not yet more than half a period overdue.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from itertools import pairwise
from statistics import median

from apps.common.money import Money

from .cashflow import AccountInfo, Policy, TxRecord, exclusion_reason

DEFINITION_VERSION = "recurring-v1"
MIN_OCCURRENCES = 3
LOOKBACK_DAYS = 400
MAX_EVIDENCE = 12
GAP_SHARE = Decimal("0.75")
FIXED_TOLERANCE = Decimal("0.10")
VARIABLE_TOLERANCE = Decimal("0.25")
VARIABLE_SHARE = Decimal("0.75")

# name -> (min gap, max gap, nominal days, charges per year)
CADENCES: dict[str, tuple[int, int, int, int]] = {
    "weekly": (6, 8, 7, 52),
    "biweekly": (12, 16, 14, 26),
    "monthly": (28, 33, 30, 12),
    "quarterly": (88, 95, 91, 4),
    "yearly": (360, 370, 365, 1),
}
_SPENDING_KINDS = frozenset({"expense", "fee"})


@dataclass(frozen=True, slots=True)
class RecurringCharge:
    merchant: str
    cadence: str
    amount_pattern: str  # fixed | variable
    typical_amount: Money  # median occurrence amount, positive
    monthly_equivalent: Money
    occurrences: int
    first_seen: date
    last_seen: date
    next_expected: date
    active: bool
    confidence: str  # low | medium | high
    evidence_dates: tuple[date, ...]
    evidence_amounts: tuple[Money, ...]
    transaction_ids: tuple[uuid.UUID, ...]
    category_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class RecurringReport:
    currency: str
    as_of: date
    charges: tuple[RecurringCharge, ...]
    active_monthly_total: Money
    assumptions: tuple[str, ...]


def assumptions_for(currency: str) -> tuple[str, ...]:
    return (
        f"Only {currency} spending is considered; no currency conversion is applied.",
        f"A merchant needs at least {MIN_OCCURRENCES} charges at a steady interval to be listed.",
        "This is a pattern in recorded transactions, not knowledge of a contract: you may "
        "already have cancelled it, or it may be a habit rather than a subscription.",
        "Frequent small purchases (daily or several a week) are habits, not recurring charges.",
        "Monthly equivalent = typical amount scaled to a month (weekly x52/12, biweekly "
        "x26/12, quarterly /3, yearly /12).",
    )


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + (day.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    # Clamp the day to the length of the target month (31 Jan + 1 month = 28/29 Feb).
    next_month = date(year + (month == 12), month % 12 + 1, 1)
    last = (next_month - timedelta(days=1)).day
    return date(year, month, min(day.day, last))


def _next_expected(cadence: str, last: date) -> date:
    if cadence == "monthly":
        return _add_months(last, 1)
    if cadence == "quarterly":
        return _add_months(last, 3)
    if cadence == "yearly":
        return _add_months(last, 12)
    return last + timedelta(days=CADENCES[cadence][2])


def _cadence_of(gaps: list[int]) -> str | None:
    middle = median(gaps)
    for name, (low, high, _, _) in CADENCES.items():
        if low <= middle <= high:
            inside = sum(1 for g in gaps if low <= g <= high)
            if Decimal(inside) / Decimal(len(gaps)) >= GAP_SHARE:
                return name
            return None
    return None


def _amount_pattern(amounts: list[int]) -> str | None:
    middle = Decimal(median(amounts))
    if middle <= 0:
        return None

    def within(tolerance: Decimal) -> int:
        return sum(1 for a in amounts if abs(Decimal(a) - middle) <= middle * tolerance)

    if within(FIXED_TOLERANCE) == len(amounts):
        return "fixed"
    if Decimal(within(VARIABLE_TOLERANCE)) / Decimal(len(amounts)) >= VARIABLE_SHARE:
        return "variable"
    return None


def monthly_equivalent(amount: Money, cadence: str) -> Money:
    per_year = CADENCES[cadence][3]
    value = Decimal(amount.amount_minor) * Decimal(per_year) / Decimal(12)
    return Money(int(value.quantize(Decimal(1), rounding=ROUND_HALF_EVEN)), amount.currency)


def _confidence(count: int, pattern: str, gap_share: Decimal) -> str:
    if count >= 6 and pattern == "fixed" and gap_share == 1:
        return "high"
    if count >= 4 and gap_share >= Decimal("0.85"):
        return "medium"
    return "low"


def detect_recurring(
    records: Iterable[TxRecord],
    accounts: Mapping[uuid.UUID, AccountInfo],
    policy: Policy,
    *,
    currency: str,
    as_of: date,
) -> RecurringReport:
    start = as_of - timedelta(days=LOOKBACK_DAYS)
    # merchant key -> day -> [total, ids, category]
    days: dict[str, dict[date, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0]))
    ids: dict[str, dict[date, list[uuid.UUID]]] = defaultdict(lambda: defaultdict(list))
    names: dict[str, str] = {}
    categories: dict[str, dict[uuid.UUID | None, int]] = defaultdict(lambda: defaultdict(int))

    for record in records:
        if record.kind not in _SPENDING_KINDS or not record.merchant:
            continue
        if exclusion_reason(record, accounts, policy, currency, start, as_of) is not None:
            continue
        key = record.merchant.casefold().strip()
        names.setdefault(key, record.merchant)
        days[key][record.posted_on][0] += -record.amount.amount_minor
        ids[key][record.posted_on].append(record.id)
        categories[key][record.category_id] += 1

    charges: list[RecurringCharge] = []
    for key, by_day in days.items():
        dates = sorted(by_day)
        if len(dates) < MIN_OCCURRENCES:
            continue
        gaps = [(b - a).days for a, b in pairwise(dates)]
        cadence = _cadence_of(gaps)
        if cadence is None:
            continue
        amounts = [by_day[d][0] for d in dates]
        pattern = _amount_pattern(amounts)
        if pattern is None:
            continue
        low, high = CADENCES[cadence][0], CADENCES[cadence][1]
        gap_share = Decimal(sum(1 for g in gaps if low <= g <= high)) / Decimal(len(gaps))
        typical = Money(int(median(amounts)), currency)
        nxt = _next_expected(cadence, dates[-1])
        grace = timedelta(days=CADENCES[cadence][2] // 2)
        recent = dates[-MAX_EVIDENCE:]
        top_category = max(categories[key].items(), key=lambda kv: (kv[1], str(kv[0])))[0]
        charges.append(
            RecurringCharge(
                merchant=names[key],
                cadence=cadence,
                amount_pattern=pattern,
                typical_amount=typical,
                monthly_equivalent=monthly_equivalent(typical, cadence),
                occurrences=len(dates),
                first_seen=dates[0],
                last_seen=dates[-1],
                next_expected=nxt,
                active=as_of <= nxt + grace,
                confidence=_confidence(len(dates), pattern, gap_share),
                evidence_dates=tuple(recent),
                evidence_amounts=tuple(Money(by_day[d][0], currency) for d in recent),
                transaction_ids=tuple(i for d in recent for i in sorted(ids[key][d], key=str)),
                category_id=top_category,
            )
        )
    charges.sort(key=lambda c: (-c.monthly_equivalent.amount_minor, c.merchant.casefold()))
    total = sum(c.monthly_equivalent.amount_minor for c in charges if c.active)
    return RecurringReport(
        currency=currency,
        as_of=as_of,
        charges=tuple(charges),
        active_monthly_total=Money(total, currency),
        assumptions=assumptions_for(currency),
    )
