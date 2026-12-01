"""Importance rules: which events deserve a notification, how urgent, and with what wording.

Pure and explainable: every verdict names the rule that produced it. Wording is generic on
purpose (see apps.notifications.models); identifiers travel in `data`, content never does.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

RULES_VERSION = 1


@dataclass(frozen=True, slots=True)
class Assessment:
    importance: str  # low | normal | high | critical
    notify: bool
    category: str  # mail | calendar | approvals | system
    group_key: str
    reason: str


@dataclass(frozen=True, slots=True)
class Rendered:
    title: str
    body: str
    data: dict[str, str]


@dataclass(frozen=True, slots=True)
class _Rule:
    name: str
    event_type: str
    when: Callable[[Mapping[str, Any]], bool]
    importance: str
    notify: bool


def _flag(payload: Mapping[str, Any], key: str) -> bool:
    return payload.get(key) is True


_RULES: tuple[_Rule, ...] = (
    _Rule(
        "mail_important_and_needs_reply",
        "mail.important",
        lambda p: _flag(p, "important") and _flag(p, "needs_reply"),
        "high",
        True,
    ),
    _Rule("mail_important", "mail.important", lambda p: _flag(p, "important"), "normal", True),
    _Rule("mail_needs_reply", "mail.important", lambda p: _flag(p, "needs_reply"), "normal", True),
    _Rule("mail_other", "mail.important", lambda p: True, "low", False),
    _Rule("mail_push_signal", "mail.push", lambda p: True, "low", False),
    _Rule("calendar_starting_soon", "calendar.starting_soon", lambda p: True, "high", True),
    _Rule("calendar_conflict", "calendar.conflict", lambda p: True, "normal", True),
    _Rule(
        "integration_needs_reconnect", "integration.reauth_required", lambda p: True, "high", True
    ),
    _Rule("approval_waiting", "approval.pending", lambda p: True, "high", True),
    _Rule("social_publish_failed", "social.publish_failed", lambda p: True, "high", True),
    _Rule("social_publish_uncertain", "social.publish_uncertain", lambda p: True, "high", True),
    _Rule("social_reconnect", "social.reauth_required", lambda p: True, "high", True),
)

_CATEGORY = {
    "mail": "mail",
    "calendar": "calendar",
    "approval": "approvals",
    "integration": "system",
    "social": "system",
    "system": "system",
}


def category_of(event_type: str) -> str:
    return _CATEGORY.get(event_type.split(".", 1)[0], "system")


def assess(event_type: str, payload: Mapping[str, Any]) -> Assessment:
    category = category_of(event_type)
    for rule in _RULES:
        if rule.event_type == event_type and rule.when(payload):
            return Assessment(rule.importance, rule.notify, category, event_type, rule.name)
    return Assessment("low", False, category, event_type, "unknown_type")


def render(event_type: str, count: int, payload: Mapping[str, Any]) -> Rendered:
    """Generic text for `count` grouped events of one type."""
    many = count > 1
    if event_type == "mail.important":
        return Rendered(
            "Important email" if not many else f"{count} important emails",
            "An email may need your attention." if not many else "Open the app to review them.",
            {"screen": "mail"},
        )
    if event_type == "calendar.starting_soon":
        minutes = payload.get("minutes")
        when = f"in {minutes} minutes" if isinstance(minutes, int) and minutes > 0 else "soon"
        return Rendered(
            "Event starting soon" if not many else f"{count} events starting soon",
            f"An event on your calendar starts {when}." if not many else "Open the app.",
            {"screen": "calendar"},
        )
    if event_type == "calendar.conflict":
        return Rendered(
            "Calendar conflict",
            "Two events on your calendar overlap." if not many else f"{count} overlaps found.",
            {"screen": "calendar"},
        )
    if event_type == "integration.reauth_required":
        return Rendered(
            "Reconnect an account",
            "An account needs to be reconnected before it can sync again.",
            {"screen": "integrations"},
        )
    if event_type == "social.publish_failed":
        return Rendered(
            "Post not published",
            "A post was not published. Nothing went out; open the app to retry.",
            {"screen": "social"},
        )
    if event_type == "social.publish_uncertain":
        return Rendered(
            "Check your Page",
            "It is not known whether a post went out. Open the app before retrying.",
            {"screen": "social"},
        )
    if event_type == "social.reauth_required":
        return Rendered(
            "Reconnect your Page",
            "Your Facebook Page must be reconnected before posts can be published.",
            {"screen": "social"},
        )
    if event_type == "approval.pending":
        return Rendered(
            "Approval needed" if not many else f"{count} approvals needed",
            "The assistant is waiting for your decision." if not many else "Open the app.",
            {"screen": "approvals"},
        )
    return Rendered("Notification", "Open the app for details.", {})
