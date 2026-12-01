from __future__ import annotations

import copy
import uuid
from datetime import date
from decimal import Decimal

import pytest

from apps.advisor.engine import (
    MAX_RECURRING,
    REQUIRED_KEYS,
    BudgetHistory,
    EngineInput,
    generate,
    payload_problems,
)
from apps.advisor.scenarios import Baseline
from apps.common.money import Money
from apps.finance.calculators.anomalies import detect_anomalies
from apps.finance.calculators.budgets import BudgetStatus
from apps.finance.calculators.recurring import detect_recurring
from tests.advisor_helpers import ACCOUNTS, POLICY, rec

TODAY = date(2026, 11, 20)
FOOD = uuid.UUID("00000000-0000-0000-0000-0000000000f1")
RENT = uuid.UUID("00000000-0000-0000-0000-0000000000f4")
FUN = uuid.UUID("00000000-0000-0000-0000-0000000000f5")
NAMES = {FOOD: "Food", RENT: "Rent", FUN: "Fun"}


def kes(minor: int) -> Money:
    return Money(minor, "KES")


def baseline(*, income=10_000_000, expenses=8_000_000, months=6, cats=None):
    return Baseline(
        "KES",
        months,
        kes(income),
        kes(expenses),
        cats or {FOOD: kes(3_000_000), RENT: kes(5_000_000)},
        kes(0),
        kes(0),
    )


