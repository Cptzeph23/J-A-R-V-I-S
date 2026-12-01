from __future__ import annotations

from typing import Any

from django.db import models

from apps.common.models import OwnedModel
from apps.devices.models import Device
from apps.workflows.models import Workflow, WorkflowStep


class ApprovalState(models.TextChoices):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CONSUMED = "consumed"
    CANCELLED = "cancelled"


class Approval(OwnedModel):
    """Permission for exactly one action, bound by hash, valid once, for a short time."""

    workflow = models.ForeignKey(Workflow, on_delete=models.CASCADE, related_name="approvals")
    step = models.OneToOneField(WorkflowStep, on_delete=models.CASCADE, related_name="approval")
    tool_name = models.CharField(max_length=64)
    action_payload: Any = models.JSONField()
    payload_sha256 = models.CharField(max_length=64)
    # Plain-language description of what approval would do. May contain outsider-supplied
    # text (a merchant name), so clients must render it as plain text.
    destination_summary = models.CharField(max_length=300)
    tainted = models.BooleanField(default=False)
    state = models.CharField(
        max_length=16, choices=ApprovalState.choices, default=ApprovalState.PENDING
    )
    expires_at = models.DateTimeField()
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_via_device = models.ForeignKey(
        Device, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decision_factor = models.CharField(max_length=16, blank=True, default="")
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "approvals"
        indexes = [
            models.Index(fields=["owner", "state", "expires_at"], name="appr_owner_state_exp_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(state__in=ApprovalState.values), name="appr_state_valid"
            ),
        ]
