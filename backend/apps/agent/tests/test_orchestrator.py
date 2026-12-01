"""Agent loop behaviour with a scripted model: reads, approvals, limits, failures."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.agent.llm.base import LLMOutputError, LLMTimeout, LLMUnavailable
from apps.agent.llm.fake import call, say
from apps.agent.models import InvocationStatus, ToolInvocation
from apps.agent.orchestrator import run_workflow
from apps.approvals.models import Approval, ApprovalState
from apps.conversations.models import Message, MessageRole
from apps.workflows.models import StepState, Workflow
from tests.agent_fixtures import allow_writes, decide, drive, start
from tests.factories import CategoryFactory, TransactionFactory, UserFactory

pytestmark = pytest.mark.django_db

SET_CATEGORY = "finance_set_transaction_category"


def _setup_tx(owner):
    tx = TransactionFactory(owner=owner)
    category = CategoryFactory(owner=owner)
    return tx, category


def test_read_tool_then_answer():
    owner = UserFactory()
    wf = start(owner, "what categories do I have?")
    llm = drive(wf, [call("finance_list_categories"), say("You have none yet.")])
    assert wf.state == "succeeded"
    assert wf.answer_message is not None
    assert wf.answer_message.content == "You have none yet."
    step = wf.steps.get()
    assert step.state == StepState.SUCCEEDED
    assert step.tool_name == "finance_list_categories"
    assert wf.llm_turns == 2
    assert wf.tokens > 0
    assert llm.remaining == 0
    # second request carries the tool result back to the model
    assert llm.requests[1].messages[-1].tool_results[0].call_id == step.tool_call_id


def test_plain_answer_without_tools():
    owner = UserFactory()
    wf = start(owner)
    drive(wf, [say("Hi.")])
    assert wf.state == "succeeded"
    assert Message.objects.filter(role=MessageRole.ASSISTANT).count() == 1


def test_mutation_waits_for_approval_and_changes_nothing_until_approved():
    owner = UserFactory()
    allow_writes(owner)
    tx, category = _setup_tx(owner)
    wf = start(owner, "categorize it")
    args = {"transaction_id": str(tx.pk), "category_id": str(category.pk)}
    drive(wf, [call(SET_CATEGORY, args)])
    assert wf.state == "awaiting_approval"
    tx.refresh_from_db()
    assert tx.category_id is None
    approval = Approval.objects.get(workflow=wf)
    assert approval.state == ApprovalState.PENDING
    assert "Test purchase" in approval.destination_summary
    assert not ToolInvocation.objects.exists()

    decide(owner, approval)
    llm = drive(wf, [say("Done.")])
    tx.refresh_from_db()
    assert tx.category_id == category.pk
    assert wf.state == "succeeded"
    assert ToolInvocation.objects.filter(status=InvocationStatus.SUCCEEDED).count() == 1
    approval.refresh_from_db()
    assert approval.state == ApprovalState.CONSUMED
    assert "category_id" in llm.requests[0].messages[-1].tool_results[0].content


def test_waiting_workflow_does_not_call_the_model_again():
    owner = UserFactory()
    allow_writes(owner)
    tx, category = _setup_tx(owner)
    wf = start(owner)
    drive(wf, [call(SET_CATEGORY, {"transaction_id": str(tx.pk), "category_id": str(category.pk)})])
    llm = drive(wf, [])  # empty script: any model call would raise
    assert wf.state == "awaiting_approval"
    assert llm.requests == []


def test_rejected_approval_changes_nothing_and_model_is_told():
    owner = UserFactory()
    allow_writes(owner)
    tx, category = _setup_tx(owner)
    wf = start(owner)
    drive(wf, [call(SET_CATEGORY, {"transaction_id": str(tx.pk), "category_id": str(category.pk)})])
    decide(owner, Approval.objects.get(workflow=wf), "reject")
    llm = drive(wf, [say("Okay, left it alone.")])
    tx.refresh_from_db()
    assert tx.category_id is None
    assert wf.state == "succeeded"
    assert wf.steps.get().state == StepState.REJECTED
    assert "rejected" in llm.requests[0].messages[-1].tool_results[0].content


def test_expired_approval_is_not_executed():
    owner = UserFactory()
    allow_writes(owner)
    tx, category = _setup_tx(owner)
    wf = start(owner)
    drive(wf, [call(SET_CATEGORY, {"transaction_id": str(tx.pk), "category_id": str(category.pk)})])
    approval = Approval.objects.get(workflow=wf)
    decide(owner, approval)
    later = lambda: timezone.now() + timedelta(hours=1)  # noqa: E731
    drive(wf, [say("It expired.")], now_fn=later)
    tx.refresh_from_db()
    assert tx.category_id is None
    assert wf.steps.get().state == StepState.EXPIRED
    assert not ToolInvocation.objects.exists()


def test_edited_step_after_approval_is_refused():
    owner = UserFactory()
    allow_writes(owner)
    tx, category = _setup_tx(owner)
    other = CategoryFactory(owner=owner)
    wf = start(owner)
    drive(wf, [call(SET_CATEGORY, {"transaction_id": str(tx.pk), "category_id": str(category.pk)})])
    decide(owner, Approval.objects.get(workflow=wf))
    step = wf.steps.get()
    step.args = {"transaction_id": str(tx.pk), "category_id": str(other.pk)}
    step.save(update_fields=["args"])
    drive(wf, [say("Could not do it.")])
    tx.refresh_from_db()
    assert tx.category_id is None
    assert not ToolInvocation.objects.exists()


def test_write_without_permission_is_denied_before_any_approval():
    owner = UserFactory()
    tx, category = _setup_tx(owner)
    wf = start(owner)
    llm = drive(
        wf,
        [
            call(SET_CATEGORY, {"transaction_id": str(tx.pk), "category_id": str(category.pk)}),
            say("I am not allowed."),
        ],
    )
    assert wf.state == "succeeded"
    assert not Approval.objects.exists()
    assert wf.steps.get().state == StepState.DENIED
    assert "permission" in llm.requests[1].messages[-1].tool_results[0].content


def test_permission_revoked_while_waiting_blocks_execution():
    owner = UserFactory()
    allow_writes(owner)
    tx, category = _setup_tx(owner)
    wf = start(owner)
    drive(wf, [call(SET_CATEGORY, {"transaction_id": str(tx.pk), "category_id": str(category.pk)})])
    decide(owner, Approval.objects.get(workflow=wf))
    from apps.agent.services import permissions

    permissions.set_permissions(owner, ["finance.read", "dashboard.read"])
    drive(wf, [say("Blocked.")])
    tx.refresh_from_db()
    assert tx.category_id is None
    assert wf.steps.get().state == StepState.DENIED


def test_unknown_tool_gets_one_repair_then_fails():
    owner = UserFactory()
    wf = start(owner)
    drive(wf, [call("no_such_tool"), call("still_no_such_tool")])
    assert wf.state == "failed"
    assert wf.error_code == "invalid_tool_calls"


def test_invalid_arguments_repair_succeeds():
    owner = UserFactory()
    wf = start(owner)
    llm = drive(
        wf,
        [
            call("dashboard_get_calls", {"range": "decade"}),
            call("dashboard_get_calls", {"range": "week"}),
            say("Here."),
        ],
    )
    assert wf.state == "succeeded"
    assert wf.repairs_used == 1
    assert "Invalid arguments" in llm.requests[1].messages[-1].tool_results[0].content
    assert "decade" not in llm.requests[1].messages[-1].tool_results[0].content


def test_extra_argument_is_rejected_not_dropped():
    owner = UserFactory()
    wf = start(owner)
    drive(
        wf,
        [call("finance_list_categories", {"hack": 1}), call("finance_list_categories"), say("ok")],
    )
    assert wf.steps.order_by("seq")[0].error_code == "invalid_arguments"


def test_bad_model_output_is_repaired_once():
    owner = UserFactory()
    wf = start(owner)
    drive(wf, [LLMOutputError("garbled"), say("fine")])
    assert wf.state == "succeeded"
    assert wf.repairs_used == 1
    wf2 = start(owner)
    drive(wf2, [LLMOutputError("a"), LLMOutputError("b")])
    assert wf2.state == "failed"
    assert wf2.error_code == "llm_bad_output"


@pytest.mark.parametrize(
    ("error", "code"),
    [(LLMTimeout("t"), "llm_timeout"), (LLMUnavailable("u"), "llm_unavailable")],
)
def test_provider_failures_fail_the_workflow_with_a_note(error, code):
    owner = UserFactory()
    wf = start(owner)
    drive(wf, [error])
    assert wf.state == "failed"
    assert wf.error_code == code
    assert Message.objects.filter(role=MessageRole.SYSTEM_NOTE).exists()


def test_turn_budget_stops_a_looping_model(settings):
    settings.AGENT_MAX_LLM_TURNS = 3
    owner = UserFactory()
    wf = start(owner)
    drive(wf, [call("finance_list_categories") for _ in range(10)])
    assert wf.state == "failed"
    assert wf.error_code == "budget_max_llm_turns"
    assert wf.llm_turns == 3


def test_token_budget(settings):
    settings.AGENT_MAX_TOKENS_PER_WORKFLOW = 100
    owner = UserFactory()
    wf = start(owner)
    drive(wf, [call("finance_list_categories", tokens=(90, 20)), say("never reached")])
    assert wf.error_code == "budget_max_tokens"


def test_deadline_budget(settings):
    settings.AGENT_WORKFLOW_DEADLINE_SECONDS = 10
    owner = UserFactory()
    wf = start(owner)
    ticks = iter([timezone.now()] * 6 + [timezone.now() + timedelta(seconds=60)] * 50)
    drive(wf, [call("finance_list_categories"), say("late")], now_fn=lambda: next(ticks))
    assert wf.state == "failed"
    assert wf.error_code == "budget_deadline"


def test_extra_calls_in_one_turn_are_skipped_not_run():
    owner = UserFactory()
    wf = start(owner)
    from apps.agent.llm.base import LLMResponse, ToolCall

    many = LLMResponse(
        tool_calls=tuple(ToolCall(f"c{i}", "finance_list_categories", {}) for i in range(6))
    )
    drive(wf, [many, say("done")])
    states = list(wf.steps.order_by("seq").values_list("state", flat=True))
    assert states.count(StepState.SUCCEEDED) == 4
    assert states.count(StepState.SKIPPED) == 2


def test_duplicate_call_ids_are_treated_as_bad_output():
    owner = UserFactory()
    wf = start(owner)
    from apps.agent.llm.base import LLMResponse, ToolCall

    dup = LLMResponse(
        tool_calls=(
            ToolCall("x", "finance_list_categories", {}),
            ToolCall("x", "finance_list_categories", {}),
        )
    )
    drive(wf, [dup, say("ok")])
    assert wf.state == "succeeded"
    assert wf.repairs_used == 1
    assert wf.steps.count() == 0


def test_inactive_owner_is_denied():
    owner = UserFactory()
    wf = start(owner)
    owner.is_active = False
    owner.save()
    drive(wf, [call("finance_list_categories"), say("no")])
    assert wf.steps.get().state == StepState.DENIED


def test_second_worker_cannot_drive_a_leased_workflow():
    owner = UserFactory()
    wf = start(owner)
    from apps.workflows import services

    token = services.acquire_lease(wf.pk, now=timezone.now())
    assert token is not None
    llm = drive(wf, [])
    assert llm.requests == []
    assert wf.state == "created"


def test_unexpected_exception_fails_the_workflow_without_leaking():
    owner = UserFactory()
    wf = start(owner)

    def boom(_request):
        raise RuntimeError("secret detail 12345")

    drive(wf, [boom])
    assert wf.state == "failed"
    assert wf.error_code == "internal_error"
    assert "12345" not in wf.error_message
    assert Workflow.objects.get(pk=wf.pk).lease_token is None


def test_run_twice_is_harmless():
    owner = UserFactory()
    wf = start(owner)
    drive(wf, [say("once")])
    llm = drive(wf, [])
    assert llm.requests == []
    assert wf.state == "succeeded"
    assert Message.objects.filter(role=MessageRole.ASSISTANT).count() == 1


def test_run_workflow_ignores_unknown_ids():
    import uuid

    run_workflow(uuid.uuid4())
