"""Cash-flow calculator: income, expenses, net and savings rate. Pure and deterministic.

No database, no clock, no floats, no LLM. Inputs are plain dataclasses, so every rule can
be tested with hand-computed numbers and with property tests.

Definitions (DEFINITION_VERSION = "cashflow-v1"):
- income    = sum of `income` transactions
              (+ `transfer_in` only when the owner's policy treats transfers as spend/income).
- expenses  = sum of |`expense` + `fee`| (+ |`transfer_out`| under that policy)
              minus `refund` amounts. May be negative if refunds exceed spending.
- net       = income - expenses.
- savings_rate = net / income, rounded to 4 decimal places (half-even); None when income
              is zero, because a rate against no income is undefined, not zero.
Transfers between the owner's own accounts are excluded by default (docs/05 section 4).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Decimal

from apps.common.money import Money

DEFINITION_VERSION = "cashflow-v1"
RATE_QUANTUM = Decimal("0.0001")

EXCL_ACCOUNT = "account_excluded_from_spend"
EXCL_CURRENCY = "currency_mismatch"
EXCL_TRANSFER = "transfer_excluded_by_policy"
EXCL_OUTSIDE = "outside_period"
EXCL_UNKNOWN_ACCOUNT = "unknown_account"

_EXPENSE_KINDS = frozenset({"expense", "fee"})
_TRANSFER_KINDS = frozenset({"transfer_in", "transfer_out"})


@dataclass(frozen=True, slots=True)
class TxRecord:
    id: uuid.UUID
    account_id: uuid.UUID
    posted_on: date
    amount: Money  # signed: inflow positive, outflow negative
    kind: str
    category_id: uuid.UUID | None = None
    merchant: str | None = None
    verified: bool = True
    # Needed only for time-of-day breakdowns (dashboard); None for date-only statement rows.
    posted_at: datetime | None = None
    has_time: bool = False


@dataclass(frozen=True, slots=True)
class AccountInfo:
    id: uuid.UUID
    name: str
    currency: str
    include_in_spend: bool = True


@dataclass(frozen=True, slots=True)
class Policy:
    treat_transfers_as_spend: bool = False


@dataclass(frozen=True, slots=True)
class Exclusion:
    transaction_id: uuid.UUID
    reason: str


@dataclass(frozen=True, slots=True)
class CashFlow:
    currency: str
    income: Money
    expenses: Money
    net: Money
    savings_rate: Decimal | None
    included_count: int
    unverified_count: int
    exclusions: tuple[Exclusion, ...]
    # Expense total per category id (None = uncategorized). Always sums to `expenses`.
    expenses_by_category: Mapping[uuid.UUID | None, Money]
    # Accounts that contributed at least one included record.
    active_account_ids: frozenset[uuid.UUID]


def savings_rate(net: Money, income: Money) -> Decimal | None:
    if income.amount_minor <= 0:
        return None
    return (Decimal(net.amount_minor) / Decimal(income.amount_minor)).quantize(
        RATE_QUANTUM, rounding=ROUND_HALF_EVEN
    )


def exclusion_reason(
    record: TxRecord,
    accounts: Mapping[uuid.UUID, AccountInfo],
    policy: Policy,
    currency: str,
    start: date,
    end: date,
) -> str | None:
    if not start <= record.posted_on <= end:
        return EXCL_OUTSIDE
    account = accounts.get(record.account_id)
    if account is None:
        return EXCL_UNKNOWN_ACCOUNT
    if not account.include_in_spend:
        return EXCL_ACCOUNT
    if record.amount.currency != currency:
        return EXCL_CURRENCY
    if record.kind in _TRANSFER_KINDS and not policy.treat_transfers_as_spend:
        return EXCL_TRANSFER
    return None


def compute_cashflow(
    records: Iterable[TxRecord],
    accounts: Mapping[uuid.UUID, AccountInfo],
    policy: Policy,
    *,
    currency: str,
    period_start: date,
    period_end: date,
) -> CashFlow:
    """Aggregate `records` for one currency and one inclusive date range."""
    income = 0
    expense_by_category: dict[uuid.UUID | None, int] = defaultdict(int)
    exclusions: list[Exclusion] = []
    included = 0
    unverified = 0
    active: set[uuid.UUID] = set()

    for record in records:
        reason = exclusion_reason(record, accounts, policy, currency, period_start, period_end)
        if reason is not None:
            exclusions.append(Exclusion(record.id, reason))
            continue
        included += 1
        active.add(record.account_id)
        if not record.verified:
            unverified += 1
        amount = record.amount.amount_minor
        kind = record.kind
        if kind == "income" or kind == "transfer_in":
            income += amount
        elif kind in _EXPENSE_KINDS or kind == "transfer_out":
            expense_by_category[record.category_id] += -amount
        elif kind == "refund":
            expense_by_category[record.category_id] -= amount
        else:  # pragma: no cover - guarded by the database CHECK and TransactionKind
            raise ValueError(f"Unknown transaction kind {kind!r}")

    expenses_minor = sum(expense_by_category.values())
    income_money = Money(income, currency)
    expenses_money = Money(expenses_minor, currency)
    net = income_money - expenses_money
    return CashFlow(
        currency=currency,
        income=income_money,
        expenses=expenses_money,
        net=net,
        savings_rate=savings_rate(net, income_money),
        included_count=included,
        unverified_count=unverified,
        exclusions=tuple(sorted(exclusions, key=lambda e: (str(e.transaction_id), e.reason))),
        expenses_by_category={k: Money(v, currency) for k, v in expense_by_category.items()},
        active_account_ids=frozenset(active),
    )
