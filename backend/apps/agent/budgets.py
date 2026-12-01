"""Per-workflow cost and time limits (threat T20). Pure; the caller supplies the clock."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings


@dataclass(frozen=True, slots=True)
class Budget:
    max_llm_turns: int
    max_tokens: int
    deadline_seconds: int
    max_repairs: int

    @classmethod
    def from_settings(cls) -> Budget:
        return cls(
            max_llm_turns=settings.AGENT_MAX_LLM_TURNS,
            max_tokens=settings.AGENT_MAX_TOKENS_PER_WORKFLOW,
            deadline_seconds=settings.AGENT_WORKFLOW_DEADLINE_SECONDS,
            max_repairs=settings.AGENT_MAX_REPAIRS,
        )


@dataclass(frozen=True, slots=True)
class Usage:
    llm_turns: int
    tokens_in: int
    tokens_out: int
    started_at: datetime

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out


def exceeded(budget: Budget, usage: Usage, now: datetime) -> str | None:
    """Reason code for the first limit that is used up, or None."""
    if usage.llm_turns >= budget.max_llm_turns:
        return "max_llm_turns"
    if usage.tokens >= budget.max_tokens:
        return "max_tokens"
    if now >= usage.started_at + timedelta(seconds=budget.deadline_seconds):
        return "deadline"
    return None
