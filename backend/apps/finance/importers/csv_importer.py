"""Strict CSV parsing and per-row validation. Pure: no database, no clock, no network.

Principles:
- Never guess. The date format and amount layout are explicit options; an ambiguous cell
  is rejected with a reason rather than silently interpreted.
- File-level problems (too large, bad encoding, missing columns) raise `CsvFileError`;
  row-level problems become `RowRejection` entries so the owner can fix those rows.
- Amounts use `Money.parse` (exact, no floats). Only thousands separators and accounting
  parentheses are tolerated, because those are unambiguous.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from apps.common.money import CURRENCY_EXPONENTS, Money, MoneyError

from ..domain import (
    MAX_DESCRIPTION_LENGTH,
    MAX_MERCHANT_LENGTH,
    MAX_REFERENCE_LENGTH,
    KindError,
    resolve_kind,
)

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
MIN_DATE = date(2000, 1, 1)
MAX_DETAIL_LENGTH = 120

AMOUNT_SIGNED = "signed"
AMOUNT_DEBIT_CREDIT = "debit_credit"
AMOUNT_MODES = (AMOUNT_SIGNED, AMOUNT_DEBIT_CREDIT)

_THOUSANDS = re.compile(r"-?[0-9]{1,3}(,[0-9]{3})+(\.[0-9]+)?")
_TIME_TOKENS = ("%H", "%I", "%M", "%S")


class CsvFileError(ValueError):
    """The whole file is unusable. `code` is stable and machine-readable."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class _RowError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class ColumnMapping:
    """Header names (matched case-insensitively, whitespace trimmed)."""

    date_column: str = "date"
    description_column: str = "description"
    amount_column: str = "amount"
    debit_column: str = "debit"
    credit_column: str = "credit"
    currency_column: str = "currency"
    reference_column: str = "reference"
    merchant_column: str = "merchant"
    type_column: str = "type"


@dataclass(frozen=True, slots=True)
class CsvOptions:
    account_currency: str
    timezone: ZoneInfo
    today: date  # injected so parsing is deterministic and testable
    date_format: str = "%Y-%m-%d"
    amount_mode: str = AMOUNT_SIGNED
    mapping: ColumnMapping = field(default_factory=ColumnMapping)


@dataclass(frozen=True, slots=True)
class ParsedRow:
    row_number: int
    posted_at: datetime  # UTC
    posted_on: date  # local calendar date in the owner's timezone
    has_time: bool
    amount_minor: int
    currency: str
    kind: str
    description: str
    merchant_name: str
    provider_ref: str


@dataclass(frozen=True, slots=True)
class RowRejection:
    row_number: int
    reason: str
    detail: str


@dataclass(frozen=True, slots=True)
class ParseResult:
    rows: list[ParsedRow]
    rejections: list[RowRejection]
    total_rows: int


def _short(value: str) -> str:
    return value if len(value) <= MAX_DETAIL_LENGTH else value[:MAX_DETAIL_LENGTH] + "..."


def parse_amount_minor(text: str, currency: str) -> int:
    """Parse one amount cell to signed minor units. Raises `_RowError`."""
    raw = text.strip()
    if not raw:
        raise _RowError("missing_amount", "Amount is empty.")
    if raw.startswith("(") and raw.endswith(")"):
        raw = "-" + raw[1:-1].strip()
    elif raw.startswith("+"):
        raw = raw[1:]
    if _THOUSANDS.fullmatch(raw):
        raw = raw.replace(",", "")
    try:
        return Money.parse(raw, currency).amount_minor
    except MoneyError as exc:
        raise _RowError("invalid_amount", _short(f"{text.strip()!r}: {exc}")) from exc


def _signed_amount(record: dict[str, str], options: CsvOptions, currency: str) -> int:
    mapping = options.mapping
    minor = parse_amount_minor(record[mapping.amount_column.casefold()], currency)
    if minor == 0:
        raise _RowError("zero_amount", "Amount must not be zero.")
    return minor


def _debit_credit_amount(record: dict[str, str], options: CsvOptions, currency: str) -> int:
    mapping = options.mapping
    candidates: list[int] = []
    saw_zero = False
    for column, sign in ((mapping.debit_column, -1), (mapping.credit_column, 1)):
        text = record[column.casefold()]
        if not text.strip():
            continue
        minor = parse_amount_minor(text, currency)
        if minor < 0:
            raise _RowError("invalid_amount", f"{column} must not be negative.")
        if minor == 0:  # many banks print 0.00 in the unused column
            saw_zero = True
            continue
        candidates.append(sign * minor)
    if len(candidates) > 1:
        raise _RowError("ambiguous_amount", "Both debit and credit have a value.")
    if not candidates:
        if saw_zero:
            raise _RowError("zero_amount", "Amount must not be zero.")
        raise _RowError("missing_amount", "Neither debit nor credit has a value.")
    return candidates[0]


def _clean_text(value: str, max_length: int, too_long_code: str) -> str:
    cleaned = " ".join(value.split())
    if len(cleaned) > max_length:
        raise _RowError(too_long_code, f"Longer than {max_length} characters.")
    if any(unicodedata.category(ch) == "Cc" for ch in cleaned):
        raise _RowError("invalid_characters", "Contains control characters.")
    return cleaned


