from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from apps.advisor.scenarios import Adjustment, Baseline, ScenarioError, compute_scenario
from apps.common.money import Money

FOOD = uuid.UUID("00000000-0000-0000-0000-0000000000f1")
RENT = uuid.UUID("00000000-0000-0000-0000-0000000000f4")


def kes(minor: int) -> Money:
    return Money(minor, "KES")


BASE = Baseline(
    currency="KES",
    months=6,
    income=kes(10_000_000),
    expenses=kes(8_000_000),
    expenses_by_category={FOOD: kes(3_000_000), RENT: kes(5_000_000)},
    net_min=kes(1_000_000),
    net_max=kes(3_000_000),
)


def run(*adjustments, horizon=12, baseline=BASE):
    return compute_scenario(baseline, adjustments, horizon_months=horizon)


def test_percent_reduction_hand_computed():
    result = run(Adjustment("reduce_category", category_id=FOOD, percent=Decimal(10)))
    assert result.before.net == kes(2_000_000)
    assert result.after.expenses == kes(7_700_000)
    assert result.after.net == kes(2_300_000)
    assert result.monthly_change == kes(300_000)
    assert result.cumulative_change == kes(3_600_000)
    assert result.before.savings_rate == Decimal("0.2000")
    assert result.after.savings_rate == Decimal("0.2300")


def test_reduction_cannot_exceed_what_is_spent():
    result = run(Adjustment("reduce_category", category_id=FOOD, amount=kes(5_000_000)))
    assert result.monthly_change == kes(3_000_000)
    assert "Capped" in result.effects[0].note
    assert any("capped" in w for w in result.warnings)


def test_reducing_a_category_with_no_spend_changes_nothing():
    other = uuid.uuid4()
    result = run(Adjustment("reduce_category", category_id=other, percent=Decimal(50)))
    assert result.monthly_change == kes(0)
    assert "nothing changes" in result.effects[0].note


def test_combined_adjustments_add_up():
    result = run(
        Adjustment("cancel_recurring", label="Netflix", amount=kes(120_000)),
        Adjustment("change_income", percent=Decimal(-20)),
        Adjustment("add_expense", label="Gym", amount=kes(500_000)),
        horizon=6,
    )
    # +120,000 saved, -2,000,000 income, -500,000 new cost
    assert result.monthly_change == kes(-2_380_000)
    assert result.cumulative_change == kes(-14_280_000)
    assert [e.net_change.amount_minor for e in result.effects] == [120_000, -2_000_000, -500_000]
    assert result.after.income == kes(8_000_000)


def test_income_can_rise_by_a_fixed_amount():
    result = run(Adjustment("change_income", amount=kes(1_500_000)))
    assert result.after.savings_rate == Decimal("0.3043")  # 3.5m / 11.5m


def test_net_range_and_assumptions_are_always_reported():
    result = run(Adjustment("add_expense", amount=kes(1)))
    assert result.net_range == (kes(1_000_000), kes(3_000_000))
    assert any("not a prediction" in a for a in result.assumptions)
    assert result.baseline_months == 6


def test_short_history_warns():
    short = Baseline("KES", 2, kes(100), kes(50), {}, kes(0), kes(0))
    result = run(Adjustment("add_expense", amount=kes(1)), baseline=short)
    assert any("complete month" in w for w in result.warnings)


def test_no_income_gives_no_savings_rate_and_a_warning():
    empty = Baseline("KES", 3, kes(0), kes(50), {}, kes(-50), kes(-50))
    result = run(Adjustment("add_expense", amount=kes(1)), baseline=empty)
    assert result.before.savings_rate is None
    assert any("No income" in w for w in result.warnings)


@pytest.mark.parametrize(
    ("adjustments", "horizon", "code"),
    [
        ((), 12, "no_adjustments"),
        ((Adjustment("add_expense", amount=kes(1)),), 0, "invalid_horizon"),
        ((Adjustment("add_expense", amount=kes(1)),), 61, "invalid_horizon"),
        ((Adjustment("nonsense", amount=kes(1)),), 12, "unknown_adjustment"),
        ((Adjustment("reduce_category", category_id=FOOD),), 12, "percent_or_amount"),
        (
            (Adjustment("reduce_category", category_id=FOOD, percent=Decimal(5), amount=kes(1)),),
            12,
            "percent_or_amount",
        ),
        ((Adjustment("add_expense", amount=Money(1, "USD")),), 12, "currency_mismatch"),
        ((Adjustment("add_expense", amount=kes(0)),), 12, "invalid_amount"),
        ((Adjustment("cancel_recurring"),), 12, "invalid_amount"),
        (
            (Adjustment("reduce_category", category_id=FOOD, percent=Decimal(-5)),),
            12,
            "invalid_amount",
        ),
        ((Adjustment("change_income", percent=Decimal(5000)),), 12, "invalid_percent"),
    ],
)
def test_invalid_scenarios_are_refused_with_a_code(adjustments, horizon, code):
    with pytest.raises(ScenarioError) as info:
        compute_scenario(BASE, adjustments, horizon_months=horizon)
    assert info.value.code == code
