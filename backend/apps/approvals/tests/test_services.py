from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.approvals import services
from apps.approvals.errors import (
    ApprovalExpiredError,
    ApprovalIntegrityError,
    ApprovalNotApprovedError,
    ApprovalNotPendingError,
)
from apps.approvals.hashing import build_action_payload
from apps.approvals.models import Approval, ApprovalState
from apps.audit.models import AuditEntry
from tests.agent_fixtures import decide, pending_approval
from tests.factories import DeviceFactory, UserFactory

pytestmark = pytest.mark.django_db


def _expected(approval: Approval):
    step = approval.step
    return build_action_payload(
        owner_id=approval.owner_id,
        workflow_id=approval.workflow_id,
        step_seq=step.seq,
        tool_name=step.tool_name,
        args=step.args,
    )


def test_approval_binds_owner_workflow_step_tool_and_args():
    approval = pending_approval(UserFactory())
    assert approval.action_payload == _expected(approval)
    assert len(approval.payload_sha256) == 64
    assert approval.expires_at > timezone.now()


def test_wrong_hash_or_factor_is_refused_and_changes_nothing():
    owner = UserFactory()
    approval = pending_approval(owner)
    with pytest.raises(ValidationError):
        decide(owner, approval, echoed_sha256="0" * 64)
    with pytest.raises(ValidationError):
        decide(owner, approval, factor="voice")
    approval.refresh_from_db()
    assert approval.state == ApprovalState.PENDING


def test_only_the_owner_can_decide():
    approval = pending_approval(UserFactory())
    stranger = UserFactory()
    with pytest.raises(Exception) as info:  # noqa: PT011 - NotFound; the type is the contract
        decide(stranger, approval, device=DeviceFactory(owner=stranger))
    assert info.value.__class__.__name__ == "NotFound"


def test_approval_is_single_use():
    owner = UserFactory()
    approval = pending_approval(owner)
    decide(owner, approval)
    services.consume(approval.pk, expected_payload=_expected(approval), now=timezone.now())
    with pytest.raises(ApprovalNotApprovedError):
        services.consume(approval.pk, expected_payload=_expected(approval), now=timezone.now())


def test_pending_approval_cannot_be_consumed():
    approval = pending_approval(UserFactory())
    with pytest.raises(ApprovalNotApprovedError):
        services.consume(approval.pk, expected_payload=_expected(approval), now=timezone.now())


def test_consume_refuses_a_changed_action_and_audits():
    owner = UserFactory()
    approval = pending_approval(owner)
    decide(owner, approval)
    tampered = {**_expected(approval), "args": {"transaction_id": "x", "category_id": "y"}}
    with pytest.raises(ApprovalIntegrityError):
        services.consume(approval.pk, expected_payload=tampered, now=timezone.now())
    assert AuditEntry.objects.filter(action="approval.integrity_failure").exists()
    approval.refresh_from_db()
    assert approval.state == ApprovalState.APPROVED


def test_consume_refuses_an_edited_approval_row():
    owner = UserFactory()
    approval = pending_approval(owner)
    decide(owner, approval)
    Approval.objects.filter(pk=approval.pk).update(
        action_payload={**approval.action_payload, "tool": "other_tool"}
    )
    with pytest.raises(ApprovalIntegrityError):
        services.consume(approval.pk, expected_payload=_expected(approval), now=timezone.now())


def test_consume_after_expiry_expires_it():
    owner = UserFactory()
    approval = pending_approval(owner)
    decide(owner, approval)
    with pytest.raises(ApprovalExpiredError):
        services.consume(
            approval.pk,
            expected_payload=_expected(approval),
            now=timezone.now() + timedelta(hours=2),
        )
    approval.refresh_from_db()
    assert approval.state == ApprovalState.EXPIRED


def test_decision_is_idempotent_but_cannot_be_reversed():
    owner = UserFactory()
    approval = pending_approval(owner)
    decide(owner, approval)
    assert decide(owner, approval).state == ApprovalState.APPROVED
    with pytest.raises(ApprovalNotPendingError):
        decide(owner, approval, "reject")


def test_expire_due_returns_workflows_once():
    owner = UserFactory()
    approval = pending_approval(owner)
    later = timezone.now() + timedelta(hours=2)
    assert services.expire_due(later) == [approval.workflow_id]
    assert services.expire_due(later) == []


def test_decision_is_audited_with_the_deciding_device():
    owner = UserFactory()
    approval = pending_approval(owner)
    device = DeviceFactory(owner=owner)
    decide(owner, approval, device=device)
    entry = AuditEntry.objects.filter(target_id=approval.pk).latest("occurred_at")
    assert entry.action.startswith("approval.")
    assert entry.device_id == device.pk
