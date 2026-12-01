import uuid
from datetime import date, timedelta
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from apps.common.money import Money
from apps.finance.calculators.cashflow import (
    AccountInfo,
    Policy,
    TxRecord,
    compute_cashflow,
    savings_rate,
)

START, END = date(2026, 10, 1), date(2026, 10, 31)
BANK, MPESA, SAVINGS = (uuid.UUID(int=i) for i in (1, 2, 3))
GROCERIES, FUEL = uuid.UUID(int=101), uuid.UUID(int=102)
ACCOUNTS = {
    BANK: AccountInfo(BANK, "Bank", "KES"),
    MPESA: AccountInfo(MPESA, "M-Pesa", "KES"),
    SAVINGS: AccountInfo(SAVINGS, "Savings", "KES", include_in_spend=False),
}
SIGN = {"income": 1, "expense": -1, "fee": -1, "refund": 1, "transfer_in": 1, "transfer_out": -1}
DEFAULT_POLICY = Policy()


def tx(
    kind,
    minor,
    *,
    account=BANK,
    day=date(2026, 10, 10),
    category=None,
    currency="KES",
    n=None,
    verified=True,
):
    return TxRecord(
        id=uuid.UUID(int=n if n is not None else uuid.uuid4().int),
        account_id=account,
        posted_on=day,
        amount=Money(SIGN[kind] * abs(minor), currency),
        kind=kind,
        category_id=category,
        verified=verified,
    )


def run(records, policy=DEFAULT_POLICY, accounts=ACCOUNTS):
    return compute_cashflow(
        records, accounts, policy, currency="KES", period_start=START, period_end=END
    )


def example_records():
    return [
        tx("income", 8_500_000, n=1),
        tx("expense", 125_050, category=GROCERIES, n=2),
        tx("expense", 30_000, n=3),
        tx("fee", 3_000, account=MPESA, n=4),
        tx("refund", 20_000, category=GROCERIES, n=5),
        tx("transfer_out", 1_000_000, n=6),
        tx("transfer_in", 1_000_000, account=SAVINGS, n=7),
        tx("expense", 5_000, currency="USD", n=8),
        tx("expense", 99_900, day=date(2026, 9, 30), n=9),
    ]


def test_hand_computed_example():
    flow = run(example_records())
    assert flow.income == Money(8_500_000, "KES")
    assert flow.expenses == Money(158_050 - 20_000, "KES")
    assert flow.net == Money(8_500_000 - 138_050, "KES")
    assert flow.savings_rate == Decimal("0.9838")
    assert flow.expenses_by_category == {
        GROCERIES: Money(105_050, "KES"),
        None: Money(33_000, "KES"),
    }
    assert flow.included_count == 5
    reasons = {e.transaction_id.int: e.reason for e in flow.exclusions}
    assert reasons == {
        6: "transfer_excluded_by_policy",
        7: "account_excluded_from_spend",
        8: "currency_mismatch",
        9: "outside_period",
    }


def test_transfers_count_only_when_the_policy_says_so():
    flow = run(example_records(), Policy(treat_transfers_as_spend=True))
    assert flow.expenses == Money(138_050 + 1_000_000, "KES")
    # the savings-account leg is still excluded because that account is out of spend
    assert {e.transaction_id.int for e in flow.exclusions} == {7, 8, 9}


def test_unknown_account_is_excluded_not_guessed():
    stray = tx("expense", 100, account=uuid.UUID(int=999), n=50)
    flow = run([stray])
    assert flow.included_count == 0
    assert flow.exclusions[0].reason == "unknown_account"


def test_unverified_records_are_counted_but_included():
    flow = run([tx("expense", 100, verified=False), tx("expense", 200)])
    assert flow.unverified_count == 1
    assert flow.expenses == Money(300, "KES")


def test_refunds_larger_than_spending_give_negative_expenses():
    flow = run([tx("expense", 100), tx("refund", 250)])
    assert flow.expenses == Money(-150, "KES")


def test_empty_input_is_all_zero_with_undefined_rate():
    flow = run([])
    assert flow.income.is_zero()
    assert flow.expenses.is_zero()
    assert flow.net.is_zero()
    assert flow.savings_rate is None
    assert flow.included_count == 0


