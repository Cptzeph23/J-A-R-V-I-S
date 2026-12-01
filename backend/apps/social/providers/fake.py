"""A scriptable stand-in for the platform, used by tests (never imported by production code)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from .base import (
    OutcomeUnknown,
    PageGrant,
    PublishRejected,
    RateLimited,
    ReadFailed,
    RemoteMetrics,
    RemotePost,
    TokenRejected,
)


@dataclass
class FakePlatform:
    pages: list[PageGrant] = field(
        default_factory=lambda: [PageGrant("page-1", "Acme Page", "page-token-1")]
    )
    live: list[RemotePost] = field(default_factory=list)
    publish_calls: list[tuple[str, str, str, str]] = field(default_factory=list)
    # One entry is consumed per publish call: "ok", "reject", "rate", "token", "unknown",
    # or "unknown_but_created" (the platform created the post, the reply was lost).
    script: list[str] = field(default_factory=list)
    read_error: bool = False
    metrics_value: RemoteMetrics = field(default_factory=lambda: RemoteMetrics(3, 2, 1))
    metrics_error: str = ""
    next_id: int = 1

    def build_authorization_url(self, *, state: str, redirect_uri: str) -> str:
        return f"https://www.facebook.com/v0/dialog/oauth?state={state}&redirect_uri={redirect_uri}"

    def exchange_code(self, *, code: str, redirect_uri: str) -> list[PageGrant]:
        if code == "denied":
            raise TokenRejected("denied")
        return list(self.pages)

    def _create(self, text: str) -> str:
        post_id = f"page-1_{self.next_id}"
        self.next_id += 1
        self.live.append(RemotePost(post_id, text, datetime.now(UTC)))
        return post_id

    def publish(self, *, page_id: str, token: str, text: str, link: str) -> str:
        self.publish_calls.append((page_id, token, text, link))
        step = self.script.pop(0) if self.script else "ok"
        if step == "reject":
            raise PublishRejected("publish_rejected")
        if step == "rate":
            raise RateLimited("rate limited")
        if step == "token":
            raise TokenRejected("token rejected")
        if step == "unknown":
            raise OutcomeUnknown("timeout")
        if step == "unknown_but_created":
            self._create(text)
            raise OutcomeUnknown("reply lost")
        return self._create(text)

    def recent_posts(
        self, *, page_id: str, token: str, since: datetime, limit: int = 25
    ) -> list[RemotePost]:
        if self.read_error:
            raise ReadFailed("down")
        return [p for p in self.live if p.created_at >= since][:limit]

    def metrics(self, *, post_id: str, token: str) -> RemoteMetrics:
        if self.metrics_error == "token":
            raise TokenRejected("token rejected")
        if self.metrics_error:
            raise ReadFailed("down")
        return self.metrics_value
