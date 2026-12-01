"""Provider-neutral LLM interface (ADR-004). The orchestrator only ever sees these types.

Everything a provider returns is untrusted: a `ToolCall` is a proposal, validated and
policy-checked before anything runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


class LLMError(Exception):
    """Base for failures talking to the model. Messages never contain prompt text."""


class LLMTimeout(LLMError):
    pass


class LLMUnavailable(LLMError):
    """Provider down, overloaded, rate limited, or not configured. Safe to retry later."""


class LLMOutputError(LLMError):
    """The provider answered, but not in a shape we can use."""


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolResultBlock:
    call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True, slots=True)
class LLMMessage:
    role: Literal["user", "assistant"]
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_results: tuple[ToolResultBlock, ...] = ()


@dataclass(frozen=True, slots=True)
class LLMRequest:
    system: str
    messages: tuple[LLMMessage, ...]
    tools: tuple[ToolSpec, ...] = ()
    max_tokens: int = 1500
    timeout_seconds: float = 45.0
    tier: Literal["small", "large"] = "large"


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True, slots=True)
class LLMResponse:
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    usage: Usage = field(default_factory=Usage)
    stop_reason: str = "end_turn"


class LLMClient(Protocol):
    def complete(self, request: LLMRequest) -> LLMResponse: ...
