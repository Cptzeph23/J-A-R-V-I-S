"""Deterministic scripted LLM for tests and local development. Never used in production."""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterable
from typing import Any

from .base import LLMRequest, LLMResponse, ToolCall, Usage

Step = LLMResponse | Exception | Callable[[LLMRequest], LLMResponse | Exception]

_ids = itertools.count(1)


def say(text: str, *, tokens: tuple[int, int] = (100, 20)) -> LLMResponse:
    return LLMResponse(text=text, usage=Usage(*tokens))


def call(
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    text: str = "",
    call_id: str | None = None,
    tokens: tuple[int, int] = (100, 20),
) -> LLMResponse:
    tool_call = ToolCall(call_id or f"call_{next(_ids)}", name, arguments or {})
    return LLMResponse(
        text=text, tool_calls=(tool_call,), usage=Usage(*tokens), stop_reason="tool_use"
    )


class FakeLLM:
    """Plays back `script` in order. Every request is kept in `requests` for assertions."""

    def __init__(self, script: Iterable[Step]) -> None:
        self._script = list(script)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if not self._script:
            raise AssertionError("FakeLLM script exhausted: the agent made an unexpected call")
        step = self._script.pop(0)
        if callable(step):
            step = step(request)
        if isinstance(step, Exception):
            raise step
        return step

    @property
    def remaining(self) -> int:
        return len(self._script)
