"""Parser for M-PESA confirmation SMS. Pure: no database, no clock, no logging of bodies.

Only templates observed in real messages are accepted (docs/phonelog fixtures). Anything else
is reported as `no_template_matched` and counted; it is never guessed at. Matching is anchored
(`fullmatch`) so extra or reordered text cannot be half-parsed into a wrong amount.

Templates:
- mpesa_send     "<CODE> Confirmed. Ksh20.00 sent to NAME on 26/10/26 at 6:19 PM. New M-PESA
                  balance is Ksh0.00. Transaction cost, Ksh0.00. Amount you can transact ..."
- mpesa_paid     same, with "paid to NAME." (till or business)
- mpesa_paybill  "sent to NAME. for account 393353 on ..." (paybill with an account number)
- mpesa_received "<CODE> Confirmed.You have received Ksh1,000.00 from NAME 0792***832 on
                  10/11/26 at 1:59 PM New M-PESA balance is Ksh1,000.00. <promo or link>"
                  (a business sender prints the time without "at"; the masked number is dropped)
- fuliza_repay   "<CODE> Confirmed. Ksh 150.00 from your M-PESA has been used to partially|fully
                  pay your outstanding Fuliza M-PESA. ... limit is Ksh 1477.47. Your M-PESA
                  balance is 0.00."
- fuliza         "<CODE> Confirmed. Fuliza M-PESA amount is Ksh 50.00. Access Fee charged
                  Ksh 0.50. Total Fuliza M-PESA outstanding amount is Ksh1266.51 due on ..."

A Fuliza notice shares its code with the payment it funded. The draw itself is financing, not
spending (the payment message already records the outflow), so only its access fee is an
expense. Callers must therefore treat the two messages as different records.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime

MAX_AMOUNT_MINOR = 100_000_000  # KES 1,000,000, above any real M-PESA transaction
MAX_BODY_CHARS = 1000

_AMT = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\.[0-9]{2}"
_CODE = r"(?P<code>[A-Z0-9]{10})"
_DATE = r"(?P<day>[0-9]{1,2})/(?P<month>[0-9]{1,2})/(?P<year>[0-9]{2})"

_PAYMENT = re.compile(
    rf"{_CODE} Confirmed\.\s*"
    rf"Ksh\s?(?P<amount>{_AMT}) (?P<verb>sent to|paid to) (?P<name>.+?)\.?"
    rf"(?: for account (?P<account>.+?))? on {_DATE} at "
    rf"(?P<hour>[0-9]{{1,2}}):(?P<minute>[0-9]{{2}}) (?P<ampm>AM|PM)\.?\s*"
    rf"New M-PESA balance is Ksh\s?(?P<balance>{_AMT})\.\s*"
    rf"Transaction cost, Ksh\s?(?P<cost>{_AMT})\."
    rf"(?:\s*Amount you can transact within the day is (?P<limit>{_AMT})\.)?"
    rf"(?:\s*See all your balances now(?:\s*https?://[^\s]+)?)?",
    re.ASCII,
)

_FULIZA = re.compile(
    rf"{_CODE} Confirmed\.\s*"
    rf"Fuliza M-PESA amount is Ksh\s?(?P<draw>{_AMT})\.\s*"
    rf"Access Fee charged Ksh\s?(?P<fee>{_AMT})\.\s*"
    rf"Total Fuliza M-PESA outstanding amount is Ksh\s?(?P<outstanding>{_AMT}) "
    rf"due on {_DATE}\."
    rf"(?:\s*To check daily charges, Dial \*334#OK Select Query Charges\.?)?",
    re.ASCII,
)

_RECEIVED = re.compile(
    rf"{_CODE} Confirmed\.\s*"
    rf"You have received Ksh\s?(?P<amount>{_AMT}) from (?P<name>.+?)"
    rf"(?: (?P<phone>[0-9*]{{9,13}}))? on {_DATE}(?: at)? "
    rf"(?P<hour>[0-9]{{1,2}}):(?P<minute>[0-9]{{2}}) (?P<ampm>AM|PM)\.?\s*"
    rf"New M-PESA balance is Ksh\s?(?P<balance>{_AMT})\."
    rf"(?:\s*(?:Invest & earn daily interest with [A-Za-z0-9 ]{{1,30}} on"
    rf"|See all your balances now)"
    rf"\s*https?://[^\s]+)?",
    re.ASCII,
)

_FULIZA_REPAY = re.compile(
    rf"{_CODE} Confirmed\.\s*"
    rf"Ksh\s?(?P<amount>{_AMT}) from your M-PESA has been used to "
    rf"(?P<how>partially|fully) pay your outstanding Fuliza M-PESA\.\s*"
    rf"(?:Your available|Available) Fuliza M-PESA limit is Ksh\s?(?P<limit>{_AMT})\.\s*"
    rf"Your M-PESA balance is (?:Ksh\s?)?(?P<balance>{_AMT})\.",
    re.ASCII,
)


@dataclass(frozen=True, slots=True)
class MpesaReceipt:
    code: str
    amount_minor: int
    counterparty: str  # the sender's name; a masked phone number is never kept
    occurred_local: datetime
    balance_minor: int


@dataclass(frozen=True, slots=True)
class FulizaRepayment:
    code: str
    amount_minor: int
    fully_settled: bool
    available_limit_minor: int
    balance_minor: int


@dataclass(frozen=True, slots=True)
class MpesaPayment:
    template: str  # mpesa_send | mpesa_paid | mpesa_paybill
    code: str
    amount_minor: int
    counterparty: str
    account_ref: str  # empty unless a paybill account number was present
    occurred_local: datetime  # naive wall-clock time as printed in the SMS (owner's zone)
    balance_minor: int
    cost_minor: int


@dataclass(frozen=True, slots=True)
class FulizaNotice:
    code: str
    draw_minor: int
    fee_minor: int
    outstanding_minor: int
    due_on: date


@dataclass(frozen=True, slots=True)
class ParseFailure:
    reason: str


ParseResult = MpesaPayment | FulizaNotice | MpesaReceipt | FulizaRepayment | ParseFailure


def normalize_body(body: str) -> str:
    """NFKC and single-spaced. Names in real messages carry double spaces and the app that
    exported the text may have wrapped lines, so whitespace carries no meaning."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", body)).strip()


