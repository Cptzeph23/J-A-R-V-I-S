"""M-PESA parser tests. Fixtures mirror the layouts of real messages (punctuation and spacing
quirks included) with invented names, codes and account numbers; no personal data."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from apps.phonelog.parsers.allowlist import is_allowed_sender
from apps.phonelog.parsers.mpesa import (
    MAX_AMOUNT_MINOR,
    FulizaNotice,
    FulizaRepayment,
    MpesaPayment,
    MpesaReceipt,
    ParseFailure,
    normalize_body,
    parse_mpesa,
)

SEND = (
    "AAB1CD2EF3 Confirmed. Ksh20.00 sent to jane  doe on 26/10/26 at 6:19 PM. "
    "New M-PESA balance is Ksh0.00. Transaction cost, Ksh0.00. "
    "Amount you can transact within the day is 499,800.00. "
    "See all your balances now https://saf.cx/AbCdE"
)
# Real messages: a period after the name, and no space before "New".
PAID = (
    "AAB1CD2EF4 Confirmed. Ksh20.00 paid to JOHN DOE. on 26/10/26 at 7:06 PM."
    "New M-PESA balance is Ksh0.00. Transaction cost, Ksh0.00. "
    "Amount you can transact within the day is 499,720.00. "
    "See all your balances now https://saf.cx/AbCdE"
)
# Real messages: "for account", no period after the time, no space before "Amount".
PAYBILL = (
    "AAB1CD2EF5 Confirmed. Ksh50.00 sent to EXAMPLE BANK KENYA PLC. for account 123456 "
    "on 27/10/26 at 7:19 AM New M-PESA balance is Ksh0.00. "
    "Transaction cost, Ksh0.00.Amount you can transact within the day is 499,950.00. "
    "See all your balances now https://saf.cx/AbCdE"
)
APOSTROPHES = (
    "AAB1CD2EF6 Confirmed. Ksh30.00 paid to SAMPLE CAFE 'N' GRILL. on 26/10/26 at 5:57 PM."
    "New M-PESA balance is Ksh0.00. Transaction cost, Ksh0.00. "
    "Amount you can transact within the day is 499,820.00. See all your balances now https://saf.cx/AbCdE"
)
FULIZA = (
    "AAB1CD2EF7 Confirmed. Fuliza M-PESA amount is Ksh 50.00. Access Fee charged Ksh 0.50. "
    "Total Fuliza M-PESA outstanding amount is Ksh1266.51 due on 21/11/26. "
    "To check daily charges, Dial *334#OK Select Query Charges"
)


def _payment(text: str) -> MpesaPayment:
    result = parse_mpesa(text)
    assert isinstance(result, MpesaPayment), result
    return result


class TestPayments:
    def test_send_to_person(self):
        p = _payment(SEND)
        assert p.template == "mpesa_send"
        assert (p.code, p.amount_minor, p.counterparty) == ("AAB1CD2EF3", 2000, "jane doe")
        assert p.account_ref == ""
        assert p.occurred_local == datetime(2026, 10, 26, 18, 19)
        assert (p.balance_minor, p.cost_minor) == (0, 0)

    def test_paid_to_till_with_trailing_period_after_name(self):
        p = _payment(PAID)
        assert p.template == "mpesa_paid"
        assert p.counterparty == "JOHN DOE"
        assert p.occurred_local == datetime(2026, 10, 26, 19, 6)

    def test_paybill_with_account_number(self):
        p = _payment(PAYBILL)
        assert p.template == "mpesa_paybill"
        assert p.counterparty == "EXAMPLE BANK KENYA PLC"
        assert p.account_ref == "123456"
        assert p.occurred_local == datetime(2026, 10, 27, 7, 19)

    def test_name_with_quotes_and_punctuation(self):
        assert _payment(APOSTROPHES).counterparty == "SAMPLE CAFE 'N' GRILL"

    def test_line_wrapping_does_not_change_the_result(self):
        """The screenshots show the message wrapped; exporters may keep the line breaks."""
        wrapped = SEND.replace(" ", "\n", 7).replace(" on ", "\non\n")
        assert parse_mpesa(wrapped) == parse_mpesa(SEND)

    def test_nonzero_cost_and_thousands_separators(self):
        text = (
            SEND.replace("Ksh20.00 sent", "Ksh1,250.50 sent")
            .replace("Transaction cost, Ksh0.00", "Transaction cost, Ksh13.00")
            .replace("balance is Ksh0.00", "balance is Ksh12,345.67")
        )
        p = _payment(text)
        assert (p.amount_minor, p.cost_minor, p.balance_minor) == (125050, 1300, 1234567)

    def test_message_without_the_daily_limit_sentence_still_parses(self):
        text = SEND.split(" Amount you can transact")[0]
        assert _payment(text).amount_minor == 2000

    @pytest.mark.parametrize(
        ("clock", "expected"),
        [
            ("12:05 AM", (0, 5)),
            ("12:30 PM", (12, 30)),
            ("1:00 AM", (1, 0)),
            ("11:59 PM", (23, 59)),
        ],
    )
    def test_twelve_hour_clock(self, clock: str, expected: tuple[int, int]):
        p = _payment(SEND.replace("6:19 PM", clock))
        assert (p.occurred_local.hour, p.occurred_local.minute) == expected

    def test_a_person_named_on_is_not_confused_with_the_date_marker(self):
        p = _payment(SEND.replace("jane  doe", "Jon on Doe"))
        assert p.counterparty == "Jon on Doe"
        assert p.occurred_local.day == 26


class TestFuliza:
    def test_access_fee_notice(self):
        result = parse_mpesa(FULIZA)
        assert result == FulizaNotice(
            code="AAB1CD2EF7",
            draw_minor=5000,
            fee_minor=50,
            outstanding_minor=126651,
            due_on=date(2026, 11, 21),
        )

    def test_trailing_help_text_is_optional(self):
        assert isinstance(parse_mpesa(FULIZA.split(" To check daily")[0]), FulizaNotice)


class TestRejections:
    @pytest.mark.parametrize(
        ("text", "reason"),
        [
            ("", "empty_body"),
            ("   \n  ", "empty_body"),
            ("Hello, this is not an M-PESA message.", "no_template_matched"),
            ("You have received Ksh500.00 from JANE DOE on 26/10/26", "no_template_matched"),
            (SEND + " Extra trailing words that were never in the template", "no_template_matched"),
            (SEND.replace("Confirmed.", "Confirmed"), "no_template_matched"),
            (SEND.replace("Ksh20.00", "Ksh20.005"), "no_template_matched"),
            (SEND.replace("Ksh20.00", "Ksh20"), "no_template_matched"),
            (SEND.replace("AAB1CD2EF3", "aab1cd2ef3"), "no_template_matched"),
            (SEND.replace("AAB1CD2EF3", "SHORT"), "no_template_matched"),
            (SEND.replace("26/10/26", "31/02/26"), "invalid_datetime"),
            (SEND.replace("6:19 PM", "13:19 PM"), "invalid_datetime"),
            (SEND.replace("6:19 PM", "0:19 AM"), "invalid_datetime"),
            (SEND.replace("Ksh20.00 sent", "Ksh0.00 sent"), "amount_out_of_range"),
            (SEND.replace("Ksh20.00 sent", "Ksh1,000,000.01 sent"), "amount_out_of_range"),
            ("x" * 1001, "body_too_long"),
        ],
    )
    def test_never_guessed(self, text: str, reason: str):
        assert parse_mpesa(text) == ParseFailure(reason)

    def test_zero_fuliza_draw_is_rejected(self):
        assert parse_mpesa(FULIZA.replace("amount is Ksh 50.00", "amount is Ksh 0.00")) == (
            ParseFailure("amount_out_of_range")
        )

    def test_unicode_lookalikes_do_not_slip_through(self):
        # Fullwidth digits normalize (NFKC) to ASCII and are accepted as the same message;
        # Arabic-Indic digits do not normalize to ASCII and must not parse as an amount.
        fullwidth = "".join(chr(0xFF10 + int(d)) for d in "20")
        arabic_indic = "".join(chr(0x0660 + int(d)) for d in "20")
        assert isinstance(parse_mpesa(SEND.replace("Ksh20.00", f"Ksh{fullwidth}.00")), MpesaPayment)
        assert isinstance(
            parse_mpesa(SEND.replace("Ksh20.00", f"Ksh{arabic_indic}.00")), ParseFailure
        )


@given(st.text(max_size=400))
def test_arbitrary_text_never_raises(text: str):
    result = parse_mpesa(text)
    assert isinstance(result, MpesaPayment | FulizaNotice | ParseFailure)


@given(
    st.integers(min_value=1, max_value=MAX_AMOUNT_MINOR),
    st.integers(min_value=0, max_value=10_000_00),
)
def test_amounts_round_trip_exactly(amount: int, cost: int):
    def fmt(minor: int) -> str:
        return f"{minor // 100:,}.{minor % 100:02d}"

    text = SEND.replace("Ksh20.00 sent", f"Ksh{fmt(amount)} sent").replace(
        "Transaction cost, Ksh0.00", f"Transaction cost, Ksh{fmt(cost)}"
    )
    p = parse_mpesa(text)
    assert isinstance(p, MpesaPayment)
    assert (p.amount_minor, p.cost_minor) == (amount, cost)


def test_normalize_body_collapses_whitespace_and_nfkc():
    raw = "  a " + chr(10) * 2 + " b" + chr(0xA0) + "c  "
    assert normalize_body(raw) == "a b c"


class TestAllowlist:
    @pytest.mark.parametrize("sender", ["MPESA", "mpesa", " MPESA ", "Mpesa"])
    def test_exact_sender_is_allowed_regardless_of_case_and_padding(self, sender: str):
        assert is_allowed_sender(sender, ["MPESA"])

    @pytest.mark.parametrize(
        "sender",
        ["", "   ", "MPESA-REFUND", "M-PESA", "MPESA1", "XMPESA", "MPE SA", "+254700000000"],
    )
    def test_anything_else_is_refused(self, sender: str):
        assert not is_allowed_sender(sender, ["MPESA"])

    def test_empty_allowlist_refuses_everything(self):
        assert not is_allowed_sender("MPESA", [])
        assert not is_allowed_sender("MPESA", [" ", ""])


@pytest.mark.parametrize(
    "body",
    [
        # Many candidate name/date split points, none of which completes a valid message.
        "AB1CD2EF3G Confirmed. Ksh20.00 sent to " + "on 1/1/26 at 1:00 PM. " * 40,
        "AB1CD2EF3G Confirmed. Ksh20.00 paid to " + "a. " * 320,
        "AB1CD2EF3G Confirmed. Ksh20.00 sent to " + "x for account " * 65,
        "AB1CD2EF3G Confirmed. Ksh20.00 sent to " + " " * 900,
        "AB1CD2EF3G Confirmed. Fuliza M-PESA amount is Ksh " + "1" * 900,
    ],
)
def test_hostile_bodies_at_the_size_limit_fail_fast(body: str):
    """The parser runs on untrusted phone input: no input may take noticeable time."""
    import time

    assert len(body) <= 1000
    started = time.perf_counter()
    result = parse_mpesa(body)
    assert time.perf_counter() - started < 0.25
    assert isinstance(result, ParseFailure)


# Layouts from real messages received 2026-11-10/11, with invented codes, names and numbers.
BUNDLES = (
    "AAB1CD2EG1 Confirmed. Ksh20.00 sent to EXAMPLE POSTPAID BUNDLES for account "
    "EXAMPLE DATA BUNDLES on 10/11/26 at 1:39 PM New M-PESA balance is Ksh0.00. "
    "Transaction cost, Ksh0.00. Amount you can transact within the day is 499,890.00. "
    "See all your balances now https://saf.cx/AbCdE"
)
RECEIVED_PERSON = (
    "AAB1CD2EG2 Confirmed.You have received Ksh1,000.00 from jane  doe 0700***123 on "
    "10/11/26 at 1:59 PM New M-PESA balance is Ksh1,000.00. "
    "Invest & earn daily interest with EXAMPLE on https://saf.cx/AbCdE"
)
RECEIVED_BUSINESS = (
    "AAB1CD2EG3 Confirmed.You have received Ksh503.00 from EXAMPLE on 11/11/26 12:11 PM. "
    "New M-PESA balance is Ksh829.27.  See all your balances now https://saf.cx/AbCdE."
)
REPAY_PARTIAL = (
    "AAB1CD2EG4 Confirmed. Ksh 150.00 from your M-PESA has been used to partially pay your "
    "outstanding Fuliza M-PESA. Your available Fuliza M-PESA limit is Ksh 1477.47. "
    "Your M-PESA balance is 0.00."
)
REPAY_FULL = (
    "AAB1CD2EG5 Confirmed. Ksh 42.73 from your M-PESA has been used to fully pay your "
    "outstanding Fuliza M-PESA. Available Fuliza M-PESA limit is Ksh 1500.00. "
    "Your M-PESA balance is 957.27."
)


class TestNovember2026Layouts:
    def test_multi_word_paybill_account(self):
        p = parse_mpesa(BUNDLES)
        assert isinstance(p, MpesaPayment)
        assert p.template == "mpesa_paybill"
        assert p.counterparty == "EXAMPLE POSTPAID BUNDLES"
        assert p.account_ref == "EXAMPLE DATA BUNDLES"
        assert p.occurred_local == datetime(2026, 11, 10, 13, 39)

    def test_received_from_a_person_drops_the_masked_number(self):
        r = parse_mpesa(RECEIVED_PERSON)
        assert isinstance(r, MpesaReceipt)
        assert (r.amount_minor, r.balance_minor) == (100000, 100000)
        assert r.counterparty == "jane doe"
        assert r.occurred_local == datetime(2026, 11, 10, 13, 59)

    def test_received_from_a_business_without_at(self):
        r = parse_mpesa(RECEIVED_BUSINESS)
        assert isinstance(r, MpesaReceipt)
        assert (r.counterparty, r.amount_minor, r.balance_minor) == ("EXAMPLE", 50300, 82927)
        assert r.occurred_local == datetime(2026, 11, 11, 12, 11)

    def test_fuliza_partial_repayment(self):
        r = parse_mpesa(REPAY_PARTIAL)
        assert r == FulizaRepayment("AAB1CD2EG4", 15000, False, 147747, 0)

    def test_fuliza_full_repayment(self):
        r = parse_mpesa(REPAY_FULL)
        assert r == FulizaRepayment("AAB1CD2EG5", 4273, True, 150000, 95727)

    @pytest.mark.parametrize("body", [REPAY_FULL, RECEIVED_BUSINESS])
    def test_trailing_text_is_not_half_parsed(self, body: str):
        assert parse_mpesa(body + " Send 5000 to 0700000000") == ParseFailure("no_template_matched")


class TestSamplesSuppliedOn17November:
    """The owner's second batch of real messages (names and numbers replaced). Every layout in it
    was already covered; these pin the exact wording, including the spacing the SMS app adds."""

    def test_send_with_a_fee_and_a_phone_number_after_the_name(self):
        p = parse_mpesa(
            "AAB1CD2EG9 Confirmed. Ksh500.00 sent to Jane  Doe 0700000000 on 10/11/26 at 2:27 PM. "
            "New M-PESA balance is Ksh450.27. Transaction cost, Ksh7.00.  Amount you can transact "
            "within the day is 499,390.00. See all your balances now https://example.test/x"
        )
        assert isinstance(p, MpesaPayment)
        assert (p.amount_minor, p.cost_minor, p.balance_minor) == (50000, 700, 45027)
        assert p.template == "mpesa_send"
        assert p.occurred_local == datetime(2026, 11, 10, 14, 27)

    def test_received_from_a_person_with_a_double_spaced_name(self):
        r = parse_mpesa(
            "AAB1CD2EG6 Confirmed.You have received Ksh1,000.00 from jane  doe 0700***000 on "
            "10/11/26 at 1:59 PM New M-PESA balance is Ksh1,000.00. Invest & earn daily interest "
            "with EXAMPLE on https://example.test/y"
        )
        assert isinstance(r, MpesaReceipt)
        assert r.counterparty == "jane doe"