def test_savings_rate_rounding_and_sign():
    assert savings_rate(Money(1, "KES"), Money(3, "KES")) == Decimal("0.3333")
    assert savings_rate(Money(2, "KES"), Money(3, "KES")) == Decimal("0.6667")
    assert savings_rate(Money(-500, "KES"), Money(1000, "KES")) == Decimal("-0.5000")
    assert savings_rate(Money(5, "KES"), Money(0, "KES")) is None
    assert savings_rate(Money(5, "KES"), Money(-1, "KES")) is None


def test_boundary_dates_are_inclusive():
    flow = run([tx("expense", 1, day=START), tx("expense", 1, day=END)])
    assert flow.included_count == 2
    outside = run(
        [
            tx("expense", 1, day=START - timedelta(days=1)),
            tx("expense", 1, day=END + timedelta(days=1)),
        ]
    )
    assert outside.included_count == 0


# ----------------------------------------------------------------------------------------
# Property tests
# ----------------------------------------------------------------------------------------
records_strategy = st.lists(
    st.builds(
        tx,
        kind=st.sampled_from(sorted(SIGN)),
        minor=st.integers(min_value=1, max_value=10**9),
        account=st.sampled_from([BANK, MPESA, SAVINGS]),
        day=st.integers(min_value=0, max_value=40).map(lambda d: START + timedelta(days=d - 3)),
        category=st.sampled_from([None, GROCERIES, FUEL]),
        verified=st.booleans(),
        n=st.integers(min_value=1, max_value=10**6),
    ),
    max_size=40,
    unique_by=lambda r: r.id,
)
policies = st.booleans().map(lambda b: Policy(treat_transfers_as_spend=b))


@settings(max_examples=150)
@given(records_strategy, policies)
def test_net_is_income_minus_expenses(records, policy):
    flow = run(records, policy)
    assert flow.net == flow.income - flow.expenses


@settings(max_examples=150)
@given(records_strategy, policies)
def test_categories_always_sum_to_expenses(records, policy):
    flow = run(records, policy)
    total = sum(m.amount_minor for m in flow.expenses_by_category.values())
    assert total == flow.expenses.amount_minor


@settings(max_examples=150)
@given(records_strategy, policies)
def test_every_record_is_included_or_excluded_exactly_once(records, policy):
    flow = run(records, policy)
    assert flow.included_count + len(flow.exclusions) == len(records)
    assert len({e.transaction_id for e in flow.exclusions}) == len(flow.exclusions)


@settings(max_examples=150)
@given(records_strategy, policies, st.randoms(use_true_random=False))
def test_result_does_not_depend_on_record_order(records, policy, rng):
    shuffled = list(records)
    rng.shuffle(shuffled)
    assert run(records, policy) == run(shuffled, policy)


@settings(max_examples=150)
@given(records_strategy, st.integers(min_value=1, max_value=10**9))
def test_adding_transfers_never_changes_totals_by_default(records, amount):
    base = run(records)
    extra = [tx("transfer_out", amount, n=2_000_001), tx("transfer_in", amount, n=2_000_002)]
    with_transfers = run([*records, *extra])
    assert with_transfers.income == base.income
    assert with_transfers.expenses == base.expenses
    assert with_transfers.net == base.net


@settings(max_examples=150)
@given(records_strategy, policies)
def test_totals_are_additive_over_a_partition(records, policy):
    half = len(records) // 2
    a, b, whole = run(records[:half], policy), run(records[half:], policy), run(records, policy)
    assert a.income + b.income == whole.income
    assert a.expenses + b.expenses == whole.expenses


@settings(max_examples=150)
@given(records_strategy, policies)
def test_savings_rate_is_consistent_with_net_and_income(records, policy):
    flow = run(records, policy)
    if flow.income.amount_minor <= 0:
        assert flow.savings_rate is None
    else:
        assert flow.savings_rate is not None
        error = abs(flow.savings_rate * flow.income.amount_minor - flow.net.amount_minor)
        assert error <= Decimal("0.00005") * flow.income.amount_minor + Decimal("0.0001")


@settings(max_examples=100)
@given(records_strategy)
def test_unverified_count_matches_included_unverified_records(records):
    flow = run(records)
    excluded_ids = {e.transaction_id for e in flow.exclusions}
    expected = sum(1 for r in records if r.id not in excluded_ids and not r.verified)
    assert flow.unverified_count == expected
