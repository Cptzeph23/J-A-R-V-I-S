"""Anthropic Messages API adapter over HTTPS, standard library only.

STATUS: written against the documented wire format (POST /v1/messages, `x-api-key` and
`anthropic-version` headers, `tools` with `input_schema`, `tool_use` and `tool_result` content
blocks). It has NOT been run against the live service; tests mock the HTTP layer. Verify with
a real key before enabling in production (docs/runbooks, Phase 5 notes).

Security properties:
- HTTPS only (plain HTTP allowed solely for loopback, used by tests and local proxies).
- Redirects are refused, so the API key is never sent to a different host.
- The key is not part of repr(); prompts, responses and error bodies are never logged or put
  in exception messages.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from .base import (
    LLMError,
    LLMMessage,
    LLMOutputError,
    LLMRequest,
    LLMResponse,
    LLMTimeout,
    LLMUnavailable,
    ToolCall,
    Usage,
)

API_VERSION = "2023-06-01"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> urllib.request.Request | None:
        return None


Opener = Callable[..., Any]


class AnthropicClient:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        models: dict[str, str],
        opener: Opener | None = None,
    ) -> None:
        parsed = urlparse(base_url)
        loopback = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
            raise ValueError("The LLM base URL must use https")
        self._api_key = api_key
        self._url = base_url.rstrip("/") + "/v1/messages"
        self._models = models
        self._opener = opener or urllib.request.build_opener(_NoRedirect).open

    def __repr__(self) -> str:
        return f"AnthropicClient(url={self._url!r})"

    # -- request -------------------------------------------------------------------------

    @staticmethod
    def _message(message: LLMMessage) -> dict[str, Any]:
        blocks: list[dict[str, Any]] = []
        for result in message.tool_results:
            blocks.append(
                {
                    "type": "tool_result",
                    "tool_use_id": result.call_id,
                    "content": result.content,
                    "is_error": result.is_error,
                }
            )
        if message.text:
            blocks.append({"type": "text", "text": message.text})
        for tool_call in message.tool_calls:
            blocks.append(
                {
                    "type": "tool_use",
                    "id": tool_call.id,
                    "name": tool_call.name,
                    "input": tool_call.arguments,
                }
            )
        return {"role": message.role, "content": blocks}

    def _body(self, request: LLMRequest) -> bytes:
        body: dict[str, Any] = {
            "model": self._models[request.tier],
            "max_tokens": request.max_tokens,
            "system": request.system,
            "messages": [self._message(m) for m in request.messages],
        }
        if request.tools:
            body["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in request.tools
            ]
        return json.dumps(body).encode("utf-8")

    # -- response ------------------------------------------------------------------------

    @staticmethod
    def _parse(raw: bytes) -> LLMResponse:
        try:
            data = json.loads(raw)
            content = data["content"]
            usage = data.get("usage") or {}
            text_parts: list[str] = []
            calls: list[ToolCall] = []
            for block in content:
                kind = block.get("type")
                if kind == "text":
                    text_parts.append(str(block["text"]))
                elif kind == "tool_use":
                    arguments = block["input"]
                    if not isinstance(arguments, dict):
                        raise TypeError("tool input is not an object")
                    calls.append(ToolCall(str(block["id"]), str(block["name"]), arguments))
            return LLMResponse(
                text="".join(text_parts),
                tool_calls=tuple(calls),
                usage=Usage(int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))),
                stop_reason=str(data.get("stop_reason", "")),
            )
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise LLMOutputError("The model returned a response in an unexpected shape.") from exc

    def complete(self, request: LLMRequest) -> LLMResponse:
        http_request = urllib.request.Request(  # noqa: S310 - scheme validated in __init__
            self._url, data=self._body(request), method="POST"
        )
        http_request.add_header("content-type", "application/json")
        http_request.add_header("anthropic-version", API_VERSION)
        # Unredirected: never forwarded anywhere else, even if redirects were enabled.
        http_request.add_unredirected_header("x-api-key", self._api_key)
        try:
            with self._opener(http_request, timeout=request.timeout_seconds) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            if exc.code in _RETRYABLE_STATUS:
                raise LLMUnavailable(f"The model service returned HTTP {exc.code}.") from exc
            raise LLMError(f"The model service rejected the request (HTTP {exc.code}).") from exc
        except TimeoutError as exc:
            raise LLMTimeout("The model did not answer in time.") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise LLMTimeout("The model did not answer in time.") from exc
            raise LLMUnavailable("The model service could not be reached.") from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise LLMOutputError("The model response was too large.")
        return self._parse(raw)
