"""Policy engine (SRS-AGT-02, FR-AGT-003). Pure and deterministic.

`decide(tool, args, ctx)` never reads model text, conversation content, tool results or the
clock. Its inputs are the tool definition (fixed in code), the validated arguments, and a
context built by the backend from the database. Prompt injection can change what the model
asks for; it cannot change what this function answers.

No rule currently reads `args`; the parameter exists so argument-dependent rules (limits,
allowed destinations) can be added without changing every caller, and a test pins that the
answer does not vary with arguments today.

There is deliberately no "allow a mutating tool without approval" path (autonomy is off).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .tools.base import Tool


class Verdict(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


class Origin(StrEnum):
    TEXT = "text"
    VOICE = "voice"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True)
class PolicyContext:
    owner_active: bool
    granted_permissions: frozenset[str]
    origin: Origin
    # External content has entered this workflow's context. Does not loosen anything; it is
    # surfaced on the approval so the owner knows the request may have been influenced.
    tainted: bool = False


@dataclass(frozen=True, slots=True)
class Decision:
    verdict: Verdict
    reason: str  # stable code
    message: str  # shown to the owner and fed back to the model


def decide(tool: Tool, args: Mapping[str, Any], ctx: PolicyContext) -> Decision:
    if not ctx.owner_active:
        return Decision(Verdict.DENY, "owner_inactive", "This account is not active.")
    if tool.permission not in ctx.granted_permissions:
        return Decision(
            Verdict.DENY,
            "permission_not_granted",
            f"Not allowed: the '{tool.permission}' permission has not been granted. "
            "You can grant it in the agent settings.",
        )
    if tool.sensitive and ctx.origin is Origin.VOICE:
        return Decision(
            Verdict.DENY,
            "voice_cannot_run_sensitive",
            "This action cannot be started by voice. Please use the text interface.",
        )
    if tool.mutating:
        reason = "mutating_tainted_context" if ctx.tainted else "mutating_requires_approval"
        return Decision(
            Verdict.REQUIRE_APPROVAL, reason, "This action changes data and needs your approval."
        )
    return Decision(Verdict.ALLOW, "read_only", "Allowed.")
