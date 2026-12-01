"""Finance tools. Reads are free; the single write pauses for approval.

None of these moves money: v1 has no such tool by design (threat T05).
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from pydantic import Field
from rest_framework.exceptions import ValidationError

from apps.common.money import Money
from apps.finance.models import Category, Transaction
from apps.finance.reports import InvalidMonthError
from apps.finance.selectors.transactions import list_transactions
from apps.finance.services import reporting
from apps.finance.services import transactions as tx_service

from ..services.executor import ToolError
from ..untrusted import sanitize_display
from .base import PERM_FINANCE_READ, PERM_FINANCE_WRITE, Tool, ToolContext, ToolInput

MAX_LIST = 50


class MonthlyReportInput(ToolInput):
    month: str = Field(description="Calendar month as YYYY-MM, e.g. 2026-10")
    currency: str | None = Field(default=None, description="ISO code; defaults to the owner's")


def _monthly_report(ctx: ToolContext, args: MonthlyReportInput) -> dict[str, Any]:
    try:
        return reporting.monthly_report(
            ctx.owner, month=args.month, currency=(args.currency or "").upper() or None
        )
    except InvalidMonthError as exc:
        raise ToolError("invalid_month", str(exc)) from exc


class ListTransactionsInput(ToolInput):
    date_from: date | None = Field(default=None, description="First day, YYYY-MM-DD, inclusive")
    date_to: date | None = Field(default=None, description="Last day, YYYY-MM-DD, inclusive")
    account_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    uncategorized: bool = False
    limit: int = Field(default=20, ge=1, le=MAX_LIST)


def _list_transactions(ctx: ToolContext, args: ListTransactionsInput) -> dict[str, Any]:
    queryset = list_transactions(
        ctx.owner,
        account_id=args.account_id,
        category_id=args.category_id,
        date_from=args.date_from,
        date_to=args.date_to,
        uncategorized=args.uncategorized,
    ).order_by("-posted_at", "-id")
    rows = list(queryset[: args.limit + 1])
    return {
        "transactions": [
            {
                "id": str(t.pk),
                "posted_on": t.posted_on.isoformat(),
                "amount": Money(t.amount_minor, t.currency).to_dict(),
                "kind": t.kind,
                "description": t.description,
                "merchant": t.merchant.name if t.merchant else None,
                "category_id": str(t.category_id) if t.category_id else None,
                "verification": t.verification,
            }
            for t in rows[: args.limit]
        ],
        "has_more": len(rows) > args.limit,
    }


class NoInput(ToolInput):
    pass


def _list_categories(ctx: ToolContext, args: NoInput) -> dict[str, Any]:
    rows = Category.objects.for_owner(ctx.owner).order_by("name", "id")
    return {
        "categories": [
            {
                "id": str(c.pk),
                "name": c.name,
                "parent_id": str(c.parent_id) if c.parent_id else None,
                "essential": c.essential,
            }
            for c in rows
        ]
    }


class SetCategoryInput(ToolInput):
    transaction_id: uuid.UUID
    category_id: uuid.UUID | None = Field(
        description="Category to assign, or null to remove the category"
    )


def _find(ctx: ToolContext, args: SetCategoryInput) -> Transaction:
    found = Transaction.objects.live_for_owner(ctx.owner).filter(pk=args.transaction_id).first()
    if found is None:
        raise ToolError("not_found", "No such transaction.")
    return found


def _describe_set_category(ctx: ToolContext, args: SetCategoryInput) -> str:
    try:
        tx = _find(ctx, args)
    except ToolError:
        return "Change the category of a transaction that could not be found."
    label = sanitize_display(tx.description or (tx.merchant.name if tx.merchant else ""), 60)
    amount = Money(tx.amount_minor, tx.currency).format()
    target = "no category"
    if args.category_id is not None:
        category = Category.objects.for_owner(ctx.owner).filter(pk=args.category_id).first()
        target = (
            f"category '{sanitize_display(category.name, 60)}'"
            if category
            else "an unknown category"
        )
    return f"Set {target} on '{label}' ({amount}, {tx.posted_on.isoformat()})"


def _set_category(ctx: ToolContext, args: SetCategoryInput) -> dict[str, Any]:
    tx = _find(ctx, args)
    previous = str(tx.category_id) if tx.category_id else None
    try:
        tx_service.update_transaction(ctx.owner, tx, category_id=args.category_id)
    except ValidationError as exc:
        raise ToolError("invalid_category", "That category does not exist.") from exc
    return {
        "transaction_id": str(tx.pk),
        "category_id": str(args.category_id) if args.category_id else None,
        "previous_category_id": previous,
    }


TOOLS: list[Tool] = [
    Tool(
        name="finance_get_monthly_report",
        description=(
            "Monthly cash-flow report: income, expenses, net, savings rate, spending by "
            "category, exclusions with reasons, assumptions and data-quality warnings."
        ),
        input_model=MonthlyReportInput,
        handler=_monthly_report,
        permission=PERM_FINANCE_READ,
    ),
    Tool(
        name="finance_list_transactions",
        description="List recent transactions, newest first, with optional filters (max 50).",
        input_model=ListTransactionsInput,
        handler=_list_transactions,
        permission=PERM_FINANCE_READ,
        untrusted_result=True,  # descriptions and merchant names come from outside
    ),
    Tool(
        name="finance_list_categories",
        description="List the owner's spending categories with their ids.",
        input_model=NoInput,
        handler=_list_categories,
        permission=PERM_FINANCE_READ,
    ),
    Tool(
        name="finance_set_transaction_category",
        description=(
            "Assign (or clear) the category of one transaction. Changes data, so it needs the "
            "owner's approval."
        ),
        input_model=SetCategoryInput,
        handler=_set_category,
        permission=PERM_FINANCE_WRITE,
        mutating=True,
        describe=_describe_set_category,
    ),
]
