"""What-if scenarios. Pure and deterministic: no database, clock, floats or LLM.

A scenario takes the owner's recent monthly averages (the baseline) and applies a list of
adjustments, then reports the monthly and cumulative difference. It describes arithmetic on
the owner's own numbers, not a forecast: nothing is compounded, no interest or inflation is
assumed, and the baseline is whatever the recorded months averaged.

Definitions (DEFINITION_VERSION = "scenario-v1"):
- reduce_category: lowers a category's monthly spend by a percent or a monthly amount, never
  by more than the category's average (you cannot save more than you spend).
- cancel_recurring: removes a recurring charge's monthly equivalent.
- change_income: changes monthly income by a percent or a signed monthly amount.
- add_expense: adds a new monthly expense.
- savings_rate = net / income, 4 decimal places; None when income is zero.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

from apps.common.money import Money

DEFINITION_VERSION = "scenario-v1"
MAX_HORIZON_MONTHS = 60
MIN_BASELINE_MONTHS = 3
KINDS = frozenset({"reduce_category", "cancel_recurring", "change_income", "add_expense"})
RATE_QUANTUM = Decimal("0.0001")


class ScenarioError(ValueError):
    """The scenario cannot be computed as described."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Baseline:
    currency: str
    months: int  # complete months that went into the averages
    income: Money  # average per month
    expenses: Money  # average per month
    expenses_by_category: Mapping[uuid.UUID | None, Money]  # average per month
    net_min: Money  # lowest and highest monthly net seen, to show how much it varies
    net_max: Money

    @property
    def net(self) -> Money:
        return self.income - self.expenses


@dataclass(frozen=True, slots=True)
class Adjustment:
    kind: str
    label: str = ""
    category_id: uuid.UUID | None = None
    percent: Decimal | None = None
    amount: Money | None = None  # monthly, positive unless `change_income`


@dataclass(frozen=True, slots=True)
class AdjustmentEffect:
    label: str
    kind: str
    net_change: Money  # per month; positive improves net
    note: str


@dataclass(frozen=True, slots=True)
class Position:
    income: Money
    expenses: Money
    net: Money
    savings_rate: Decimal | None


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    currency: str
    horizon_months: int
    before: Position
    after: Position
    monthly_change: Money
    cumulative_change: Money
    effects: tuple[AdjustmentEffect, ...]
    baseline_months: int
    net_range: tuple[Money, Money]
    assumptions: tuple[str, ...]
    warnings: tuple[str, ...]


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def _position(income: int, expenses: int, currency: str) -> Position:
    net = income - expenses
    rate = (
        (Decimal(net) / Decimal(income)).quantize(RATE_QUANTUM, rounding=ROUND_HALF_EVEN)
        if income > 0
        else None
    )
    return Position(Money(income, currency), Money(expenses, currency), Money(net, currency), rate)


def _share(base: Money, percent: Decimal) -> int:
    return _round(Decimal(base.amount_minor) * percent / Decimal(100))


