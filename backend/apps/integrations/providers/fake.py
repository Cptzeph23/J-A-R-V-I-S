"""In-memory mail provider for tests and local development. Never used in production.

It keeps a change log like Gmail's history so incremental sync, cursor resume, expired history
and deletions can all be exercised, and it can be told to fail the next calls.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

from .base import (
    CalendarEventData,
    EventAlreadyExists,
    EventChanged,
    EventNotFound,
    EventSpec,
    GrantRevoked,
    HistoryExpired,
    HistoryPage,
    MessageMeta,
    Profile,
    ProviderError,
    TokenSet,
)


class FakeProvider:
    ACCESS_PREFIX = "fake-access-"
    REFRESH = "fake-refresh-token"

    def __init__(self, *, email: str = "owner@example.com") -> None:
        self.email = email
        self.messages: dict[str, MessageMeta] = {}
        self.bodies: dict[str, str] = {}
        self.log: list[tuple[int, str, str]] = []  # (history id, kind, message id)
        self.clock = 1000
        self.min_history = 0
        self.page_size = 500
        self.failures: list[ProviderError] = []
        self.calls: list[str] = []
        self.revoked: list[str] = []
        self.refreshes = 0
        self.revoke_fails = False
        self.grant_ok = True
        self.expires_in = 3600
        self.issue_refresh_on_exchange = True
        self.granted_scopes: tuple[str, ...] | None = None
        self.exchanged: list[tuple[str, str]] = []
        self._seq = 0
        self.events: dict[str, CalendarEventData] = {}
        self.event_page_size = 250
        self.inserts: list[str] = []  # ids of accepted inserts, to prove nothing was duplicated
        self.patches: list[str] = []
        self.deletes: list[str] = []
        self._etag = 0

    # -- test controls -----------------------------------------------------------------

    def _tick(self, kind: str, message_id: str) -> None:
        self.clock += 1
        self.log.append((self.clock, kind, message_id))

    def add_message(
        self,
        message_id: str,
        *,
        subject: str = "Hello",
        sender: str = "friend@example.org",
        labels: tuple[str, ...] = ("INBOX", "UNREAD"),
        bulk: frozenset[str] = frozenset(),
        received: datetime | None = None,
        body: str = "body text",
    ) -> None:
        self.clock += 1
        self.messages[message_id] = MessageMeta(
            id=message_id,
            thread_id=f"t-{message_id}",
            received_at=received
            or datetime(2026, 11, 1, 9, 0, tzinfo=UTC) + timedelta(minutes=self.clock),
            from_address=sender,
            subject=subject,
            labels=labels,
            bulk_headers=bulk,
            history_id=str(self.clock),
        )
        self.bodies[message_id] = body
        self.log.append((self.clock, "added", message_id))

    def set_labels(self, message_id: str, labels: tuple[str, ...]) -> None:
        self.messages[message_id] = replace(self.messages[message_id], labels=labels)
        self._tick("labels", message_id)

    def delete_message(self, message_id: str) -> None:
        self.messages.pop(message_id, None)
        self._tick("deleted", message_id)

    def expire_history(self) -> None:
        self.min_history = self.clock + 1

    def fail_next(self, *errors: ProviderError) -> None:
        self.failures.extend(errors)

    def _maybe_fail(self, name: str) -> None:
        self.calls.append(name)
        if self.failures:
            raise self.failures.pop(0)

    # -- OAuthProvider -----------------------------------------------------------------

    def build_authorization_url(
        self, *, state: str, code_challenge: str, scopes: tuple[str, ...], redirect_uri: str
    ) -> str:
        return f"https://accounts.google.com/o/oauth2/v2/auth?state={state}&cc={code_challenge}"

    def _tokens(self, *, with_refresh: bool, scopes: tuple[str, ...]) -> TokenSet:
        self._seq += 1
        return TokenSet(
            access_token=f"{self.ACCESS_PREFIX}{self._seq}",
            refresh_token=self.REFRESH if with_refresh else "",
            expires_in=self.expires_in,
            scopes=scopes,
        )

    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> TokenSet:
        self._maybe_fail("exchange_code")
        self.exchanged.append((code, code_verifier))
        scopes = self.granted_scopes or (
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/calendar.events",
        )
        return self._tokens(with_refresh=self.issue_refresh_on_exchange, scopes=scopes)

    def refresh(self, refresh_token: str) -> TokenSet:
        self._maybe_fail("refresh")
        self.refreshes += 1
        if not self.grant_ok or refresh_token != self.REFRESH:
            raise GrantRevoked("grant is no longer valid")
        return self._tokens(with_refresh=False, scopes=())

    def revoke(self, token: str) -> None:
        self._maybe_fail("revoke")
        if self.revoke_fails:
            raise ProviderError("revoke failed")
        self.revoked.append(token)

    # -- MailProvider ------------------------------------------------------------------

    def _check_token(self, token: str) -> None:
        if not token.startswith(self.ACCESS_PREFIX):
            raise GrantRevoked("access was rejected")

    def profile(self, access_token: str) -> Profile:
        self._maybe_fail("profile")
        self._check_token(access_token)
        return Profile(email=self.email, history_id=str(self.clock))

    def list_recent_ids(
        self, access_token: str, *, max_results: int, page_token: str = ""
    ) -> tuple[list[str], str]:
        self._maybe_fail("list")
        self._check_token(access_token)
        newest_first = sorted(self.messages.values(), key=lambda m: m.received_at, reverse=True)
        start = int(page_token or 0)
        window = newest_first[start : start + min(max_results, self.page_size)]
        nxt = start + len(window)
        return [m.id for m in window], (str(nxt) if nxt < len(newest_first) else "")

    def get_metadata(self, access_token: str, message_id: str) -> MessageMeta | None:
        self._maybe_fail("get_metadata")
        self._check_token(access_token)
        return self.messages.get(message_id)

    def history(
        self, access_token: str, *, start_history_id: str, page_token: str = ""
    ) -> HistoryPage:
        self._maybe_fail("history")
        self._check_token(access_token)
        start = int(start_history_id)
        if start < self.min_history:
            raise HistoryExpired("not found")
        records = [r for r in self.log if r[0] > start]
        offset = int(page_token or 0)
        page = records[offset : offset + self.page_size]
        nxt = offset + len(page)
        changed: dict[str, None] = {}
        deleted: dict[str, None] = {}
        for _, kind, mid in page:
            (deleted if kind == "deleted" else changed)[mid] = None
        for gone in deleted:
            changed.pop(gone, None)
        return HistoryPage(
            changed_ids=tuple(changed),
            deleted_ids=tuple(deleted),
            next_page_token=str(nxt) if nxt < len(records) else "",
            history_id=str(self.clock),
            last_record_id=str(page[-1][0]) if page else "",
        )

    def get_body_text(self, access_token: str, message_id: str, *, max_chars: int) -> str | None:
        self._maybe_fail("get_body")
        self._check_token(access_token)
        body = self.bodies.get(message_id)
        return None if body is None or message_id not in self.messages else body[:max_chars]

    # -- CalendarProvider --------------------------------------------------------------

    def _next_etag(self) -> str:
        self._etag += 1
        return f'"etag-{self._etag}"'

    def add_event(
        self,
        event_id: str,
        *,
        start: datetime | date,
        end: datetime | date,
        title: str = "Meeting",
        location: str = "",
        timezone: str = "UTC",
        recurring_event_id: str = "",
        transparent: bool = False,
        self_response: str = "",
        is_organizer: bool = True,
        attendee_count: int = 0,
        status: str = "confirmed",
    ) -> CalendarEventData:
        event = CalendarEventData(
            id=event_id,
            recurring_event_id=recurring_event_id,
            title=title,
            location=location,
            start=start,
            end=end,
            timezone=timezone,
            status=status,
            transparent=transparent,
            self_response=self_response,
            is_organizer=is_organizer,
            attendee_count=attendee_count,
            has_conference=False,
            etag=self._next_etag(),
            updated_at=datetime(2026, 11, 1, tzinfo=UTC),
        )
        self.events[event_id] = event
        return event

    def remove_event(self, event_id: str) -> None:
        self.events.pop(event_id, None)

    def account_email(self, access_token: str) -> str:
        self._maybe_fail("account_email")
        self._check_token(access_token)
        return self.email

    @staticmethod
    def _bounds(event: CalendarEventData) -> tuple[datetime, datetime]:
        def instant(value: datetime | date) -> datetime:
            if isinstance(value, datetime):
                return value
            return datetime(value.year, value.month, value.day, tzinfo=UTC)

        return instant(event.start), instant(event.end)

    def list_events(
        self, access_token: str, *, time_min: datetime, time_max: datetime, page_token: str = ""
    ) -> tuple[list[CalendarEventData], str]:
        self._maybe_fail("list_events")
        self._check_token(access_token)
        inside = [
            e
            for e in self.events.values()
            if e.status != "cancelled"
            and self._bounds(e)[0] < time_max
            and self._bounds(e)[1] > time_min
        ]
        inside.sort(key=lambda e: (self._bounds(e)[0], e.id))
        start = int(page_token or 0)
        window = inside[start : start + self.event_page_size]
        nxt = start + len(window)
        return window, (str(nxt) if nxt < len(inside) else "")

    def get_event(self, access_token: str, event_id: str) -> CalendarEventData | None:
        self._maybe_fail("get_event")
        self._check_token(access_token)
        return self.events.get(event_id)

    def insert_event(self, access_token: str, event_id: str, spec: EventSpec) -> CalendarEventData:
        self._maybe_fail("insert_event")
        self._check_token(access_token)
        if event_id in self.events:
            raise EventAlreadyExists("already exists")
        if spec.start is None or spec.end is None:
            raise ValueError("the fake needs a start and an end")
        self.inserts.append(event_id)
        return self.add_event(
            event_id,
            start=spec.start.astimezone(UTC),
            end=spec.end.astimezone(UTC),
            title=spec.title or "",
            location=spec.location or "",
            timezone=spec.timezone or "",
        )

    def patch_event(
        self, access_token: str, event_id: str, spec: EventSpec, *, etag: str
    ) -> CalendarEventData:
        self._maybe_fail("patch_event")
        self._check_token(access_token)
        current = self.events.get(event_id)
        if current is None:
            raise EventNotFound("no such event")
        if etag and etag != current.etag:
            raise EventChanged("changed since it was read")
        self.patches.append(event_id)
        updated = replace(
            current,
            title=current.title if spec.title is None else spec.title,
            location=current.location if spec.location is None else spec.location,
            start=current.start if spec.start is None else spec.start.astimezone(UTC),
            end=current.end if spec.end is None else spec.end.astimezone(UTC),
            timezone=current.timezone if spec.timezone is None else spec.timezone,
            etag=self._next_etag(),
        )
        self.events[event_id] = updated
        return updated

    def delete_event(self, access_token: str, event_id: str, *, etag: str) -> None:
        self._maybe_fail("delete_event")
        self._check_token(access_token)
        current = self.events.get(event_id)
        if current is None:
            raise EventNotFound("no such event")
        if etag and etag != current.etag:
            raise EventChanged("changed since it was read")
        self.deletes.append(event_id)
        del self.events[event_id]
