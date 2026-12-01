"""Tool definition (docs/02-technical-spec.md section 3).

A tool is the only way the agent affects or reads anything. The model proposes a call; the
backend validates the arguments against `input_model`, asks the policy engine, and only then
runs `handler`. Nothing about a tool's risk is taken from model output: `mutating`,
`permission`, `sensitive` and `untrusted_result` are fixed here, in code.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from apps.accounts.models import User

# Permissions are strings granted per owner (agent settings). Reads are granted by default;
# writes must be granted explicitly (least privilege).
PERM_FINANCE_READ = "finance.read"
PERM_FINANCE_WRITE = "finance.write"
PERM_DASHBOARD_READ = "dashboard.read"
PERM_MAIL_READ = "mail.read"
PERM_CALENDAR_READ = "calendar.read"
PERM_CALENDAR_WRITE = "calendar.write"
PERM_SOCIAL_READ = "social.read"
PERM_SOCIAL_WRITE = "social.write"
ALL_PERMISSIONS = frozenset(
    {
        PERM_FINANCE_READ,
        PERM_FINANCE_WRITE,
        PERM_DASHBOARD_READ,
        PERM_MAIL_READ,
        PERM_CALENDAR_READ,
        PERM_CALENDAR_WRITE,
        PERM_SOCIAL_READ,
        PERM_SOCIAL_WRITE,
    }
)
# Mail, calendar and social are deliberately not on by default: the owner opts in.
DEFAULT_PERMISSIONS = frozenset({PERM_FINANCE_READ, PERM_DASHBOARD_READ})

TOOL_NAME = re.compile(r"[a-z][a-z0-9_]{2,63}")  # also valid as a provider tool name


class ToolInput(BaseModel):
    """Base for tool arguments. Unknown fields are an error, never silently dropped."""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True, slots=True)
class ToolContext:
    owner: User
    workflow_id: uuid.UUID
    step_seq: int
    idempotency_key: str


ToolHandler = Callable[[ToolContext, Any], Mapping[str, Any]]
ToolDescriber = Callable[[ToolContext, Any], str]


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    input_model: type[ToolInput]
    handler: ToolHandler
    permission: str
    mutating: bool = False
    # A sensitive tool can never be started or approved by voice (docs/01 section 6.6).
    sensitive: bool = False
    # The result contains text an outsider can influence (names, descriptions, mail).
    untrusted_result: bool = False
    # Plain-language summary of exactly what an approval would do. Required when mutating.
    describe: ToolDescriber | None = None
    timeout_seconds: int = 20

    def __post_init__(self) -> None:
        if not TOOL_NAME.fullmatch(self.name):
            raise ValueError(f"Invalid tool name {self.name!r}")
        if not self.description.strip():
            raise ValueError(f"Tool {self.name} needs a description")
        if self.permission not in ALL_PERMISSIONS:
            raise ValueError(f"Tool {self.name} uses unknown permission {self.permission!r}")
        if self.input_model.model_config.get("extra") != "forbid":
            raise ValueError(f"Tool {self.name} must forbid extra input fields")
        if self.mutating and self.describe is None:
            raise ValueError(f"Mutating tool {self.name} must say what an approval would do")
        if self.mutating != self.permission.endswith(".write"):
            raise ValueError(f"Tool {self.name}: write permission and mutating must agree")

    def input_schema(self) -> dict[str, Any]:
        return self.input_model.model_json_schema()
