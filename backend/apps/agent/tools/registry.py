"""The set of tools the agent may call, and the invariants that set must satisfy."""

from __future__ import annotations

import re
from collections.abc import Iterator

from .base import Tool

# Threat T05: v1 has no tool that moves money or contacts anyone. Adding one needs a new ADR
# and a threat review; this list makes a careless addition fail a test instead of shipping.
FORBIDDEN_NAME_PARTS = re.compile(
    r"(send|pay|transfer|withdraw|payment|deposit|wire|publish|post_|delete_account)"
)
# The only outbound tools, each justified in an ADR and held to extra invariants below.
# ADR-017: publishing a public post to the owner's own Facebook Page, after exact-text approval.
ALLOWED_OUTBOUND = frozenset({"social_publish_post"})


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool {tool.name}")
        self._tools[tool.name] = tool
        return tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def __iter__(self) -> Iterator[Tool]:
        return iter(sorted(self._tools.values(), key=lambda t: t.name))

    def __len__(self) -> int:
        return len(self._tools)


def invariant_violations(registry: ToolRegistry) -> list[str]:
    """Human-readable list of broken invariants; empty when the registry is acceptable."""
    problems: list[str] = []
    for tool in registry:
        if tool.name in ALLOWED_OUTBOUND:
            if not (tool.mutating and tool.sensitive and tool.permission == "social.write"):
                problems.append(f"{tool.name}: must be mutating, sensitive and need social.write")
        elif FORBIDDEN_NAME_PARTS.search(tool.name):
            problems.append(f"{tool.name}: name suggests a money-moving or outbound action")
        if tool.mutating and tool.permission.endswith(".read"):
            problems.append(f"{tool.name}: mutating tool with a read permission")
        if not tool.mutating and tool.describe is not None:
            problems.append(f"{tool.name}: read-only tool should not need an approval summary")
    return problems


_default: ToolRegistry | None = None


def default_registry() -> ToolRegistry:
    """The production registry, built once. Tool modules register themselves here."""
    global _default
    if _default is None:
        from . import (
            advisor_tools,
            calendar_tools,
            dashboard_tools,
            finance_tools,
            mail_tools,
            social_tools,
        )

        registry = ToolRegistry()
        for module in (
            finance_tools,
            dashboard_tools,
            mail_tools,
            calendar_tools,
            advisor_tools,
            social_tools,
        ):
            for tool in module.TOOLS:
                registry.register(tool)
        problems = invariant_violations(registry)
        if problems:
            raise RuntimeError("Tool registry invariants violated: " + "; ".join(problems))
        _default = registry
    return _default