def _parse_row(row_number: int, record: dict[str, str], options: CsvOptions) -> ParsedRow:
    mapping = options.mapping
    date_text = record[mapping.date_column.casefold()].strip()
    try:
        naive = datetime.strptime(date_text, options.date_format)
    except ValueError as exc:
        raise _RowError(
            "invalid_date", _short(f"{date_text!r} does not match {options.date_format}")
        ) from exc
    local = naive.replace(tzinfo=options.timezone)
    posted_on = local.date()
    if posted_on > options.today + timedelta(days=1):
        raise _RowError("future_date", f"{posted_on.isoformat()} is in the future.")
    if posted_on < MIN_DATE:
        raise _RowError("date_out_of_range", f"{posted_on.isoformat()} is before 2000-01-01.")

    currency_cell = record.get(mapping.currency_column.casefold(), "").strip().upper()
    currency = currency_cell or options.account_currency
    if currency not in CURRENCY_EXPONENTS:
        raise _RowError("unknown_currency", _short(f"Unsupported currency {currency!r}."))
    if currency != options.account_currency:
        raise _RowError(
            "currency_mismatch", f"Row is {currency}, account is {options.account_currency}."
        )

    if options.amount_mode == AMOUNT_DEBIT_CREDIT:
        amount_minor = _debit_credit_amount(record, options, currency)
    else:
        amount_minor = _signed_amount(record, options, currency)

    try:
        kind = resolve_kind(record.get(mapping.type_column.casefold(), ""), amount_minor)
    except KindError as exc:
        raise _RowError(exc.code, _short(exc.detail)) from exc

    description = _clean_text(
        record[mapping.description_column.casefold()],
        MAX_DESCRIPTION_LENGTH,
        "description_too_long",
    )
    merchant = _clean_text(
        record.get(mapping.merchant_column.casefold(), ""), MAX_MERCHANT_LENGTH, "merchant_too_long"
    )
    reference = _clean_text(
        record.get(mapping.reference_column.casefold(), ""),
        MAX_REFERENCE_LENGTH,
        "reference_too_long",
    )
    return ParsedRow(
        row_number=row_number,
        posted_at=local.astimezone(UTC),
        posted_on=posted_on,
        has_time=any(token in options.date_format for token in _TIME_TOKENS),
        amount_minor=amount_minor,
        currency=currency,
        kind=kind,
        description=description,
        merchant_name=merchant,
        provider_ref=reference,
    )


def _required_columns(options: CsvOptions) -> list[str]:
    mapping = options.mapping
    columns = [mapping.date_column, mapping.description_column]
    if options.amount_mode == AMOUNT_DEBIT_CREDIT:
        columns += [mapping.debit_column, mapping.credit_column]
    else:
        columns.append(mapping.amount_column)
    return columns


def parse_csv(content: bytes, options: CsvOptions) -> ParseResult:
    if options.amount_mode not in AMOUNT_MODES:
        raise CsvFileError("invalid_options", f"amount_mode must be one of {AMOUNT_MODES}.")
    if len(content) > MAX_FILE_BYTES:
        raise CsvFileError("file_too_large", f"File exceeds {MAX_FILE_BYTES // 1024} KiB.")
    if not content.strip():
        raise CsvFileError("empty_file", "The file is empty.")
    if b"\x00" in content:
        raise CsvFileError("invalid_file", "The file contains NUL bytes; it is not a CSV.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvFileError("invalid_encoding", "The file must be UTF-8.") from exc

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header_row = next(reader)
    except (StopIteration, csv.Error) as exc:
        raise CsvFileError("malformed_csv", "Could not read the header row.") from exc
    header = [name.strip().casefold() for name in header_row]
    if len(set(header)) != len(header):
        raise CsvFileError("duplicate_columns", "The header repeats a column name.")
    missing = [c for c in _required_columns(options) if c.casefold() not in header]
    if missing:
        raise CsvFileError("missing_columns", f"Missing required column(s): {', '.join(missing)}.")

    rows: list[ParsedRow] = []
    rejections: list[RowRejection] = []
    total = 0
    try:
        for cells in reader:
            if not any(cell.strip() for cell in cells):
                continue
            total += 1
            if total > MAX_ROWS:
                raise CsvFileError("too_many_rows", f"More than {MAX_ROWS} rows.")
            row_number = reader.line_num
            if len(cells) != len(header):
                rejections.append(
                    RowRejection(
                        row_number,
                        "malformed_row",
                        f"Expected {len(header)} columns, found {len(cells)}.",
                    )
                )
                continue
            try:
                rows.append(_parse_row(row_number, dict(zip(header, cells, strict=True)), options))
            except _RowError as exc:
                rejections.append(RowRejection(row_number, exc.code, exc.detail))
    except csv.Error as exc:
        raise CsvFileError("malformed_csv", _short(str(exc))) from exc
    return ParseResult(rows=rows, rejections=rejections, total_rows=total)
