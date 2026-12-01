"""What the rest of the system may ask of a provider. Nothing here names Google."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol


class ProviderError(Exception):
    """Messages never contain tokens, response bodies or message content."""

    code = "provider_error"


class ProviderNotConfigured(ProviderError):
    code = "provider_not_configured"


class ProviderUnavailable(ProviderError):
    """Network failure or a 5xx: retry later, nothing is lost."""

    code = "provider_unavailable"


class ProviderRateLimited(ProviderUnavailable):
    code = "provider_rate_limited"

    def __init__(self, retry_after_seconds: int = 0) -> None:
        super().__init__("rate limited")
        self.retry_after_seconds = retry_after_seconds


class GrantRevoked(ProviderError):
    """The refresh token no longer works (expired, revoked or password changed)."""

    code = "grant_revoked"


class HistoryExpired(ProviderError):
    """The sync cursor is older than the provider keeps history: a full sync is needed."""

    code = "history_expired"


class BadAuthorization(ProviderError):
    code = "bad_authorization"


class EventAlreadyExists(ProviderError):
    """An insert with a caller-chosen id found that id taken: the earlier attempt succeeded."""

    code = "event_exists"


class EventNotFound(ProviderError):
    code = "event_not_found"


class EventChanged(ProviderError):
    """The event was modified since the version the caller saw."""

    code = "event_changed"


@dataclass(frozen=True, slots=True)
class TokenSet:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)  # empty when the provider did not issue a new one
    expires_in: int
    scopes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Profile:
    email: str
    history_id: str


@dataclass(frozen=True, slots=True)
class MessageMeta:
    id: str
    thread_id: str
    received_at: datetime
    from_address: str
    subject: str
    labels: tuple[str, ...]
    bulk_headers: frozenset[str]  # lower-cased names of list/bulk headers present
    history_id: str


@dataclass(frozen=True, slots=True)
class HistoryPage:
    changed_ids: tuple[str, ...]  # added or label-changed, in order, without duplicates
    deleted_ids: tuple[str, ...]
    next_page_token: str
    history_id: str  # mailbox state as of this response
    last_record_id: str  # id of the last history record on this page, "" when empty


@dataclass(frozen=True, slots=True)
class CalendarEventData:
    id: str
    recurring_event_id: str  # "" unless this is one occurrence of a repeating event
    title: str
    location: str
    start: datetime | date  # a plain date means an all-day event
    end: datetime | date  # exclusive for all-day events
    timezone: str  # IANA name, "" when the provider gave none
    status: str  # confirmed | tentative | cancelled
    transparent: bool  # shown as free
    self_response: str  # "" | accepted | declined | tentative | needsAction
    is_organizer: bool
    attendee_count: int  # people other than the owner
    has_conference: bool
    etag: str
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class EventSpec:
    """What to write. On a patch, None means "leave as is"."""

    title: str | None = None
    start: datetime | None = None  # timezone-aware
    end: datetime | None = None
    timezone: str | None = None
    location: str | None = None
    description: str | None = None


class OAuthProvider(Protocol):
    def build_authorization_url(
        self, *, state: str, code_challenge: str, scopes: tuple[str, ...], redirect_uri: str
    ) -> str: ...

    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> TokenSet: ...

    def refresh(self, refresh_token: str) -> TokenSet: ...

    def revoke(self, token: str) -> None: ...


class MailProvider(Protocol):
    def profile(self, access_token: str) -> Profile: ...

    def list_recent_ids(
        self, access_token: str, *, max_results: int, page_token: str = ""
    ) -> tuple[list[str], str]: ...

    def get_metadata(self, access_token: str, message_id: str) -> MessageMeta | None:
        """None when the message no longer exists."""
        ...

    def history(
        self, access_token: str, *, start_history_id: str, page_token: str = ""
    ) -> HistoryPage: ...

    def get_body_text(
        self, access_token: str, message_id: str, *, max_chars: int
    ) -> str | None: ...


class CalendarProvider(Protocol):
    def account_email(self, access_token: str) -> str: ...

    def list_events(
        self, access_token: str, *, time_min: datetime, time_max: datetime, page_token: str = ""
    ) -> tuple[list[CalendarEventData], str]:
        """Occurrences overlapping the window, repeating events already expanded."""
        ...

    def get_event(self, access_token: str, event_id: str) -> CalendarEventData | None: ...

    def insert_event(self, access_token: str, event_id: str, spec: EventSpec) -> CalendarEventData:
        """Creates with the caller's id. Raises EventAlreadyExists when that id is taken."""
        ...

    def patch_event(
        self, access_token: str, event_id: str, spec: EventSpec, *, etag: str
    ) -> CalendarEventData: ...

    def delete_event(self, access_token: str, event_id: str, *, etag: str) -> None: ...
