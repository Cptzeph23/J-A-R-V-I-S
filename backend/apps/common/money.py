"""Exact monetary arithmetic on integer minor units. No floats, ever."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

# Minor-unit exponents (ISO 4217). Verify an exponent against the ISO 4217 list
# before adding a currency here.
CURRENCY_EXPONENTS: dict[str, int] = {
    "KES": 2,
    "USD": 2,
    "EUR": 2,
    "GBP": 2,
    "TZS": 2,
    "UGX": 0,
    "JPY": 0,
}

INT64_MAX = 2**63 - 1
INT64_MIN = -(2**63)

# ASCII digits only: `\d` would also accept other scripts' digits (e.g. Arabic-Indic).
_PLAIN_DECIMAL = re.compile(r"-?[0-9]+(\.[0-9]+)?")


class MoneyError(ValueError):
    """Base class for money errors."""


class CurrencyMismatchError(MoneyError):
    """Raised when combining or comparing amounts of different currencies."""


class UnknownCurrencyError(MoneyError):
    """Raised for a currency code with no registered exponent."""


def exponent_for(currency: str) -> int:
    try:
        return CURRENCY_EXPONENTS[currency]
    except KeyError as exc:
        raise UnknownCurrencyError(f"Unsupported currency: {currency!r}") from exc


@dataclass(frozen=True, slots=True)
class Money:
    """An amount in the minor unit of a currency (for example cents; KES 12.50 is 1250)."""

    amount_minor: int
    currency: str

    def __post_init__(self) -> None:
        if isinstance(self.amount_minor, bool) or not isinstance(self.amount_minor, int):
            raise MoneyError("amount_minor must be an int (floats and bools are rejected).")
        if not INT64_MIN <= self.amount_minor <= INT64_MAX:
            raise MoneyError("amount_minor is outside the signed 64-bit range.")
        exponent_for(self.currency)

    # --- construction -------------------------------------------------------
    @classmethod
    def zero(cls, currency: str) -> Money:
        return cls(0, currency)

    @classmethod
    def from_decimal(cls, value: Decimal, currency: str, rounding: str = ROUND_HALF_EVEN) -> Money:
        if not isinstance(value, Decimal):
            raise MoneyError("from_decimal requires a Decimal (floats are rejected).")
        exponent = exponent_for(currency)
        minor = (value.scaleb(exponent)).quantize(Decimal(1), rounding=rounding)
        return cls(int(minor), currency)

    @classmethod
    def parse(cls, text: str, currency: str) -> Money:
        """Parse a plain decimal string such as '1250.50'.

        Strict: no thousands separators, no currency symbols, and no more fractional
        digits than the currency allows, so nothing is ever rounded silently.
        """
        if not isinstance(text, str):
            raise MoneyError("parse requires a string.")
        cleaned = text.strip()
        if not _PLAIN_DECIMAL.fullmatch(cleaned):
            raise MoneyError(f"Not a plain decimal amount: {text!r}")
        exponent = exponent_for(currency)
        fraction = cleaned.split(".", 1)[1] if "." in cleaned else ""
        if len(fraction) > exponent:
            raise MoneyError(f"{currency} allows at most {exponent} fractional digits: {text!r}")
        return cls(int(Decimal(cleaned).scaleb(exponent)), currency)

    @classmethod
    def sum(cls, items: Iterable[Money], currency: str) -> Money:
        total = cls.zero(currency)
        for item in items:
            total = total + item
        return total

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Money:
        return cls(data["amount_minor"], data["currency"])

    # --- conversion ---------------------------------------------------------
    def to_decimal(self) -> Decimal:
        return Decimal(self.amount_minor).scaleb(-exponent_for(self.currency))

    def to_dict(self) -> dict[str, Any]:
        return {"amount_minor": self.amount_minor, "currency": self.currency}

    def format(self) -> str:
        exponent = exponent_for(self.currency)
        major = abs(self.to_decimal())
        sign = "-" if self.amount_minor < 0 else ""
        return f"{sign}{self.currency} {major:,.{exponent}f}"

    # --- arithmetic ---------------------------------------------------------
    def _require_same(self, other: Money) -> None:
        if not isinstance(other, Money):
            raise TypeError("Operand must be Money.")
        if other.currency != self.currency:
            raise CurrencyMismatchError(f"{self.currency} vs {other.currency}")

    def __add__(self, other: Money) -> Money:
        self._require_same(other)
        return Money(self.amount_minor + other.amount_minor, self.currency)

    def __sub__(self, other: Money) -> Money:
        self._require_same(other)
        return Money(self.amount_minor - other.amount_minor, self.currency)

    def __neg__(self) -> Money:
        return Money(-self.amount_minor, self.currency)

    def __abs__(self) -> Money:
        return Money(abs(self.amount_minor), self.currency)

    def multiply(self, factor: Decimal | int, rounding: str = ROUND_HALF_EVEN) -> Money:
        if isinstance(factor, bool) or not isinstance(factor, Decimal | int):
            raise MoneyError("factor must be a Decimal or int (floats are rejected).")
        scaled = Decimal(self.amount_minor) * Decimal(factor)
        return Money(int(scaled.quantize(Decimal(1), rounding=rounding)), self.currency)

    def allocate(self, ratios: Sequence[int]) -> list[Money]:
        """Split into len(ratios) parts proportional to ratios; the parts sum exactly to self.

        Uses largest-remainder allocation so no minor unit is created or lost.
        """
        if not ratios or any(
            isinstance(r, bool) or not isinstance(r, int) or r < 0 for r in ratios
        ):
            raise MoneyError("ratios must be a non-empty sequence of non-negative ints.")
        total_ratio = sum(ratios)
        if total_ratio == 0:
            raise MoneyError("At least one ratio must be positive.")
        sign = -1 if self.amount_minor < 0 else 1
        amount = abs(self.amount_minor)
        shares = [amount * r // total_ratio for r in ratios]
        remainders = [amount * r % total_ratio for r in ratios]
        leftover = amount - sum(shares)
        order = sorted(range(len(ratios)), key=lambda i: (-remainders[i], i))
        for i in order[:leftover]:
            shares[i] += 1
        return [Money(sign * share, self.currency) for share in shares]

    # --- comparison ---------------------------------------------------------
    def __lt__(self, other: Money) -> bool:
        self._require_same(other)
        return self.amount_minor < other.amount_minor

    def __le__(self, other: Money) -> bool:
        self._require_same(other)
        return self.amount_minor <= other.amount_minor

    def __gt__(self, other: Money) -> bool:
        self._require_same(other)
        return self.amount_minor > other.amount_minor

    def __ge__(self, other: Money) -> bool:
        self._require_same(other)
        return self.amount_minor >= other.amount_minor

    def is_zero(self) -> bool:
        return self.amount_minor == 0

    def is_negative(self) -> bool:
        return self.amount_minor < 0
