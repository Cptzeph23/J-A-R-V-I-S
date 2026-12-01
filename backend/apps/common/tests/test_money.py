from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from apps.common.money import (
    INT64_MAX,
    CurrencyMismatchError,
    Money,
    MoneyError,
    UnknownCurrencyError,
)

KES = "KES"
amounts = st.integers(min_value=-(10**12), max_value=10**12)


class TestConstruction:
    @pytest.mark.parametrize("bad", [1.5, True, False, "100", None, Decimal("1")])
    def test_rejects_non_int(self, bad):
        with pytest.raises(MoneyError):
            Money(bad, KES)

    def test_rejects_int64_overflow(self):
        with pytest.raises(MoneyError):
            Money(2**63, KES)
        with pytest.raises(MoneyError):
            Money(-(2**63) - 1, KES)

    def test_rejects_unknown_currency(self):
        with pytest.raises(UnknownCurrencyError):
            Money(1, "XXX")

    def test_is_immutable(self):
        money = Money(1, KES)
        with pytest.raises((FrozenInstanceError, AttributeError)):
            money.amount_minor = 2  # type: ignore[misc]

    def test_equality_hash_and_ordering(self):
        assert Money(1, KES) == Money(1, KES)
        assert Money(1, KES) != Money(1, "USD")
        assert len({Money(1, KES), Money(1, KES)}) == 1
        assert sorted([Money(3, KES), Money(1, KES), Money(2, KES)]) == [
            Money(1, KES),
            Money(2, KES),
            Money(3, KES),
        ]


class TestArithmetic:
    def test_add_sub_neg_abs(self):
        assert Money(100, KES) + Money(50, KES) == Money(150, KES)
        assert Money(100, KES) - Money(150, KES) == Money(-50, KES)
        assert -Money(5, KES) == Money(-5, KES)
        assert abs(Money(-5, KES)) == Money(5, KES)

    def test_currency_mismatch(self):
        with pytest.raises(CurrencyMismatchError):
            Money(1, KES) + Money(1, "USD")
        with pytest.raises(CurrencyMismatchError):
            Money(1, KES) < Money(1, "USD")  # noqa: B015

    def test_comparison_operators(self):
        one, two = Money(1, KES), Money(2, KES)
        assert one < two
        assert one <= two
        assert one <= Money(1, KES)
        assert two > one
        assert two >= one
        assert two >= Money(2, KES)
        assert not one > two

    def test_predicates(self):
        assert Money.zero(KES).is_zero()
        assert not Money(1, KES).is_zero()
        assert Money(-1, KES).is_negative()
        assert not Money(1, KES).is_negative()

    def test_rejects_non_money_operand(self):
        with pytest.raises(TypeError):
            Money(1, KES) + 1  # type: ignore[operator]

    def test_overflow_on_add(self):
        with pytest.raises(MoneyError):
            Money(INT64_MAX, KES) + Money(1, KES)

    def test_sum(self):
        assert Money.sum([], KES) == Money.zero(KES)
        assert Money.sum([Money(1, KES), Money(2, KES)], KES) == Money(3, KES)
        with pytest.raises(CurrencyMismatchError):
            Money.sum([Money(1, "USD")], KES)

    def test_multiply(self):
        assert Money(1000, KES).multiply(Decimal("0.16")) == Money(160, KES)
        assert Money(1050, KES).multiply(Decimal("0.005")) == Money(5, KES)
        assert Money(10, KES).multiply(3) == Money(30, KES)

    @pytest.mark.parametrize("bad", [1.5, True])
    def test_multiply_rejects_float_and_bool(self, bad):
        with pytest.raises(MoneyError):
            Money(10, KES).multiply(bad)

    def test_allocate(self):
        assert Money(100, KES).allocate([1, 1, 1]) == [
            Money(34, KES),
            Money(33, KES),
            Money(33, KES),
        ]
        assert Money(-100, KES).allocate([1, 1, 1]) == [
            Money(-34, KES),
            Money(-33, KES),
            Money(-33, KES),
        ]
        assert Money(10, KES).allocate([0, 1]) == [Money(0, KES), Money(10, KES)]

    @pytest.mark.parametrize("ratios", [[], [0, 0], [-1, 2], [True, 1], [1.5, 1]])
    def test_allocate_rejects_bad_ratios(self, ratios):
        with pytest.raises(MoneyError):
            Money(10, KES).allocate(ratios)


class TestConversion:
    def test_parse(self):
        assert Money.parse("1250.5", KES) == Money(125050, KES)
        assert Money.parse("-0.05", KES) == Money(-5, KES)
        assert Money.parse(" 12.00 ", KES) == Money(1200, KES)
        assert Money.parse("100", "UGX") == Money(100, "UGX")

    @pytest.mark.parametrize(
        "text", ["1,250", "KES 5", "1.234", "1.", ".5", "", "abc", "1e3", "+5"]
    )
    def test_parse_rejects(self, text):
        with pytest.raises(MoneyError):
            Money.parse(text, KES)

    def test_parse_zero_decimal_currency_rejects_fraction(self):
        with pytest.raises(MoneyError):
            Money.parse("100.5", "UGX")

    def test_parse_requires_str(self):
        with pytest.raises(MoneyError):
            Money.parse(12.5, KES)  # type: ignore[arg-type]

    def test_from_decimal_rounds_half_even(self):
        assert Money.from_decimal(Decimal("0.125"), KES) == Money(12, KES)
        assert Money.from_decimal(Decimal("0.135"), KES) == Money(14, KES)

    def test_from_decimal_rejects_float(self):
        with pytest.raises(MoneyError):
            Money.from_decimal(1.5, KES)  # type: ignore[arg-type]

    def test_format(self):
        assert Money(-125050, KES).format() == "-KES 1,250.50"
        assert Money(1500, "UGX").format() == "UGX 1,500"
        assert Money(5, KES).format() == "KES 0.05"

    def test_dict_roundtrip(self):
        money = Money(12345, KES)
        assert Money.from_dict(money.to_dict()) == money


class TestProperties:
    @given(a=amounts, b=amounts)
    def test_add_then_sub_is_identity(self, a, b):
        assert (Money(a, KES) + Money(b, KES)) - Money(b, KES) == Money(a, KES)

    @given(
        amount=amounts,
        ratios=st.lists(st.integers(0, 100), min_size=1, max_size=10).filter(lambda r: sum(r) > 0),
    )
    def test_allocate_is_exact_and_fair(self, amount, ratios):
        parts = Money(amount, KES).allocate(ratios)
        assert sum(p.amount_minor for p in parts) == amount
        total = sum(ratios)
        for part, ratio in zip(parts, ratios, strict=True):
            assert abs(part.amount_minor * total - amount * ratio) < total

    @given(amount=amounts)
    def test_decimal_and_string_roundtrip(self, amount):
        money = Money(amount, KES)
        assert Money.from_decimal(money.to_decimal(), KES) == money
        assert Money.parse(format(money.to_decimal(), "f"), KES) == money


@pytest.mark.parametrize(
    "text",
    [
        "\u0661\u0662\u0663",
        "\uff11\uff12\uff13",
        "12\uff13",
        "\u0967\u0968\u0969.\u096b\u0966",
        "1 2",
    ],
)
def test_parse_rejects_non_ascii_digits_and_stray_whitespace(text):
    with pytest.raises(MoneyError):
        Money.parse(text, "KES")
