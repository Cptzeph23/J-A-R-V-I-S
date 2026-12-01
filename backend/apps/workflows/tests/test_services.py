from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.agent.state_machine import InvalidTransition, WorkflowState
from apps.audit.models import AuditEntry
from apps.conversations.models import Message
from apps.workflows import services
from apps.workflows.errors import WorkflowActiveError
from apps.workflows.models import Workflow
from tests.agent_fixtures import start
from tests.factories import UserFactory

pytestmark = pytest.mark.django_db


def test_one_active_workflow_per_conversation():
    owner = UserFactory()
    workflow = start(owner)
    message = Message.objects.create(
        owner=owner, conversation=workflow.conversation, role="user", content="again"
    )
    with pytest.raises(WorkflowActiveError):
        services.create_workflow(
            owner=owner, conversation=workflow.conversation, trigger_message=message, origin="text"
        )


def test_new_run_allowed_once_the_previous_finished():
    owner = UserFactory()
    workflow = start(owner)
    services.transition(workflow.pk, WorkflowState.CANCELLED)
    message = Message.objects.create(
        owner=owner, conversation=workflow.conversation, role="user", content="next"
    )
    second = services.create_workflow(
        owner=owner, conversation=workflow.conversation, trigger_message=message, origin="text"
    )
    assert second.pk != workflow.pk


def test_illegal_transition_is_refused_and_audited():
    owner = UserFactory()
    workflow = start(owner)
    with pytest.raises(InvalidTransition):
        services.transition(workflow.pk, WorkflowState.SUCCEEDED)
    workflow.refresh_from_db()
    assert workflow.state == "created"
    assert AuditEntry.objects.filter(action="agent.invalid_transition").count() == 1


def test_terminal_state_is_final():
    owner = UserFactory()
    workflow = start(owner)
    services.transition(workflow.pk, WorkflowState.CANCELLED)
    with pytest.raises(InvalidTransition):
        services.transition(workflow.pk, WorkflowState.PLANNING)
    workflow.refresh_from_db()
    assert workflow.finished_at is not None


def test_lease_is_exclusive_renewable_and_expires():
    owner = UserFactory()
    workflow = start(owner)
    now = timezone.now()
    first = services.acquire_lease(workflow.pk, now=now)
    assert first is not None
    assert services.acquire_lease(workflow.pk, now=now + timedelta(seconds=5)) is None
    assert services.renew_lease(workflow.pk, first, now=now + timedelta(seconds=5))
    later = now + timedelta(seconds=5 + 91)
    second = services.acquire_lease(workflow.pk, now=later)
    assert second is not None
    assert second != first
    assert not services.renew_lease(workflow.pk, first, now=later)
    services.release_lease(workflow.pk, first)  # a stale holder cannot release the new lease
    assert Workflow.objects.get(pk=workflow.pk).lease_token == second


def test_lease_not_granted_for_finished_workflow():
    owner = UserFactory()
    workflow = start(owner)
    services.transition(workflow.pk, WorkflowState.CANCELLED)
    assert services.acquire_lease(workflow.pk, now=timezone.now()) is None


def test_usage_accumulates_and_taint_sticks():
    owner = UserFactory()
    workflow = start(owner)
    services.add_usage(workflow.pk, tokens_in=10, tokens_out=5, turns=1)
    services.add_usage(workflow.pk, tokens_in=1, repairs=1)
    services.mark_tainted(workflow.pk)
    workflow.refresh_from_db()
    assert (workflow.tokens_in, workflow.tokens_out, workflow.llm_turns, workflow.repairs_used) == (
        11,
        5,
        1,
        1,
    )
    assert workflow.tainted is True
