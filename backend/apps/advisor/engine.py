"""Recommendation engine. Pure and deterministic: no database, clock, floats or LLM.

It turns the calculators' outputs into recommendation drafts. Every draft carries the six
things a recommendation must always state (docs/04-SRS.md FR-SAV-001):

  data         the recorded facts it rests on, with period and source
  assumptions  what had to be assumed
  impact       the estimated monthly and yearly effect, as a range, and what it depends on
  tradeoffs    what the owner gives up
  uncertainty  a confidence level and the reasons for it
  tracking     the measurable figure, its baseline and target, and how it will be checked

`payload_problems` is the single gate: a draft that fails it is never stored (and the
database independently requires the six keys). Impact is always an estimate, never a promise.

Kinds (RULES_VERSION = 1):
- review_recurring  an active recurring charge worth looking at
- budget_overrun    a budget exceeded in two of the last three months, or on track to be
- unusual_spend     a category far above its usual month
- cover_gap         spending exceeds income on average, with the biggest non-essential levers
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from apps.common.money import Money
from apps.finance.calculators.anomalies import AnomalyReport
from apps.finance.calculators.budgets import BudgetStatus
from apps.finance.calculators.recurring import RecurringReport

from .scenarios import Baseline

RULES_VERSION = 1
REQUIRED_KEYS = ("data", "assumptions", "impact", "tradeoffs", "uncertainty", "tracking")
WINDOW_DAYS = 30
MAX_RECURRING = 5
MAX_LEVERS = 3
MIN_RECURRING_SHARE = Decimal("0.01")  # of average monthly spending
MIN_GAP_MONTHS = 3
KINDS = ("review_recurring", "budget_overrun", "unusual_spend", "cover_gap")


@dataclass(frozen=True, slots=True)
class BudgetHistory:
    """One budget with its spend in recent complete months (oldest first)."""

    budget_id: uuid.UUID
    label: str
    category_id: uuid.UUID | None  # None = overall
    limit: Money
    months: tuple[tuple[str, Money], ...]
    current: BudgetStatus | None = None


@dataclass(frozen=True, slots=True)
class EngineInput:
    currency: str
    as_of: date
    baseline: Baseline
    recurring: RecurringReport
    anomalies: AnomalyReport
    budgets: tuple[BudgetHistory, ...]
    category_names: Mapping[uuid.UUID, str]
    essential_categories: frozenset[uuid.UUID]


@dataclass(frozen=True, slots=True)
class Draft:
    kind: str
    dedupe_key: str
    title: str
    summary: str
    estimated_monthly_minor: int
    currency: str
    payload: dict[str, Any] = field(default_factory=dict)


def payload_problems(payload: Mapping[str, Any]) -> list[str]:
    """Why `payload` is not a complete recommendation; empty when it is."""
    problems = [f"missing {k}" for k in REQUIRED_KEYS if k not in payload]
    if problems:
        return problems
    for key in ("data", "assumptions", "tradeoffs"):
        value = payload[key]
        if not isinstance(value, list) or not value:
            problems.append(f"{key} must be a non-empty list")
    impact = payload["impact"]
    for key in ("monthly_minor", "annual_minor", "low_minor", "high_minor", "currency", "basis"):
        if not isinstance(impact, dict) or key not in impact:
            problems.append(f"impact.{key} missing")
    uncertainty = payload["uncertainty"]
    if (
        not isinstance(uncertainty, dict)
        or uncertainty.get("confidence") not in {"low", "medium", "high"}
        or not uncertainty.get("reasons")
    ):
        problems.append("uncertainty needs a confidence level and reasons")
    tracking = payload["tracking"]
    for key in ("metric", "baseline_minor", "target_minor", "currency", "window_days", "method"):
        if not isinstance(tracking, dict) or key not in tracking:
            problems.append(f"tracking.{key} missing")
    return problems


def _fact(
    label: str, money: Money | None, period: str, source: str, note: str = ""
) -> dict[str, Any]:
    fact: dict[str, Any] = {"label": label, "period": period, "source": source}
    if money is not None:
        fact["amount_minor"] = money.amount_minor
        fact["currency"] = money.currency
        fact["text"] = money.format()
    if note:
        fact["note"] = note
    return fact


def _payload(
    *,
    data: list[dict[str, Any]],
    assumptions: list[str],
    monthly: int,
    low: int,
    high: int,
    currency: str,
    basis: str,
    tradeoffs: list[str],
    confidence: str,
    reasons: list[str],
    metric: str,
    subject: dict[str, Any],
    baseline: int,
    target: int,
    method: str,
) -> dict[str, Any]:
    return {
        "rules_version": RULES_VERSION,
        "data": data,
        "assumptions": assumptions,
        "impact": {
            "monthly_minor": monthly,
            "annual_minor": monthly * 12,
            "low_minor": low,
            "high_minor": high,
            "currency": currency,
            "basis": basis,
            "is_estimate": True,
        },
        "tradeoffs": tradeoffs,
        "uncertainty": {"confidence": confidence, "reasons": reasons},
        "tracking": {
            "metric": metric,
            "subject": subject,
            "baseline_minor": baseline,
            "target_minor": target,
            "currency": currency,
            "window_days": WINDOW_DAYS,
            "method": method,
        },
    }


def _recurring(inp: EngineInput) -> list[Draft]:
    avg_spend = inp.baseline.expenses.amount_minor
    threshold = int(Decimal(avg_spend) * MIN_RECURRING_SHARE)
    drafts: list[Draft] = []
    for charge in inp.recurring.charges:
        if not charge.active:
            continue
        if charge.category_id in inp.essential_categories:
            continue
        if charge.monthly_equivalent.amount_minor <= max(threshold, 0):
            continue
        monthly = charge.monthly_equivalent
        period = f"{charge.first_seen.isoformat()} to {charge.last_seen.isoformat()}"
        reasons = [
            f"{charge.occurrences} charges found at a {charge.cadence} interval.",
            f"The amount is {charge.amount_pattern}.",
            "We cannot see what the service is or whether you still use it.",
        ]
        drafts.append(
            Draft(
                kind="review_recurring",
                dedupe_key=f"recurring:{charge.merchant.casefold()}",
                title=f"Review the recurring charge to {charge.merchant}",
                summary=(
                    f"{charge.merchant} has been charged about {charge.typical_amount.format()} "
                    f"{charge.cadence}, roughly {monthly.format()} a month. If you no longer "
                    "need it, cancelling would save about that."
                ),
                estimated_monthly_minor=monthly.amount_minor,
                currency=inp.currency,
                payload=_payload(
                    data=[
                        _fact(
                            "Typical charge",
                            charge.typical_amount,
                            period,
                            "transactions",
                            f"{charge.cadence}, {charge.occurrences} occurrences",
                        ),
                        _fact("Monthly equivalent", monthly, period, "calculated"),
                        _fact(
                            "Last charge",
                            charge.evidence_amounts[-1],
                            charge.last_seen.isoformat(),
                            "transactions",
                        ),
                    ],
                    assumptions=[
                        "The charge continues at the same interval and amount.",
                        "Monthly equivalent scales the typical amount to a month.",
                    ],
                    monthly=monthly.amount_minor,
                    low=0,
                    high=monthly.amount_minor,
                    currency=inp.currency,
                    basis="Saves the full amount only if you cancel; keeping it saves nothing.",
                    tradeoffs=[
                        "You lose whatever the charge pays for.",
                        "Cancelling and restarting later may cost more than keeping it.",
                    ],
                    confidence=charge.confidence,
                    reasons=reasons,
                    metric="merchant_spend",
                    subject={"merchant": charge.merchant},
                    baseline=monthly.amount_minor,
                    target=0,
                    method=(
                        f"Spending at {charge.merchant} over the {WINDOW_DAYS} days after you "
                        "accept, compared with the monthly equivalent."
                    ),
                ),
            )
        )
    drafts.sort(key=lambda d: (-d.estimated_monthly_minor, d.dedupe_key))
    return drafts[:MAX_RECURRING]


def _overrun(inp: EngineInput) -> list[Draft]:
    drafts: list[Draft] = []
    for budget in inp.budgets:
        limit = budget.limit.amount_minor
        over = [(m, s.amount_minor - limit) for m, s in budget.months if s.amount_minor > limit]
        projected_over = (
            budget.current is not None
            and budget.current.projected is not None
            and budget.current.projected.amount_minor > limit
        )
        if len(budget.months) < 2 or not (len(over) >= 2 or (projected_over and len(over) >= 1)):
            continue
        overshoots = [x for _, x in over]
        average = sum(overshoots) // len(overshoots)
        spends = [s.amount_minor for _, s in budget.months]
        average_spend = sum(spends) // len(spends)
        subject: dict[str, Any] = (
            {"category_id": str(budget.category_id)} if budget.category_id else {"overall": True}
        )
        drafts.append(
            Draft(
                kind="budget_overrun",
                dedupe_key=f"budget:{budget.budget_id}",
                title=f"Bring '{budget.label}' back within its budget",
                summary=(
                    f"'{budget.label}' went over its {budget.limit.format()} "
                    f"budget in {len(over)} of the last {len(budget.months)} months, by about "
                    f"{Money(average, inp.currency).format()} on average."
                ),
                estimated_monthly_minor=average,
                currency=inp.currency,
                payload=_payload(
                    data=[
                        _fact("Budget limit", budget.limit, "monthly", "budgets"),
                        *[
                            _fact(f"Spent in {month}", spent, month, "transactions")
                            for month, spent in budget.months
                        ],
                    ],
                    assumptions=[
                        "Recent months are representative of the months ahead.",
                        "The budget limit is the target you set, not a recommendation.",
                    ],
                    monthly=average,
                    low=min(overshoots),
                    high=max(overshoots),
                    currency=inp.currency,
                    basis="The overshoot in the months where the budget was exceeded.",
                    tradeoffs=[
                        "Spending less here means less of whatever it buys.",
                        "If the limit is unrealistic, raising it is the honest alternative.",
                    ],
                    confidence="high" if len(over) == len(budget.months) else "medium",
                    reasons=[
                        f"Over budget in {len(over)} of {len(budget.months)} recent months.",
                        "Single large purchases can cause an overshoot that does not repeat.",
                    ],
                    metric="overall_spend" if budget.category_id is None else "category_spend",
                    subject=subject,
                    baseline=average_spend,
                    target=limit,
                    method=(
                        f"Spend in the {WINDOW_DAYS} days after you accept, compared with the "
                        "budget limit."
                    ),
                ),
            )
        )
    return drafts


def _unusual(inp: EngineInput) -> list[Draft]:
    drafts: list[Draft] = []
    for item in inp.anomalies.categories:
        if item.category_id is None:
            continue
        name = inp.category_names.get(item.category_id, "a category")
        drafts.append(
            Draft(
                kind="unusual_spend",
                dedupe_key=f"unusual:{item.category_id}:{item.month}",
                title=f"{name} spending is unusually high in {item.month}",
                summary=(
                    f"You have spent {item.spent.format()} on {name} in {item.month}, about "
                    f"{item.ratio}x your usual {item.usual.format()}. If this was a one-off, "
                    "nothing needs to change; if it is the new level, it costs "
                    f"about {item.excess.format()} more each month."
                ),
                estimated_monthly_minor=item.excess.amount_minor,
                currency=inp.currency,
                payload=_payload(
                    data=[
                        _fact(f"Spent in {item.month}", item.spent, item.month, "transactions"),
                        _fact(
                            "Usual month",
                            item.usual,
                            f"median of {item.history_months} earlier months",
                            "transactions",
                        ),
                        _fact("Difference", item.excess, item.month, "calculated"),
                    ],
                    assumptions=[
                        "Your own median is the usual level; spread is measured by MAD.",
                        "A month in progress is compared as it stands so far.",
                    ],
                    monthly=item.excess.amount_minor,
                    low=0,
                    high=item.excess.amount_minor,
                    currency=inp.currency,
                    basis="Only a saving if this level would otherwise continue; a one-off saves "
                    "nothing.",
                    tradeoffs=[
                        "Cutting back may not be possible if this was a planned or necessary cost.",
                    ],
                    confidence="medium",
                    reasons=[
                        f"Based on {item.history_months} earlier months; unusual is not wrong.",
                        "We cannot tell a planned purchase from a mistake.",
                    ],
                    metric="category_spend",
                    subject={"category_id": str(item.category_id)},
                    baseline=item.spent.amount_minor,
                    target=item.usual.amount_minor,
                    method=(
                        f"Spend in this category over the {WINDOW_DAYS} days after you accept, "
                        "compared with the usual month."
                    ),
                ),
            )
        )
    return drafts


def _gap(inp: EngineInput) -> list[Draft]:
    base = inp.baseline
    if base.months < MIN_GAP_MONTHS or base.income.amount_minor <= 0:
        return []
    net = base.net.amount_minor
    if net >= 0:
        return []
    gap = -net
    levers = sorted(
        (
            (cid, m)
            for cid, m in base.expenses_by_category.items()
            if cid is not None and cid not in inp.essential_categories and m.amount_minor > 0
        ),
        key=lambda kv: (-kv[1].amount_minor, str(kv[0])),
    )[:MAX_LEVERS]
    lever_facts = [
        _fact(
            f"Average monthly spend: {inp.category_names.get(cid, 'category')}",
            m,
            f"last {base.months} months",
            "transactions",
        )
        for cid, m in levers
    ]
    return [
        Draft(
            kind="cover_gap",
            dedupe_key="gap",
            title="Spending is higher than income",
            summary=(
                f"Over the last {base.months} months you spent {base.expenses.format()} a month "
                f"on average against {base.income.format()} of income, a gap of "
                f"{Money(gap, inp.currency).format()} a month."
            ),
            estimated_monthly_minor=gap,
            currency=inp.currency,
            payload=_payload(
                data=[
                    _fact(
                        "Average income", base.income, f"last {base.months} months", "transactions"
                    ),
                    _fact(
                        "Average spending",
                        base.expenses,
                        f"last {base.months} months",
                        "transactions",
                    ),
                    _fact(
                        "Average gap",
                        Money(gap, inp.currency),
                        f"last {base.months} months",
                        "calculated",
                    ),
                    *lever_facts,
                ],
                assumptions=[
                    "All of your income is recorded; unrecorded income would shrink the gap.",
                    "Categories not marked essential are the ones that could be reduced.",
                ],
                monthly=gap,
                low=gap // 2,
                high=gap,
                currency=inp.currency,
                basis="The size of the gap to close; it is not a saving you get automatically.",
                tradeoffs=[
                    "Closing the gap means spending less, earning more, or both.",
                    "Cutting too deep in one category tends not to last.",
                ],
                confidence="medium" if base.months >= 6 else "low",
                reasons=[
                    f"Based on {base.months} complete months.",
                    "Missing income records would make the gap look larger than it is.",
                ],
                metric="net",
                subject={"overall": True},
                baseline=net,
                target=0,
                method=(
                    f"Income minus spending over the {WINDOW_DAYS} days after you accept, "
                    "compared with zero."
                ),
            ),
        )
    ]


def generate(inp: EngineInput) -> list[Draft]:
    """All drafts, most valuable first. Incomplete drafts are dropped, never repaired."""
    drafts = _recurring(inp) + _overrun(inp) + _unusual(inp) + _gap(inp)
    complete = [d for d in drafts if not payload_problems(d.payload)]
    complete.sort(key=lambda d: (-d.estimated_monthly_minor, d.kind, d.dedupe_key))
    return complete


def review_date(accepted_on: date) -> date:
    return accepted_on + timedelta(days=WINDOW_DAYS)