def _minor(text: str) -> int:
    whole, cents = text.replace(",", "").split(".")
    return int(whole) * 100 + int(cents)


def _local_date(day: str, month: str, year: str) -> date:
    return date(2000 + int(year), int(month), int(day))


def parse_mpesa(body: str) -> ParseResult:
    if len(body) > MAX_BODY_CHARS:
        return ParseFailure("body_too_long")
    text = normalize_body(body)
    if not text:
        return ParseFailure("empty_body")

    payment = _PAYMENT.fullmatch(text)
    if payment is not None:
        return _payment(payment)
    fuliza = _FULIZA.fullmatch(text)
    if fuliza is not None:
        return _fuliza(fuliza)
    received = _RECEIVED.fullmatch(text)
    if received is not None:
        return _receipt(received)
    repay = _FULIZA_REPAY.fullmatch(text)
    if repay is not None:
        return _fuliza_repayment(repay)
    return ParseFailure("no_template_matched")


def _occurred(m: re.Match[str]) -> datetime | None:
    hour = int(m["hour"])
    if not 1 <= hour <= 12:
        return None
    hour24 = hour % 12 + (12 if m["ampm"] == "PM" else 0)
    try:
        return datetime.combine(
            _local_date(m["day"], m["month"], m["year"]),
            datetime.min.time().replace(hour=hour24, minute=int(m["minute"])),
        )
    except ValueError:
        return None


def _receipt(m: re.Match[str]) -> ParseResult:
    amount = _minor(m["amount"])
    if not 0 < amount <= MAX_AMOUNT_MINOR:
        return ParseFailure("amount_out_of_range")
    occurred = _occurred(m)
    if occurred is None:
        return ParseFailure("invalid_datetime")
    name = m["name"].strip()
    if not name:
        return ParseFailure("no_template_matched")
    return MpesaReceipt(
        code=m["code"],
        amount_minor=amount,
        counterparty=name,
        occurred_local=occurred,
        balance_minor=_minor(m["balance"]),
    )


def _fuliza_repayment(m: re.Match[str]) -> ParseResult:
    amount = _minor(m["amount"])
    if not 0 < amount <= MAX_AMOUNT_MINOR:
        return ParseFailure("amount_out_of_range")
    return FulizaRepayment(
        code=m["code"],
        amount_minor=amount,
        fully_settled=m["how"] == "fully",
        available_limit_minor=_minor(m["limit"]),
        balance_minor=_minor(m["balance"]),
    )


def _payment(m: re.Match[str]) -> ParseResult:
    amount = _minor(m["amount"])
    if not 0 < amount <= MAX_AMOUNT_MINOR:
        return ParseFailure("amount_out_of_range")
    occurred = _occurred(m)
    if occurred is None:
        return ParseFailure("invalid_datetime")
    name = m["name"].strip()
    if not name:
        return ParseFailure("no_template_matched")
    account = m["account"] or ""
    if m["verb"] == "paid to":
        template = "mpesa_paid"
    else:
        template = "mpesa_paybill" if account else "mpesa_send"
    return MpesaPayment(
        template=template,
        code=m["code"],
        amount_minor=amount,
        counterparty=name,
        account_ref=account,
        occurred_local=occurred,
        balance_minor=_minor(m["balance"]),
        cost_minor=_minor(m["cost"]),
    )


def _fuliza(m: re.Match[str]) -> ParseResult:
    draw = _minor(m["draw"])
    if not 0 < draw <= MAX_AMOUNT_MINOR:
        return ParseFailure("amount_out_of_range")
    try:
        due = _local_date(m["day"], m["month"], m["year"])
    except ValueError:
        return ParseFailure("invalid_datetime")
    return FulizaNotice(
        code=m["code"],
        draw_minor=draw,
        fee_minor=_minor(m["fee"]),
        outstanding_minor=_minor(m["outstanding"]),
        due_on=due,
    )
