from __future__ import annotations

from typing import Any

from django.db import models

from apps.common.models import OwnedModel
from apps.workflows.models import WorkflowStep

from .tools.base import DEFAULT_PERMISSIONS


def default_permissions() -> list[str]:
    return sorted(DEFAULT_PERMISSIONS)


class InvocationStatus(models.TextChoices):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ToolInvocation(OwnedModel):
    """A tool actually executed (or being executed). The unique key is what makes a retry
    return the recorded result instead of running the effect a second time (SRS-AGT-05)."""

    step = models.ForeignKey(
        WorkflowStep, null=True, on_delete=models.SET_NULL, related_name="invocations"
    )
    tool_name = models.CharField(max_length=64)
    idempotency_key = models.CharField(max_length=128)
    args_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=16, choices=InvocationStatus.choices)
    result: Any = models.JSONField(null=True, blank=True)
    error_code = models.CharField(max_length=64, blank=True, default="")
    attempts = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "tool_invocations"
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "tool_name", "idempotency_key"], name="toolinv_owner_tool_key_uniq"
            )
        ]


class AgentSettings(OwnedModel):
    """Per-owner agent configuration. Permissions are least-privilege by default: reads are
    granted, writes must be switched on explicitly."""

    granted_permissions: Any = models.JSONField(default=default_permissions)

    class Meta:
        db_table = "agent_settings"
        constraints = [models.UniqueConstraint(fields=["owner"], name="agentsettings_owner_uniq")]
