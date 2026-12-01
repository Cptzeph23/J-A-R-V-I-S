"""Calendar tools. Reads are untrusted (titles are written by whoever sent the invitation);
writes act only on the owner's own events, never invite anyone, and need an approval each."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone
from pydantic import Field, field_validator, model_validator

from apps.integrations.providers.base import EventSpec
from apps.scheduling import store
from apps.scheduling.errors import CalendarError
from apps.scheduling.models import CalendarEvent
from apps.scheduling.selectors import events as selectors
from apps.scheduling.services import events as services

from ..services.executor import ToolError
from .base import PERM_CALENDAR_READ, PERM_CALENDAR_WRITE, Tool, ToolContext, ToolInput

MAX_LIST = 50


def _check_zone(value: str) -> str:
    if value:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ValueError("Unknown IANA time zone name.") from None
    return value


def _check_order(start: datetime | None, end: datetime | None) -> None:
    if start is None or end is None:
        return
    if (start.tzinfo is None) != (end.tzinfo is None):
        raise ValueError("Give both times with an offset or both without one.")
    if end <= start:
        raise ValueError("The event must end after it starts.")


class ListInput(ToolInput):
    from_date: date = Field(description="First local date, YYYY-MM-DD")
    to_date: date = Field(description="Last local date (inclusive), YYYY-MM-DD")
    limit: int = Field(default=20, ge=1, le=MAX_LIST)


class SummaryInput(ToolInput):
    scope: str = Field(default="day", pattern="^(day|week)$")
    on: date | None = Field(default=None, description="A date in the period; default today")


class ConflictInput(ToolInput):
    starts_at: datetime = Field(description="Local or offset time, ISO 8601")
    ends_at: datetime
    timezone: str = Field(default="", max_length=64)

    _zone_ok = field_validator("timezone")(_check_zone)

    @model_validator(mode="after")
    def _ordered(self) -> ConflictInput:
        _check_order(self.starts_at, self.ends_at)
        return self


class CreateInput(ToolInput):
    title: str = Field(min_length=1, max_length=200)
    starts_at: datetime = Field(description="ISO 8601; without an offset it is local time")
    ends_at: datetime
    timezone: str = Field(default="", max_length=64, description="IANA name; default the owner's")
    location: str = Field(default="", max_length=200)

    _zone_ok = field_validator("timezone")(_check_zone)

    @model_validator(mode="after")
    def _ordered(self) -> CreateInput:
        _check_order(self.starts_at, self.ends_at)
        return self


class UpdateInput(ToolInput):
    event_id: uuid.UUID
    version: str = Field(min_length=1, max_length=128, description="`version` from the read")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    timezone: str = Field(default="", max_length=64)
    location: str | None = Field(default=None, max_length=200)

    _zone_ok = field_validator("timezone")(_check_zone)

    @model_validator(mode="after")
    def _ordered(self) -> UpdateInput:
        _check_order(self.starts_at, self.ends_at)
        return self


class CancelInput(ToolInput):
    event_id: uuid.UUID
    version: str = Field(min_length=1, max_length=128)


def _zone(ctx: ToolContext, name: str) -> ZoneInfo:
    zone = store.resolve_zone(name, ctx.owner.timezone)
    if name and zone.key != name:
        raise ToolError("invalid_timezone", "Unknown time zone name.")
    return zone


def _instant(value: datetime, zone: ZoneInfo) -> datetime:
    return (value if value.tzinfo else value.replace(tzinfo=zone)).astimezone(UTC)


def _failure(exc: CalendarError) -> ToolError:
    return ToolError(exc.code, exc.message)


def _list(ctx: ToolContext, args: ListInput) -> dict[str, Any]:
    zone = selectors.owner_zone(ctx.owner)
    if args.to_date < args.from_date:
        raise ToolError("invalid_range", "to_date is before from_date.")
    if (args.to_date - args.from_date).days >= 31:
        raise ToolError("range_too_long", "Ask for at most 31 days at a time.")
    reason = selectors.unavailable_reason(selectors.calendar_integration(ctx.owner))
    if reason:
        return {"available": False, "reason": reason, "events": []}
    start, _ = selectors.local_day_bounds(zone, args.from_date)
    _, end = selectors.local_day_bounds(zone, args.to_date)
    rows = list(selectors.events_between(ctx.owner, start, end)[: args.limit])
    return {
        "available": True,
        "timezone": zone.key,
        "events": [selectors.event_dict(r) for r in rows],
    }


def _summary(ctx: ToolContext, args: SummaryInput) -> dict[str, Any]:
    now = timezone.now()
    zone = selectors.owner_zone(ctx.owner)
    anchor = args.on or now.astimezone(zone).date()
    return selectors.summary(ctx.owner, scope=args.scope, anchor=anchor, now=now)


def _conflicts(ctx: ToolContext, args: ConflictInput) -> dict[str, Any]:
    zone = _zone(ctx, args.timezone)
    start, end = _instant(args.starts_at, zone), _instant(args.ends_at, zone)
    if end <= start:
        raise ToolError("invalid_time", "The event must end after it starts.")
    return {
        "conflicts": [
            selectors.event_dict(r) for r in selectors.find_conflicts(ctx.owner, start, end)
        ]
    }


def _span_text(start: datetime, end: datetime, zone: ZoneInfo) -> str:
    a, b = start.astimezone(zone), end.astimezone(zone)
    when = f"{a:%a %d %b %Y}, {a:%H:%M} to {b:%H:%M}"
    return when if a.date() == b.date() else f"{a:%a %d %b %Y %H:%M} to {b:%a %d %b %Y %H:%M}"


def _clash_text(owner_rows: list[CalendarEvent]) -> str:
    if not owner_rows:
        return " It does not overlap anything in your calendar."
    names = "; ".join(f"'{store.title_of(r)}'" for r in owner_rows[:3])
    return f" Warning: it overlaps {len(owner_rows)} existing event(s): {names}."


def _describe_create(ctx: ToolContext, args: CreateInput) -> str:
    zone = _zone(ctx, args.timezone)
    start, end = _instant(args.starts_at, zone), _instant(args.ends_at, zone)
    clash = selectors.find_conflicts(ctx.owner, start, end)
    return (
        f"Create the calendar event '{args.title}' on {_span_text(start, end, zone)} "
        f"({zone.key}), with no guests and no invitations sent." + _clash_text(clash)
    )


def _create(ctx: ToolContext, args: CreateInput) -> dict[str, Any]:
    zone = _zone(ctx, args.timezone)
    start, end = _instant(args.starts_at, zone), _instant(args.ends_at, zone)
    if end <= start:
        raise ToolError("invalid_time", "The event must end after it starts.")
    spec = EventSpec(
        title=args.title,
        start=start,
        end=end,
        timezone=zone.key,
        location=args.location or None,
    )
    try:
        result = services.create_event(ctx.owner, spec=spec, idempotency_key=ctx.idempotency_key)
    except CalendarError as exc:
        raise _failure(exc) from None
    if result.event is None:
        raise ToolError("calendar_unavailable", "The event could not be read back.")
    return {"outcome": result.outcome, "event": selectors.event_dict(result.event)}


def _existing(ctx: ToolContext, event_id: uuid.UUID) -> CalendarEvent | None:
    return CalendarEvent.objects.for_owner(ctx.owner).filter(pk=event_id).first()


def _describe_update(ctx: ToolContext, args: UpdateInput) -> str:
    row = _existing(ctx, args.event_id)
    if row is None:
        return "Change a calendar event that can no longer be found."
    zone = _zone(ctx, args.timezone or row.timezone)
    changes = []
    if args.title is not None:
        changes.append(f"title to '{args.title}'")
    if args.location is not None:
        changes.append(f"location to '{args.location}'" if args.location else "clear the location")
    if args.starts_at or args.ends_at:
        start = _instant(args.starts_at, zone) if args.starts_at else row.starts_at
        if args.ends_at:
            end = _instant(args.ends_at, zone)
        else:
            end = start + (row.ends_at - row.starts_at) if args.starts_at else row.ends_at
        changes.append(f"time to {_span_text(start, end, zone)}")
        clash = [r for r in selectors.find_conflicts(ctx.owner, start, end) if r.pk != row.pk]
    else:
        clash = []
    what = ", ".join(changes) or "nothing"
    return f"Change '{store.title_of(row)}': set {what}. No invitations are sent." + (
        _clash_text(clash) if (args.starts_at or args.ends_at) else ""
    )


def _update(ctx: ToolContext, args: UpdateInput) -> dict[str, Any]:
    row = _existing(ctx, args.event_id)
    zone = _zone(ctx, args.timezone or (row.timezone if row else ""))
    try:
        result = services.update_event(
            ctx.owner,
            local_id=args.event_id,
            version=args.version,
            title=args.title,
            location=args.location,
            start=_instant(args.starts_at, zone) if args.starts_at else None,
            end=_instant(args.ends_at, zone) if args.ends_at else None,
            timezone=zone.key,
        )
    except CalendarError as exc:
        raise _failure(exc) from None
    if result.event is None:
        raise ToolError("calendar_unavailable", "The event could not be read back.")
    return {"outcome": result.outcome, "event": selectors.event_dict(result.event)}


def _describe_cancel(ctx: ToolContext, args: CancelInput) -> str:
    row = _existing(ctx, args.event_id)
    if row is None:
        return "Cancel a calendar event that can no longer be found."
    zone = selectors.owner_zone(ctx.owner)
    return (
        f"Cancel (delete) '{store.title_of(row)}' on "
        f"{_span_text(row.starts_at, row.ends_at, zone)}."
        " No notices are sent to anyone."
    )


def _cancel(ctx: ToolContext, args: CancelInput) -> dict[str, Any]:
    try:
        result = services.cancel_event(ctx.owner, local_id=args.event_id, version=args.version)
    except CalendarError as exc:
        raise _failure(exc) from None
    return {"outcome": result.outcome}


TOOLS: list[Tool] = [
    Tool(
        name="calendar_list_events",
        description="Events between two local dates (inclusive), earliest first.",
        input_model=ListInput,
        handler=_list,
        permission=PERM_CALENDAR_READ,
        untrusted_result=True,
    ),
    Tool(
        name="calendar_summary",
        description="Day or week summary: busy time, conflicts, free windows, next event.",
        input_model=SummaryInput,
        handler=_summary,
        permission=PERM_CALENDAR_READ,
        untrusted_result=True,
    ),
    Tool(
        name="calendar_find_conflicts",
        description="Existing events that a proposed time range would overlap.",
        input_model=ConflictInput,
        handler=_conflicts,
        permission=PERM_CALENDAR_READ,
        untrusted_result=True,
    ),
    Tool(
        name="calendar_create_event",
        description="Create an event on the owner's calendar. No guests; no invitations.",
        input_model=CreateInput,
        handler=_create,
        permission=PERM_CALENDAR_WRITE,
        mutating=True,
        describe=_describe_create,
    ),
    Tool(
        name="calendar_update_event",
        description="Change the title, location or time of one of the owner's own events. "
        "Pass the `version` returned when the event was read.",
        input_model=UpdateInput,
        handler=_update,
        permission=PERM_CALENDAR_WRITE,
        mutating=True,
        describe=_describe_update,
    ),
    Tool(
        name="calendar_cancel_event",
        description="Delete one of the owner's own events. Pass the `version` from the read.",
        input_model=CancelInput,
        handler=_cancel,
        permission=PERM_CALENDAR_WRITE,
        mutating=True,
        describe=_describe_cancel,
    ),
]
