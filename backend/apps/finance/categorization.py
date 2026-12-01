"""Rule-based categorization. Deterministic and order-independent.

Rules are evaluated by (priority ascending, pattern length descending, pattern, match
type, category id) so the result never depends on the order the database returns rows in.
The database also forbids two rules with the same match type and pattern for one owner. An LLM may
later *suggest* a category, but it is stored as `llm_suggested` and never applied here.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from .domain import normalize_text
from .models import RuleMatchType


@dataclass(frozen=True, slots=True)
class Rule:
    match_type: str
    pattern: str
    category_id: uuid.UUID
    priority: int


def _matches(rule: Rule, text: str) -> bool:
    pattern = normalize_text(rule.pattern)
    if not pattern:  # an empty pattern would otherwise match everything
        return False
    if rule.match_type == RuleMatchType.EXACT:
        return text == pattern
    if rule.match_type == RuleMatchType.STARTS_WITH:
        return text.startswith(pattern)
    if rule.match_type == RuleMatchType.CONTAINS:
        return pattern in text
    return False


def _order(rule: Rule) -> tuple[int, int, str, str, str]:
    # A TOTAL order: category_id breaks the last possible tie, so identical rules that
    # differ only in category still resolve the same way whatever order they arrive in.
    return (
        rule.priority,
        -len(rule.pattern),
        rule.pattern,
        rule.match_type,
        str(rule.category_id),
    )


def match_rule(rules: Iterable[Rule], *texts: str) -> Rule | None:
    """First rule (in deterministic order) matching any of the given texts, or None."""
    normalized = [normalize_text(t) for t in texts if t]
    if not normalized:
        return None
    for rule in sorted(rules, key=_order):
        if any(_matches(rule, text) for text in normalized):
            return rule
    return None
