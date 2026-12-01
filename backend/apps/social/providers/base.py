"""What the social module may ask of a platform. Nothing here names Facebook."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


class SocialProviderError(Exception):
    """Messages never contain tokens, response bodies or post text."""

    code = "provider_error"


class NotConfigured(SocialProviderError):
    code = "provider_not_configured"


class TokenRejected(SocialProviderError):
    """The Page token no longer works (revoked, expired, password changed, app removed)."""

    code = "token_rejected"


class PublishRejected(SocialProviderError):
    """The platform received the request and refused it. The post is NOT published."""

    code = "publish_rejected"

    def __init__(self, reason: str = "publish_rejected") -> None:
        super().__init__(reason)
        self.code = reason


class RateLimited(SocialProviderError):
    """Refused for rate reasons before anything was created. NOT published."""

    code = "provider_rate_limited"


class OutcomeUnknown(SocialProviderError):
    """The request may have reached the platform (timeout, network loss, 5xx, transient error).
    The post may or may not be live. Callers must reconcile, never blindly retry."""

    code = "outcome_unknown"


class ReadFailed(SocialProviderError):
    """A read (list posts, metrics) failed; safe to retry later."""

    code = "read_failed"


@dataclass(frozen=True, slots=True)
class PageGrant:
    page_id: str
    name: str
    token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class RemotePost:
    post_id: str
    message: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RemoteMetrics:
    reactions: int
    comments: int
    shares: int


class SocialProvider(Protocol):
    def build_authorization_url(self, *, state: str, redirect_uri: str) -> str: ...

    def exchange_code(self, *, code: str, redirect_uri: str) -> list[PageGrant]:
        """Code to the Pages the login may post to, each with its own Page token."""
        ...

    def publish(self, *, page_id: str, token: str, text: str, link: str) -> str:
        """Create a public Page post and return its id. Raises PublishRejected, TokenRejected,
        RateLimited (nothing was published) or OutcomeUnknown (maybe published)."""
        ...

    def recent_posts(
        self, *, page_id: str, token: str, since: datetime, limit: int = 25
    ) -> list[RemotePost]: ...

    def metrics(self, *, post_id: str, token: str) -> RemoteMetrics: ...
