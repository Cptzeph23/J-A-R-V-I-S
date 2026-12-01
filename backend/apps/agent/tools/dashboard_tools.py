"""Read-only dashboard tools: the same numbers the dashboard shows, never recomputed."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal
from zoneinfo import ZoneInfo

from django.utils import timezone
from pydantic import Field

from apps.dashboard.ranges import RangeError, resolve_range
from apps.dashboard.services.summary import card_payload

from ..services.executor import ToolError
from .base import PERM_DASHBOARD_READ, Tool, ToolContext, ToolInput


class RangeInput(ToolInput):
    range: Literal["today", "week", "month", "custom"] = "today"
    date_from: date | None = Field(default=None, description="Required when range is custom")
    date_to: date | None = Field(default=None, description="Required when range is custom")


def _card(name: str, ctx: ToolContext, args: RangeInput) -> dict[str, Any]:
    try:
        rng = resolve_range(
            args.range,
            date_from=args.date_from.isoformat() if args.date_from else None,
            date_to=args.date_to.isoformat() if args.date_to else None,
            zone=ZoneInfo(ctx.owner.timezone),
            now=timezone.now(),
        )
    except RangeError as exc:
        raise ToolError("invalid_range", f"{exc.field}: {exc.message}") from exc
    return card_payload(name, ctx.owner, rng, currency=ctx.owner.default_currency)


def _spending(ctx: ToolContext, args: RangeInput) -> dict[str, Any]:
    return _card("spending", ctx, args)


def _calls(ctx: ToolContext, args: RangeInput) -> dict[str, Any]:
    return _card("calls", ctx, args)


def _messages(ctx: ToolContext, args: RangeInput) -> dict[str, Any]:
    return _card("messages", ctx, args)


TOOLS: list[Tool] = [
    Tool(
        name="dashboard_get_spending",
        description=(
            "Spending for today, this week, this month or a custom range: total, by merchant, "
            "by category, by day and by hour."
        ),
        input_model=RangeInput,
        handler=_spending,
        permission=PERM_DASHBOARD_READ,
        untrusted_result=True,  # merchant names
    ),
    Tool(
        name="dashboard_get_calls",
        description="Calls received, missed, outgoing and total duration for a range.",
        input_model=RangeInput,
        handler=_calls,
        permission=PERM_DASHBOARD_READ,
    ),
    Tool(
        name="dashboard_get_messages",
        description="Messages sent and received (counts only) for a range.",
        input_model=RangeInput,
        handler=_messages,
        permission=PERM_DASHBOARD_READ,
    ),
]