def monthly_rows(merchant, amount, category=None, months=6):
    rows = []
    for i in range(months):
        month = 10 - i
        rows.append(
            rec(
                date(2026 + (month - 1) // 12, (month - 1) % 12 + 1, 5),
                amount,
                merchant=merchant,
                category=category,
            )
        )
    return rows


def build(rows=(), *, base=None, budgets=(), essential=frozenset()):
    rows = list(rows)
    return EngineInput(
        currency="KES",
        as_of=TODAY,
        baseline=base or baseline(),
        recurring=detect_recurring(rows, ACCOUNTS, POLICY, currency="KES", as_of=TODAY),
        anomalies=detect_anomalies(
            rows, ACCOUNTS, POLICY, currency="KES", month_start=date(2026, 11, 1)
        ),
        budgets=tuple(budgets),
        category_names=NAMES,
        essential_categories=essential,
    )


def history(
    label="Food",
    limit=1_000_000,
    spent=(1_200_000, 1_100_000, 900_000),
    category=FOOD,
    current=None,
):
    months = tuple(zip(("2026-08", "2026-09", "2026-10"), (kes(s) for s in spent), strict=True))
    return BudgetHistory(uuid.uuid4(), label, category, kes(limit), months, current)


def test_every_draft_states_data_assumptions_impact_tradeoffs_uncertainty_and_tracking():
    rows = monthly_rows("Netflix", 120_000) + monthly_rows("Gym", 500_000)
    inp = build(rows, budgets=[history()], base=baseline(income=6_000_000, expenses=8_000_000))
    drafts = generate(inp)
    assert {d.kind for d in drafts} == {"review_recurring", "budget_overrun", "cover_gap"}
    for draft in drafts:
        assert payload_problems(draft.payload) == []
        for key in REQUIRED_KEYS:
            assert draft.payload[key], key
        assert draft.payload["impact"]["is_estimate"] is True
        assert (
            draft.payload["impact"]["annual_minor"] == draft.payload["impact"]["monthly_minor"] * 12
        )
        assert draft.payload["tracking"]["method"]
        assert draft.payload["uncertainty"]["reasons"]
        assert draft.title
        assert draft.summary


def test_drafts_are_ordered_by_value_and_deterministic():
    rows = monthly_rows("Netflix", 120_000) + monthly_rows("Gym", 500_000)
    inp = build(rows)
    first = generate(inp)
    assert [d.estimated_monthly_minor for d in first] == sorted(
        (d.estimated_monthly_minor for d in first), reverse=True
    )
    assert generate(inp) == first


def test_recurring_skips_essential_lapsed_and_trivial_charges():
    rows = (
        monthly_rows("Landlord", 5_000_000, category=RENT)
        + monthly_rows("Tiny", 1_000)
        + [rec(date(2026, m, 5), 400_000, merchant="Old gym") for m in (3, 4, 5, 6)]
        + monthly_rows("Netflix", 120_000)
    )
    drafts = generate(build(rows, essential=frozenset({RENT})))
    assert [d.dedupe_key for d in drafts if d.kind == "review_recurring"] == ["recurring:netflix"]
    netflix = next(d for d in drafts if d.dedupe_key == "recurring:netflix")
    assert netflix.payload["impact"]["low_minor"] == 0  # keeping it saves nothing
    assert netflix.payload["impact"]["high_minor"] == 120_000
    assert netflix.payload["tracking"]["target_minor"] == 0


def test_recurring_list_is_capped():
    rows = []
    for i in range(MAX_RECURRING + 3):
        rows += monthly_rows(f"Service {i}", 200_000 + i * 1000)
    kinds = [d.kind for d in generate(build(rows))]
    assert kinds.count("review_recurring") == MAX_RECURRING


def test_budget_overrun_needs_repeat_overshoot():
    drafts = generate(build(budgets=[history()]))
    over = next(d for d in drafts if d.kind == "budget_overrun")
    # Over by 200,000 and 100,000 -> average 150,000; third month was within budget.
    assert over.estimated_monthly_minor == 150_000
    assert over.payload["impact"]["low_minor"] == 100_000
    assert over.payload["impact"]["high_minor"] == 200_000
    assert over.payload["uncertainty"]["confidence"] == "medium"
    assert over.payload["tracking"]["target_minor"] == 1_000_000
    assert over.payload["tracking"]["baseline_minor"] == 1_066_666

    once = history(spent=(1_200_000, 800_000, 900_000))
    assert [d for d in generate(build(budgets=[once])) if d.kind == "budget_overrun"] == []


def test_budget_on_pace_to_exceed_counts_with_one_past_overshoot():
    current = BudgetStatus(
        budget_id=uuid.uuid4(),
        limit=kes(1_000_000),
        spent=kes(600_000),
        remaining=kes(400_000),
        used_share=Decimal("0.6"),
        state="at_risk",
        projected=kes(1_300_000),
        projected_share=Decimal("1.3"),
        days_elapsed=14,
        days_in_month=30,
    )
    once = history(spent=(1_200_000, 800_000, 900_000), current=current)
    assert any(d.kind == "budget_overrun" for d in generate(build(budgets=[once])))


def test_unusual_category_becomes_a_recommendation_only_when_flagged():
    rows = []
    for m in (10, 9, 8, 7, 6, 5):
        rows.append(rec(date(2026, m, 10), 300_000, category=FOOD, merchant="Shop"))
    rows.append(rec(date(2026, 11, 8), 900_000, category=FOOD, merchant="Shop"))
    drafts = generate(build(rows))
    unusual = [d for d in drafts if d.kind == "unusual_spend"]
    assert [d.dedupe_key for d in unusual] == [f"unusual:{FOOD}:2026-11"]
    assert unusual[0].estimated_monthly_minor == 600_000
    assert "one-off" in unusual[0].payload["impact"]["basis"] or "one-off" in unusual[0].summary
    assert all(d.kind != "unusual_spend" for d in generate(build(rows[:-1])))


@pytest.mark.parametrize(
    "base",
    [
        baseline(income=10_000_000, expenses=8_000_000),  # saving money
        baseline(income=0, expenses=8_000_000),  # income not recorded: a data gap, not a deficit
        baseline(income=6_000_000, expenses=8_000_000, months=2),  # too little history
    ],
)
def test_no_gap_recommendation_when_not_justified(base):
    assert [d for d in generate(build(base=base)) if d.kind == "cover_gap"] == []


def test_gap_recommendation_names_non_essential_levers_only():
    base = baseline(
        income=6_000_000,
        expenses=8_000_000,
        cats={FOOD: kes(2_000_000), RENT: kes(5_000_000), FUN: kes(1_000_000)},
    )
    gap = next(
        d
        for d in generate(build(base=base, essential=frozenset({RENT, FOOD})))
        if d.kind == "cover_gap"
    )
    assert gap.estimated_monthly_minor == 2_000_000
    labels = [f["label"] for f in gap.payload["data"]]
    assert any("Fun" in label for label in labels)
    assert not any("Rent" in label for label in labels)
    assert gap.payload["tracking"]["metric"] == "net"
    assert gap.payload["tracking"]["baseline_minor"] == -2_000_000


def test_confidence_is_lower_with_less_history():
    base = baseline(income=6_000_000, expenses=8_000_000, months=3)
    gap = next(d for d in generate(build(base=base)) if d.kind == "cover_gap")
    assert gap.payload["uncertainty"]["confidence"] == "low"


@pytest.fixture
def good_payload():
    rows = monthly_rows("Netflix", 120_000)
    return generate(build(rows))[0].payload


@pytest.mark.parametrize("key", REQUIRED_KEYS)
def test_payload_gate_rejects_each_missing_part(good_payload, key):
    bad = copy.deepcopy(good_payload)
    del bad[key]
    assert payload_problems(bad) == [f"missing {key}"]


@pytest.mark.parametrize("key", ["data", "assumptions", "tradeoffs"])
def test_payload_gate_rejects_empty_lists(good_payload, key):
    bad = copy.deepcopy(good_payload)
    bad[key] = []
    assert payload_problems(bad)


def test_payload_gate_rejects_missing_confidence_reasons_and_tracking_fields(good_payload):
    bad = copy.deepcopy(good_payload)
    bad["uncertainty"] = {"confidence": "certain", "reasons": []}
    del bad["tracking"]["method"]
    del bad["impact"]["basis"]
    problems = payload_problems(bad)
    assert "uncertainty needs a confidence level and reasons" in problems
    assert "tracking.method missing" in problems
    assert "impact.basis missing" in problems


def test_incomplete_drafts_are_dropped_not_repaired(monkeypatch):
    import apps.advisor.engine as engine

    monkeypatch.setattr(engine, "payload_problems", lambda payload: ["broken"])
    assert engine.generate(build(monthly_rows("Netflix", 120_000))) == []
