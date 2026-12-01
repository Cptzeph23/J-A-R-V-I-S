from __future__ import annotations

from datetime import date
from typing import Any

from django.conf import settings
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotAuthenticated, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.models import User
from apps.common.errors import ErrorEnvelopeSerializer
from apps.common.timezones import iso_utc

from ..selectors import events as selectors
from .serializers import EventRangeSerializer

TAG = "calendar"


def _user(request: Request) -> User:
    user = request.user
    if not isinstance(user, User):
        raise NotAuthenticated()
    return user


def _date(request: Request, name: str, default: date | None = None) -> date:
    raw = request.query_params.get(name)
    if raw is None:
        if default is None:
            raise ValidationError({name: ["This query parameter is required."]})
        return default
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValidationError({name: ["Use YYYY-MM-DD."]}) from None


class CalendarEventsView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = EventRangeSerializer

    @extend_schema(
        operation_id="calendar_events_list",
        tags=[TAG],
        parameters=[
            OpenApiParameter("from", OpenApiTypes.DATE, required=True),
            OpenApiParameter("to", OpenApiTypes.DATE, required=True, description="Inclusive."),
        ],
        responses={200: EventRangeSerializer, 400: ErrorEnvelopeSerializer},
        description="Synced events between two local dates, earliest first. Titles are decrypted "
        "for the owner only. Mutations go through the agent and its approvals.",
    )
    def get(self, request: Request) -> Response:
        owner = _user(request)
        first, last = _date(request, "from"), _date(request, "to")
        if last < first:
            raise ValidationError({"to": ["Must not be before from."]})
        if (last - first).days >= settings.CALENDAR_MAX_RANGE_DAYS:
            raise ValidationError(
                {"to": [f"At most {settings.CALENDAR_MAX_RANGE_DAYS} days at a time."]}
            )
        zone = selectors.owner_zone(owner)
        integration = selectors.calendar_integration(owner)
        reason = selectors.unavailable_reason(integration)
        body: dict[str, Any] = {
            "available": reason is None,
            "reason": reason,
            "timezone": zone.key,
            "data_as_of": iso_utc(integration.last_synced_at)
            if integration and integration.last_synced_at
            else None,
            "events": [],
        }
        if reason is None:
            start, _ = selectors.local_day_bounds(zone, first)
            _, end = selectors.local_day_bounds(zone, last)
            rows = selectors.events_between(owner, start, end)[: settings.CALENDAR_SYNC_MAX_EVENTS]
            body["events"] = [selectors.event_dict(r) for r in rows]
        return Response(body)


class CalendarSummaryView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = EventRangeSerializer

    @extend_schema(
        operation_id="calendar_summary",
        tags=[TAG],
        parameters=[
            OpenApiParameter("scope", OpenApiTypes.STR, enum=["day", "week"]),
            OpenApiParameter("date", OpenApiTypes.DATE, description="Default today (local)."),
        ],
        responses={200: OpenApiTypes.OBJECT, 400: ErrorEnvelopeSerializer},
        description="Busy time, conflicts, free windows and the next event for a day or a "
        "Monday-to-Sunday week, in the owner's time zone.",
    )
    def get(self, request: Request) -> Response:
        owner = _user(request)
        scope = request.query_params.get("scope", "day")
        if scope not in ("day", "week"):
            raise ValidationError({"scope": ["Use day or week."]})
        now = timezone.now()
        anchor = _date(request, "date", now.astimezone(selectors.owner_zone(owner)).date())
        if abs((anchor - now.date()).days) > 366:
            raise ValidationError({"date": ["Too far from today."]})
        return Response(selectors.summary(owner, scope=scope, anchor=anchor, now=now))
