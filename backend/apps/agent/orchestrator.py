"""The agent loop: one workflow, driven by one worker holding its lease.

Everything the model says is a proposal. Each proposed call is checked in this order:
known tool, valid arguments, policy, then (for changes) an approval bound to the exact action.
State is persisted after every step, so a restart resumes from the database, never from memory.

Limits (threat T20): LLM turns, tokens, wall-clock deadline and one repair attempt for a
malformed answer. Cancellation is checked before each model call and before each tool call; a
call already running finishes and is recorded (SRS-AGT-07).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from enum import Enum
from typing import Any

import structlog
from django.db import transaction
from django.utils import timezone
from pydantic import ValidationError as PydanticValidationError

from apps.approvals import services as approval_services
from apps.approvals.errors import (
    ApprovalExpiredError,
    ApprovalIntegrityError,
    ApprovalNotApprovedError,
)
from apps.approvals.hashing import build_action_payload
from apps.approvals.models import Approval, ApprovalState
from apps.audit.models import AuditActor
from apps.audit.recorder import record
from apps.conversations.models import Message, MessageRole, MessageStatus
from apps.workflows import services as wf_services
from apps.workflows.models import StepState, Workflow, WorkflowStep

from . import recovery
from .budgets import Budget, Usage, exceeded
from .llm.base import (
    LLMClient,
    LLMOutputError,
    LLMResponse,
    LLMTimeout,
    LLMUnavailable,
    ToolCall,
)
from .llm.factory import get_llm_client
from .planner import build_request, format_result
from .policy import Origin, PolicyContext, Verdict, decide
from .services.executor import execute_tool
from .services.lifecycle import finalize_cancel
from .services.permissions import granted_permissions
from .state_machine import TERMINAL, WorkflowState
from .tools.base import Tool, ToolContext, ToolInput
from .tools.registry import ToolRegistry, default_registry
from .untrusted import sanitize_display

logger = structlog.get_logger(__name__)

MAX_CALLS_PER_TURN = 4
MAX_ANSWER_CHARS = 8000
_OPEN_STEPS = [StepState.PENDING, StepState.AWAITING_APPROVAL, StepState.RUNNING]

Clock = Callable[[], datetime]


class _Next(Enum):
    CONTINUE = "continue"
    STOP = "stop"


def run_workflow(
    workflow_id: uuid.UUID,
    *,
    llm: LLMClient | None = None,
    registry: ToolRegistry | None = None,
    now_fn: Clock = timezone.now,
) -> None:
    """Drive a workflow until it finishes or has to wait for a person. Never raises."""
    token = wf_services.acquire_lease(workflow_id, now=now_fn())
    if token is None:
        return  # someone else is driving it, or it is finished
    try:
        _Driver(workflow_id, token, llm, registry or default_registry(), now_fn).drive()
    except Exception:
        logger.exception("workflow_crashed", workflow_id=str(workflow_id))
        try:
            _fail(workflow_id, "internal_error", "Something went wrong. Please try again.")
        except Exception:
            logger.exception("workflow_fail_record_crashed", workflow_id=str(workflow_id))
    finally:
        wf_services.release_lease(workflow_id, token)


def _fail(workflow_id: uuid.UUID, code: str, message: str, *, now: datetime | None = None) -> None:
    moment = now or timezone.now()
    with transaction.atomic():
        workflow = Workflow.objects.select_for_update().get(pk=workflow_id)
        if WorkflowState(workflow.state) in TERMINAL:
            return
        workflow.steps.filter(state__in=_OPEN_STEPS).update(
            state=StepState.CANCELLED, finished_at=moment, is_error=True
        )
        approval_services.cancel_for_workflow(workflow.pk)
        Message.objects.create(
            owner_id=workflow.owner_id,
            conversation_id=workflow.conversation_id,
            role=MessageRole.SYSTEM_NOTE,
            content=message,
            status=MessageStatus.FAILED,
        )
        wf_services.transition(
            workflow.pk,
            WorkflowState.FAILED,
            error_code=code,
            error_message=message,
            now=moment,
        )


def _validation_text(exc: PydanticValidationError) -> str:
    """Field paths and messages only: the rejected input value is never echoed back."""
    parts = [
        f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}" for e in exc.errors()
    ]
    return "Invalid arguments. " + "; ".join(parts[:5])


def _normalized_args(tool: Tool | None, raw: dict[str, Any]) -> dict[str, Any]:
    """The arguments as they were hashed when the approval was requested: validated, with the
    tool's defaults filled in. Arguments that no longer validate are returned untouched, so
    the comparison fails and the approval is refused."""
    if tool is None:
        return raw
    try:
        return tool.input_model.model_validate(raw).model_dump(mode="json")
    except PydanticValidationError:
        return raw


class _Driver:
    def __init__(
        self,
        workflow_id: uuid.UUID,
        lease: uuid.UUID,
        llm: LLMClient | None,
        registry: ToolRegistry,
        now_fn: Clock,
    ) -> None:
        self.workflow_id = workflow_id
        self.lease = lease
        self.llm = llm
        self.registry = registry
        self.now_fn = now_fn
        self.budget = Budget.from_settings()

    # -- loop --------------------------------------------------------------------------

    def drive(self) -> None:
        while True:
            now = self.now_fn()
            if not wf_services.renew_lease(self.workflow_id, self.lease, now=now):
                return  # lease lost: another worker owns it now
            workflow = Workflow.objects.select_related("owner", "trigger_message").get(
                pk=self.workflow_id
            )
            state = WorkflowState(workflow.state)
            if state in TERMINAL:
                return
            if workflow.cancel_requested_at is not None:
                finalize_cancel(workflow.pk)
                return
            if state in {WorkflowState.AWAITING_CLARIFICATION, WorkflowState.NEEDS_REVIEW}:
                return
            if state is WorkflowState.AWAITING_APPROVAL:
                if self._resume_after_approval(workflow, now) is _Next.STOP:
                    return
                continue
            if state is WorkflowState.CREATED:
                wf_services.transition(workflow.pk, WorkflowState.PLANNING, now=now)
                continue

            recovery.settle_interrupted_steps(workflow, self.registry, now=now)
            workflow.refresh_from_db()
            if WorkflowState(workflow.state) is WorkflowState.NEEDS_REVIEW:
                return
            pending = list(workflow.steps.filter(state=StepState.PENDING).order_by("seq"))
            if pending:
                if self._run_steps(workflow, pending, now) is _Next.STOP:
                    return
                continue
            if state is WorkflowState.RUNNING:
                wf_services.transition(workflow.pk, WorkflowState.PLANNING, now=now)
                continue
            if self._llm_turn(workflow, now) is _Next.STOP:
                return

    # -- model turn --------------------------------------------------------------------

    def _usage(self, workflow: Workflow) -> Usage:
        return Usage(
            llm_turns=workflow.llm_turns,
            tokens_in=workflow.tokens_in,
            tokens_out=workflow.tokens_out,
            started_at=workflow.started_at or workflow.created_at,
        )

    def _llm_turn(self, workflow: Workflow, now: datetime) -> _Next:
        reason = exceeded(self.budget, self._usage(workflow), now)
        if reason is not None:
            _fail(
                workflow.pk,
                f"budget_{reason}",
                "This took more effort than allowed, so I stopped.",
                now=now,
            )
            return _Next.STOP
        owner = workflow.owner
        steps = list(workflow.steps.order_by("seq"))
        request = build_request(
            workflow=workflow,
            registry=self.registry,
            steps=steps,
            now=now,
            zone_name=owner.timezone,
            currency=owner.default_currency,
        )
        try:
            client = self.llm or get_llm_client()
            response = client.complete(request)
        except LLMTimeout:
            _fail(workflow.pk, "llm_timeout", "The assistant took too long to answer.", now=now)
            return _Next.STOP
        except LLMUnavailable:
            _fail(
                workflow.pk, "llm_unavailable", "The assistant is unavailable right now.", now=now
            )
            return _Next.STOP
        except LLMOutputError:
            return self._repair(workflow, now, tokens=(0, 0))

        wf_services.add_usage(
            workflow.pk,
            tokens_in=response.usage.input_tokens,
            tokens_out=response.usage.output_tokens,
            turns=1,
        )
        calls = self._valid_calls(response)
        if calls is None:
            return self._repair(workflow, now, tokens=None)
        if not calls:
            self._finish(workflow, response, now)
            return _Next.STOP
        self._record_calls(workflow, response, calls, now)
        return _Next.CONTINUE

    def _repair(
        self, workflow: Workflow, now: datetime, *, tokens: tuple[int, int] | None
    ) -> _Next:
        if tokens is not None:
            wf_services.add_usage(workflow.pk, turns=1)
        fresh = Workflow.objects.get(pk=workflow.pk)
        if fresh.repairs_used >= self.budget.max_repairs:
            _fail(workflow.pk, "llm_bad_output", "I could not produce a usable answer.", now=now)
            return _Next.STOP
        wf_services.add_usage(workflow.pk, repairs=1)
        return _Next.CONTINUE

    @staticmethod
    def _valid_calls(response: LLMResponse) -> list[ToolCall] | None:
        """None means the answer is unusable: empty, or call ids repeated or missing."""
        calls = list(response.tool_calls)
        if not calls:
            return [] if response.text.strip() else None
        ids = [c.id for c in calls]
        if len(set(ids)) != len(ids) or any(not i or len(i) > 128 for i in ids):
            return None
        return calls

    def _finish(self, workflow: Workflow, response: LLMResponse, now: datetime) -> None:
        with transaction.atomic():
            answer = Message.objects.create(
                owner_id=workflow.owner_id,
                conversation_id=workflow.conversation_id,
                role=MessageRole.ASSISTANT,
                content=response.text.strip()[:MAX_ANSWER_CHARS],
                token_usage={
                    "in": response.usage.input_tokens,
                    "out": response.usage.output_tokens,
                },
            )
            wf_services.transition(
                workflow.pk, WorkflowState.SUCCEEDED, answer_message=answer, now=now
            )

    def _record_calls(
        self, workflow: Workflow, response: LLMResponse, calls: list[ToolCall], now: datetime
    ) -> None:
        last = workflow.steps.order_by("-seq").values_list("seq", flat=True).first() or 0
        turn = workflow.llm_turns + 1
        with transaction.atomic():
            for index, call in enumerate(calls):
                skipped = index >= MAX_CALLS_PER_TURN
                WorkflowStep.objects.create(
                    owner_id=workflow.owner_id,
                    workflow=workflow,
                    seq=last + index + 1,
                    turn=turn,
                    tool_call_id=call.id,
                    tool_name=call.name[:64],
                    args=call.arguments,
                    assistant_text=response.text if index == 0 else "",
                    state=StepState.SKIPPED if skipped else StepState.PENDING,
                    result_for_model=(
                        f"Not run: at most {MAX_CALLS_PER_TURN} calls are allowed per turn."
                        if skipped
                        else ""
                    ),
                    is_error=skipped,
                    finished_at=now if skipped else None,
                )
            wf_services.transition(workflow.pk, WorkflowState.RUNNING, now=now)

    # -- tool steps --------------------------------------------------------------------

    def _policy_context(self, workflow: Workflow) -> PolicyContext:
        fresh = Workflow.objects.only("tainted").get(pk=workflow.pk)
        return PolicyContext(
            owner_active=workflow.owner.is_active,
            granted_permissions=granted_permissions(workflow.owner),
            origin=Origin(workflow.origin),
            tainted=fresh.tainted,
        )

    def _finish_step(
        self,
        step: WorkflowStep,
        state: StepState,
        text: str,
        now: datetime,
        *,
        code: str = "",
    ) -> None:
        WorkflowStep.objects.filter(pk=step.pk).update(
            state=state,
            result_for_model=text,
            is_error=state is not StepState.SUCCEEDED,
            error_code=code,
            finished_at=now,
        )

    def _run_steps(self, workflow: Workflow, pending: list[WorkflowStep], now: datetime) -> _Next:
        for step in pending:
            if Workflow.objects.filter(pk=workflow.pk, cancel_requested_at__isnull=False).exists():
                return _Next.CONTINUE  # the loop head finalizes the cancellation
            now = self.now_fn()
            wf_services.renew_lease(workflow.pk, self.lease, now=now)
            tool = self.registry.get(step.tool_name)
            if tool is None:
                self._bad_call(workflow, step, "unknown_tool", "Error: no such tool.", now)
                continue
            try:
                args = tool.input_model.model_validate(step.args)
            except PydanticValidationError as exc:
                self._bad_call(workflow, step, "invalid_arguments", _validation_text(exc), now)
                continue
            decision = decide(tool, args.model_dump(mode="json"), self._policy_context(workflow))
            if decision.verdict is Verdict.DENY:
                record(
                    "agent.tool_denied",
                    owner_id=workflow.owner_id,
                    actor=AuditActor.AGENT,
                    target_type="workflow",
                    target_id=workflow.pk,
                    detail={"tool": tool.name, "reason": decision.reason},
                )
                self._finish_step(
                    step, StepState.DENIED, f"Denied: {decision.message}", now, code=decision.reason
                )
                continue
            if decision.verdict is Verdict.REQUIRE_APPROVAL or tool.mutating:
                # `or tool.mutating` is defence in depth: no path runs a change without approval.
                self._request_approval(workflow, step, tool, args, now)
                return _Next.STOP
            self._execute(workflow, step, tool, args, now)
        return _Next.CONTINUE

    def _bad_call(
        self, workflow: Workflow, step: WorkflowStep, code: str, text: str, now: datetime
    ) -> None:
        self._finish_step(step, StepState.FAILED, text, now, code=code)
        fresh = Workflow.objects.get(pk=workflow.pk)
        if fresh.repairs_used >= self.budget.max_repairs:
            _fail(workflow.pk, "invalid_tool_calls", "I could not make a valid request.", now=now)
            return
        wf_services.add_usage(workflow.pk, repairs=1)

    def _execute(
        self,
        workflow: Workflow,
        step: WorkflowStep,
        tool: Tool,
        args: ToolInput,
        now: datetime,
    ) -> None:
        WorkflowStep.objects.filter(pk=step.pk).update(state=StepState.RUNNING, started_at=now)
        ctx = ToolContext(
            owner=workflow.owner,
            workflow_id=workflow.pk,
            step_seq=step.seq,
            idempotency_key=f"{workflow.pk}:{step.seq}",
        )
        outcome = execute_tool(tool, args, ctx)
        done = self.now_fn()
        if outcome.ok and outcome.result is not None:
            if tool.untrusted_result:
                wf_services.mark_tainted(workflow.pk)
            text = format_result(tool, workflow_id=workflow.pk, seq=step.seq, result=outcome.result)
            self._finish_step(step, StepState.SUCCEEDED, text, done)
        else:
            self._finish_step(
                step,
                StepState.FAILED,
                f"Error: {sanitize_display(outcome.message, 300)}",
                done,
                code=outcome.error_code,
            )

    # -- approvals ---------------------------------------------------------------------

    def _request_approval(
        self,
        workflow: Workflow,
        step: WorkflowStep,
        tool: Tool,
        args: ToolInput,
        now: datetime,
    ) -> None:
        ctx = ToolContext(
            owner=workflow.owner,
            workflow_id=workflow.pk,
            step_seq=step.seq,
            idempotency_key=f"{workflow.pk}:{step.seq}",
        )
        summary = sanitize_display(
            tool.describe(ctx, args) if tool.describe is not None else tool.name, 300
        )
        tainted = Workflow.objects.only("tainted").get(pk=workflow.pk).tainted
        with transaction.atomic():
            WorkflowStep.objects.filter(pk=step.pk).update(state=StepState.AWAITING_APPROVAL)
            step.refresh_from_db()
            approval_services.create_for_step(
                workflow=workflow,
                step=step,
                args=args.model_dump(mode="json"),
                summary=summary,
                tainted=tainted,
                now=now,
            )
            # Later calls of the same turn wait: the owner decides one action at a time.
            workflow.steps.filter(state=StepState.PENDING).update(
                state=StepState.SKIPPED,
                is_error=True,
                finished_at=now,
                result_for_model="Not run: an earlier action in this turn is waiting for approval.",
            )
            wf_services.transition(workflow.pk, WorkflowState.AWAITING_APPROVAL, now=now)

    def _resume_after_approval(self, workflow: Workflow, now: datetime) -> _Next:
        approval_services.expire_due(now, workflow_id=workflow.pk)
        step = workflow.steps.filter(state=StepState.AWAITING_APPROVAL).first()
        approval = Approval.objects.filter(workflow=workflow).order_by("-created_at").first()
        if step is None or approval is None:
            _fail(workflow.pk, "approval_missing", "An approval could not be found.", now=now)
            return _Next.STOP
        state = ApprovalState(approval.state)
        if state is ApprovalState.PENDING:
            return _Next.STOP
        if state is ApprovalState.APPROVED:
            return self._run_approved(workflow, step, approval, now)
        if state is ApprovalState.REJECTED:
            self._decline(workflow, step, StepState.REJECTED, "rejected", now)
            return _Next.CONTINUE
        if state is ApprovalState.EXPIRED:
            self._decline(workflow, step, StepState.EXPIRED, "expired", now)
            return _Next.CONTINUE
        # consumed or cancelled while the workflow still waits: state disagrees, stop for review
        with transaction.atomic():
            self._finish_step(
                step,
                StepState.FAILED,
                "Error: the approval state was inconsistent.",
                now,
                code="approval_inconsistent",
            )
            wf_services.transition(
                workflow.pk,
                WorkflowState.NEEDS_REVIEW,
                error_code="approval_inconsistent",
                error_message="An approval was in an unexpected state.",
                now=now,
            )
        return _Next.STOP

    def _decline(
        self, workflow: Workflow, step: WorkflowStep, state: StepState, word: str, now: datetime
    ) -> None:
        text = (
            "The owner rejected this action. Nothing was changed."
            if state is StepState.REJECTED
            else "The approval expired before it was used. Nothing was changed."
        )
        with transaction.atomic():
            self._finish_step(step, state, text, now, code=f"approval_{word}")
            wf_services.transition(workflow.pk, WorkflowState.PLANNING, now=now)

    def _run_approved(
        self, workflow: Workflow, step: WorkflowStep, approval: Approval, now: datetime
    ) -> _Next:
        tool = self.registry.get(step.tool_name)
        expected = build_action_payload(
            owner_id=workflow.owner_id,
            workflow_id=workflow.pk,
            step_seq=step.seq,
            tool_name=step.tool_name,
            args=_normalized_args(tool, step.args),
        )
        try:
            with transaction.atomic():
                approval_services.consume(approval.pk, expected_payload=expected, now=now)
                # Spending the approval and starting the step commit together, so a crash
                # cannot leave a used approval with a step that looks unstarted.
                WorkflowStep.objects.filter(pk=step.pk).update(
                    state=StepState.RUNNING, started_at=now
                )
                wf_services.transition(workflow.pk, WorkflowState.RUNNING, now=now)
        except (ApprovalExpiredError, ApprovalNotApprovedError, ApprovalIntegrityError) as exc:
            self._decline(workflow, step, StepState.EXPIRED, type(exc).__name__.lower(), now)
            return _Next.CONTINUE

        step.refresh_from_db()
        args = self._revalidate(workflow, step, tool, now)
        if args is not None and tool is not None:
            self._execute(workflow, step, tool, args, now)
        return _Next.CONTINUE

    def _revalidate(
        self, workflow: Workflow, step: WorkflowStep, tool: Tool | None, now: datetime
    ) -> ToolInput | None:
        """Approval is necessary, not sufficient: permissions may have changed meanwhile."""
        if tool is None:
            self._finish_step(
                step, StepState.FAILED, "Error: no such tool.", now, code="unknown_tool"
            )
            return None
        try:
            args = tool.input_model.model_validate(step.args)
        except PydanticValidationError:
            self._finish_step(
                step, StepState.FAILED, "Error: invalid arguments.", now, code="invalid_arguments"
            )
            return None
        decision = decide(tool, args.model_dump(mode="json"), self._policy_context(workflow))
        if decision.verdict is Verdict.DENY:
            self._finish_step(
                step, StepState.DENIED, f"Denied: {decision.message}", now, code=decision.reason
            )
            return None
        return args