def compute_scenario(
    baseline: Baseline,
    adjustments: Sequence[Adjustment],
    *,
    horizon_months: int,
    category_names: Mapping[uuid.UUID, str] | None = None,
) -> ScenarioResult:
    if not 1 <= horizon_months <= MAX_HORIZON_MONTHS:
        raise ScenarioError("invalid_horizon", f"Horizon must be 1 to {MAX_HORIZON_MONTHS} months.")
    if not adjustments:
        raise ScenarioError("no_adjustments", "Give at least one adjustment.")
    currency = baseline.currency
    names = category_names or {}
    income = baseline.income.amount_minor
    expenses = baseline.expenses.amount_minor
    category_left = {k: v.amount_minor for k, v in baseline.expenses_by_category.items()}
    effects: list[AdjustmentEffect] = []
    warnings: list[str] = []

    for adj in adjustments:
        if adj.kind not in KINDS:
            raise ScenarioError("unknown_adjustment", f"Unknown adjustment kind {adj.kind!r}.")
        if adj.amount is not None and adj.amount.currency != currency:
            raise ScenarioError("currency_mismatch", f"Amounts must be in {currency}.")
        if (adj.percent is None) == (adj.amount is None) and adj.kind in (
            "reduce_category",
            "change_income",
        ):
            raise ScenarioError("percent_or_amount", f"{adj.kind} needs a percent or an amount.")
        if adj.percent is not None and not Decimal(-100) <= adj.percent <= Decimal(1000):
            raise ScenarioError("invalid_percent", "Percent is out of range.")

        if adj.kind == "reduce_category":
            available = category_left.get(adj.category_id, 0)
            cut = (
                _share(Money(available, currency), adj.percent)
                if adj.percent is not None
                else (adj.amount.amount_minor if adj.amount else 0)
            )
            if cut < 0:
                raise ScenarioError("invalid_amount", "A reduction cannot be negative.")
            applied = min(cut, available)
            note = "Applied in full."
            if applied < cut:
                note = (
                    f"Capped at the category's average spend ({Money(available, currency).format()}"
                    "); you cannot save more than you spend."
                )
                warnings.append(f"{adj.label or 'A reduction'} was capped at the average spend.")
            if available == 0:
                note = "No average spend recorded in this category, so nothing changes."
            category_left[adj.category_id] = available - applied
            expenses -= applied
            change = applied
            fallback = (
                names.get(adj.category_id, "category") if adj.category_id else "uncategorized"
            )
            label = adj.label or fallback
        elif adj.kind == "cancel_recurring":
            if adj.amount is None or adj.amount.amount_minor <= 0:
                raise ScenarioError("invalid_amount", "cancel_recurring needs a positive amount.")
            change = adj.amount.amount_minor
            expenses -= change
            note = "Removes the charge's monthly equivalent."
            label = adj.label or "recurring charge"
        elif adj.kind == "change_income":
            delta = (
                _share(baseline.income, adj.percent)
                if adj.percent is not None
                else (adj.amount.amount_minor if adj.amount else 0)
            )
            income += delta
            change = delta
            note = "Changes monthly income; no tax or deductions are modelled."
            label = adj.label or "income"
        else:  # add_expense
            if adj.amount is None or adj.amount.amount_minor <= 0:
                raise ScenarioError("invalid_amount", "add_expense needs a positive amount.")
            expenses += adj.amount.amount_minor
            change = -adj.amount.amount_minor
            note = "Adds a new monthly cost."
            label = adj.label or "new expense"
        effects.append(AdjustmentEffect(label, adj.kind, Money(change, currency), note))

    before = _position(baseline.income.amount_minor, baseline.expenses.amount_minor, currency)
    after = _position(income, expenses, currency)
    monthly = after.net.amount_minor - before.net.amount_minor
    if baseline.months < MIN_BASELINE_MONTHS:
        warnings.append(
            f"Only {baseline.months} complete month(s) of data back this baseline; "
            f"{MIN_BASELINE_MONTHS} or more make it more reliable."
        )
    if baseline.income.amount_minor == 0:
        warnings.append("No income is recorded, so no savings rate can be shown.")
    return ScenarioResult(
        currency=currency,
        horizon_months=horizon_months,
        before=before,
        after=after,
        monthly_change=Money(monthly, currency),
        cumulative_change=Money(monthly * horizon_months, currency),
        effects=tuple(effects),
        baseline_months=baseline.months,
        net_range=(baseline.net_min, baseline.net_max),
        assumptions=(
            f"Baseline is the average of the last {baseline.months} complete month(s) of "
            f"recorded {currency} data.",
            "The change is applied unchanged every month; nothing is compounded and no "
            "interest, inflation or tax is modelled.",
            "Your real spending varies month to month; the range below shows how much your "
            "net actually varied.",
            "This is arithmetic on your own numbers, not a prediction.",
        ),
        warnings=tuple(warnings),
    )
