"""A workflow is one agent run: the persisted state of handling one user message."""

from __future__ import annotations

from typing import Any

from django.db import models

from apps.agent.state_machine import TERMINAL, WorkflowState
from apps.common.models import OwnedModel
from apps.conversations.models import Conversation, Message

STATE_CHOICES = [(s.value, s.value) for s in WorkflowState]
_TERMINAL_VALUES = sorted(s.value for s in TERMINAL)


class WorkflowOrigin(models.TextChoices):
    TEXT = "text"
    VOICE = "voice"
    SYSTEM = "system"


class Workflow(OwnedModel):
    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="workflows"
    )
    trigger_message = models.ForeignKey(
        Message, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    answer_message = models.ForeignKey(
        Message, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    goal = models.CharField(max_length=500, blank=True, default="")
    state = models.CharField(max_length=32, choices=STATE_CHOICES, default=WorkflowState.CREATED)
    origin = models.CharField(max_length=8, choices=WorkflowOrigin.choices)
    # External content has entered this run's context (shown on approvals).
    tainted = models.BooleanField(default=False)

    lease_token = models.UUIDField(null=True, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    cancel_requested_at = models.DateTimeField(null=True, blank=True)

    llm_turns = models.PositiveIntegerField(default=0)
    tokens_in = models.PositiveIntegerField(default=0)
    tokens_out = models.PositiveIntegerField(default=0)
    repairs_used = models.PositiveIntegerField(default=0)

    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    # Stable machine code plus a short message that is safe to show the owner.
    error_code = models.CharField(max_length=64, blank=True, default="")
    error_message = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        db_table = "workflows"
        indexes = [
            models.Index(fields=["owner", "state"], name="wf_owner_state_idx"),
            models.Index(fields=["state", "lease_expires_at"], name="wf_state_lease_idx"),
            models.Index(fields=["owner", "-created_at"], name="wf_owner_created_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(state__in=[s.value for s in WorkflowState]),
                name="wf_state_valid",
            ),
            # One live workflow per conversation: a second message cannot interleave with a
            # run that is still working or waiting for approval.
            models.UniqueConstraint(
                fields=["conversation"],
                condition=~models.Q(state__in=_TERMINAL_VALUES),
                name="wf_one_active_per_conversation",
            ),
        ]

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out


class StepState(models.TextChoices):
    PENDING = "pending"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DENIED = "denied"  # policy refused it
    REJECTED = "rejected"  # the owner declined the approval
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"  # not run because an earlier call in the same turn needed approval


class WorkflowStep(OwnedModel):
    """One tool call the model proposed, with everything needed to rebuild the conversation."""

    workflow = models.ForeignKey(Workflow, on_delete=models.CASCADE, related_name="steps")
    seq = models.PositiveIntegerField()
    turn = models.PositiveIntegerField()  # which LLM turn proposed it
    tool_call_id = models.CharField(max_length=128)
    tool_name = models.CharField(max_length=64)
    args: Any = models.JSONField(default=dict)
    # Assistant text that accompanied the call (first call of a turn only).
    assistant_text = models.TextField(blank=True, default="")
    state = models.CharField(max_length=24, choices=StepState.choices, default=StepState.PENDING)
    # Exactly what the model is shown as the result (already serialized and, where needed,
    # wrapped as untrusted), so the conversation can be rebuilt after a restart.
    result_for_model = models.TextField(blank=True, default="")
    is_error = models.BooleanField(default=False)
    error_code = models.CharField(max_length=64, blank=True, default="")
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "workflow_steps"
        constraints = [
            models.UniqueConstraint(fields=["workflow", "seq"], name="wfstep_workflow_seq_uniq"),
        ]
        indexes = [models.Index(fields=["workflow", "turn"], name="wfstep_workflow_turn_idx")]
