"""Rule-based mail classification. Pure and explainable: every result lists the rules that fired.

Deliberately conservative: `needs_reply` is only true for a message that looks personal, so
a wrong "needs reply" is rarer than a missed one. A language model may refine this later
(Phase 9); nothing here depends on one.
"""

from __future__ import annotations

from dataclasses import dataclass

VERSION = "v1"
_CATEGORY_LABELS = {
    "CATEGORY_PROMOTIONS": "promotions",
    "CATEGORY_SOCIAL": "social",
    "CATEGORY_UPDATES": "updates",
    "CATEGORY_FORUMS": "forums",
}


@dataclass(frozen=True, slots=True)
class Classification:
    category: str  # promotions | social | updates | forums | primary | other
    is_unread: bool
    is_important: bool
    needs_reply: bool
    rules: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {"version": VERSION, "rules": list(self.rules)}


def classify(
    *, labels: tuple[str, ...], bulk_headers: frozenset[str], from_self: bool
) -> Classification:
    label_set = set(labels)
    rules: list[str] = []
    category = "other"
    for label, name in _CATEGORY_LABELS.items():
        if label in label_set:
            category = name
            rules.append(f"label:{label}")
            break
    else:
        if "INBOX" in label_set:
            category = "primary"

    unread = "UNREAD" in label_set
    important = "IMPORTANT" in label_set or "STARRED" in label_set
    if important:
        rules.append("label:important_or_starred")

    reasons_against: list[str] = []
    if "INBOX" not in label_set:
        reasons_against.append("not_in_inbox")
    if "SENT" in label_set or "DRAFT" in label_set or from_self:
        reasons_against.append("from_self")
    if category not in {"primary"}:
        reasons_against.append(f"category:{category}")
    if bulk_headers:
        reasons_against.append("bulk_headers")
    if "SPAM" in label_set or "TRASH" in label_set:
        reasons_against.append("spam_or_trash")

    needs_reply = not reasons_against
    rules.append(
        "needs_reply:personal_inbox_message"
        if needs_reply
        else "no_reply:" + ",".join(reasons_against)
    )
    return Classification(category, unread, important, needs_reply, tuple(rules))
