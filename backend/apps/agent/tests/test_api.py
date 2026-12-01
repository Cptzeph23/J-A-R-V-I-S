"""HTTP contract for /api/v1/agent/."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from apps.agent import tasks
from apps.agent.llm.fake import call, say
from apps.approvals.models import Approval, ApprovalState
from apps.audit.models import AuditEntry
from apps.conversations.models import Conversation
from apps.finance.models import Transaction
from apps.workflows.models import Workflow
from tests.agent_fixtures import allow_writes, drive, pending_approval, start
from tests.auth_fixtures import AuthedClient
from tests.factories import CategoryFactory, TransactionFactory

pytestmark = pytest.mark.django_db
BASE = "/api/v1/agent"


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(tasks.run_workflow_task, "delay", lambda wid: calls.append(wid))
    return calls


def _key() -> dict[str, Any]:
    return {"HTTP_IDEMPOTENCY_KEY": uuid.uuid4().hex}


def _conversation(client: AuthedClient) -> str:
    response = client.post(f"{BASE}/conversations", {"title": "t"}, format="json", **_key())
    assert response.status_code == 201
    return str(response.json()["id"])


def _send(client: AuthedClient, cid: str, text: str = "hello", **extra: Any):
    return client.post(
        f"{BASE}/conversations/{cid}/messages",
        {"content": text, **extra},
        format="json",
        **_key(),
    )


def test_conversation_create_replays_on_same_key(client_a: AuthedClient):
    key = _key()
    first = client_a.post(f"{BASE}/conversations", {"title": "x"}, format="json", **key)
    again = client_a.post(f"{BASE}/conversations", {"title": "x"}, format="json", **key)
    assert first.status_code == again.status_code == 201
    assert first.json()["id"] == again.json()["id"]
    assert Conversation.objects.count() == 1


def test_conversation_create_requires_idempotency_key(client_a: AuthedClient):
    assert client_a.post(f"{BASE}/conversations", {}, format="json").status_code == 400


def test_send_message_starts_a_run_and_enqueues_after_commit(
    client_a: AuthedClient, queued: list[str], django_capture_on_commit_callbacks
):
    cid = _conversation(client_a)
    with django_capture_on_commit_callbacks(execute=True):
        response = _send(client_a, cid)
    assert response.status_code == 202
    body = response.json()
    assert body["message"]["role"] == "user"
    assert body["workflow"]["state"] == "created"
    assert queued == [body["workflow"]["id"]]
    assert client_a.get(f"{BASE}/workflows/{body['workflow']['id']}").json()["steps"] == []


def test_send_message_replay_does_not_start_a_second_run(
    client_a: AuthedClient, queued: list[str], django_capture_on_commit_callbacks
):
    cid = _conversation(client_a)
    key = _key()
    url = f"{BASE}/conversations/{cid}/messages"
    with django_capture_on_commit_callbacks(execute=True):
        first = client_a.post(url, {"content": "hi"}, format="json", **key)
        again = client_a.post(url, {"content": "hi"}, format="json", **key)
    assert first.json() == again.json()
    assert Workflow.objects.count() == 1
    assert len(queued) == 1


def test_second_message_while_run_is_active_conflicts(client_a: AuthedClient, queued: list[str]):
    cid = _conversation(client_a)
    assert _send(client_a, cid).status_code == 202
    response = _send(client_a, cid, "again")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "workflow_active"
    assert Workflow.objects.count() == 1


@pytest.mark.parametrize("content", ["", "   ", "x" * 4001])
def test_message_length_is_validated(client_a: AuthedClient, queued: list[str], content: str):
    assert _send(client_a, _conversation(client_a), content).status_code == 400


def test_unknown_source_is_rejected(client_a: AuthedClient, queued: list[str]):
    assert _send(client_a, _conversation(client_a), source="carrier-pigeon").status_code == 400


def test_archived_conversation_refuses_messages(client_a: AuthedClient, queued: list[str]):
    cid = _conversation(client_a)
    Conversation.objects.filter(pk=cid).update(archived_at="2026-01-01T00:00:00Z")
    assert _send(client_a, cid).status_code == 409


def test_daily_token_cap_returns_429(client_a: AuthedClient, queued: list[str], settings):
    settings.AGENT_DAILY_TOKEN_CAP = 100
    cid = _conversation(client_a)
    workflow = Workflow.objects.create(
        owner=client_a.user,
        conversation=Conversation.objects.get(pk=cid),
        origin="text",
        state="succeeded",
        tokens_in=150,
    )
    assert workflow.tokens == 150
    response = _send(client_a, cid)
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "daily_budget_exceeded"


def test_messages_listing_is_owner_scoped(client_a: AuthedClient, client_b: AuthedClient):
    cid = _conversation(client_a)
    assert client_b.get(f"{BASE}/conversations/{cid}/messages").status_code == 404
    assert (
        client_b.post(
            f"{BASE}/conversations/{cid}/messages", {"content": "x"}, format="json", **_key()
        ).status_code
        == 404
    )
    assert client_a.get(f"{BASE}/conversations/{cid}/messages").json()["results"] == []


def test_workflow_list_filters_and_scopes(client_a: AuthedClient, client_b: AuthedClient):
    start(client_a.user)
    start(client_b.user)
    assert len(client_a.get(f"{BASE}/workflows").json()["results"]) == 1
    assert client_a.get(f"{BASE}/workflows?state=failed").json()["results"] == []
    assert client_a.get(f"{BASE}/workflows?conversation=nope").status_code == 400


# -- approvals ----------------------------------------------------------------------------


def test_approval_flow_over_http(
    client_a: AuthedClient, queued: list[str], django_capture_on_commit_callbacks
):
    approval = pending_approval(client_a.user)
    tx = Transaction.objects.get()
    url = f"{BASE}/approvals/{approval.pk}"
    shown = client_a.get(url).json()
    assert shown["state"] == "pending"
    assert shown["payload_sha256"] == approval.payload_sha256
    assert shown["action_payload"]["tool"] == "finance_set_transaction_category"

    wrong = client_a.post(
        f"{url}/decision", {"decision": "approve", "payload_sha256": "0" * 64}, format="json"
    )
    assert wrong.status_code == 400
    missing = client_a.post(f"{url}/decision", {"decision": "approve"}, format="json")
    assert missing.status_code == 400
    voice = client_a.post(
        f"{url}/decision",
        {"decision": "approve", "payload_sha256": approval.payload_sha256, "confirmation": "voice"},
        format="json",
    )
    assert voice.status_code == 400
    tx.refresh_from_db()
    assert tx.category_id is None
    assert queued == []

    body = {"decision": "approve", "payload_sha256": approval.payload_sha256}
    with django_capture_on_commit_callbacks(execute=True):
        ok = client_a.post(f"{url}/decision", body, format="json")
    assert ok.status_code == 200
    assert ok.json()["state"] == "approved"
    again = client_a.post(f"{url}/decision", body, format="json")
    assert again.status_code == 200
    assert len(queued) >= 1


def test_reject_needs_no_hash_and_cannot_be_flipped(client_a: AuthedClient, queued: list[str]):
    approval = pending_approval(client_a.user)
    url = f"{BASE}/approvals/{approval.pk}/decision"
    assert client_a.post(url, {"decision": "reject"}, format="json").status_code == 200
    flip = client_a.post(
        url, {"decision": "approve", "payload_sha256": approval.payload_sha256}, format="json"
    )
    assert flip.status_code == 409


def test_expired_approval_cannot_be_approved(
    client_a: AuthedClient, queued: list[str], django_capture_on_commit_callbacks
):
    approval = pending_approval(client_a.user)
    Approval.objects.filter(pk=approval.pk).update(expires_at="2020-01-01T00:00:00Z")
    with django_capture_on_commit_callbacks(execute=True):
        response = client_a.post(
            f"{BASE}/approvals/{approval.pk}/decision",
            {"decision": "approve", "payload_sha256": approval.payload_sha256},
            format="json",
        )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "approval_expired"
    approval.refresh_from_db()
    assert approval.state == ApprovalState.EXPIRED
    assert queued, "the workflow must be woken so the model is told"


def test_approval_listing_filters(client_a: AuthedClient, client_b: AuthedClient):
    pending_approval(client_a.user)
    assert len(client_a.get(f"{BASE}/approvals?state=pending").json()["results"]) == 1
    assert client_a.get(f"{BASE}/approvals?state=consumed").json()["results"] == []
    assert client_b.get(f"{BASE}/approvals").json()["results"] == []
    assert client_a.get(f"{BASE}/approvals?state=bogus").status_code == 400


# -- cancel -------------------------------------------------------------------------------


def test_cancel_idle_workflow_is_immediate_and_idempotent(
    client_a: AuthedClient, queued: list[str]
):
    workflow = start(client_a.user)
    first = client_a.post(f"{BASE}/workflows/{workflow.pk}/cancel")
    again = client_a.post(f"{BASE}/workflows/{workflow.pk}/cancel")
    assert first.status_code == again.status_code == 200
    assert first.json()["state"] == "cancelled"


def test_cancel_while_waiting_voids_the_approval(client_a: AuthedClient, queued: list[str]):
    approval = pending_approval(client_a.user)
    response = client_a.post(f"{BASE}/workflows/{approval.workflow_id}/cancel")
    assert response.json()["state"] == "cancelled"
    approval.refresh_from_db()
    assert approval.state == ApprovalState.CANCELLED
    late = client_a.post(
        f"{BASE}/approvals/{approval.pk}/decision",
        {"decision": "approve", "payload_sha256": approval.payload_sha256},
        format="json",
    )
    assert late.status_code == 409
    assert Transaction.objects.get().category_id is None


def test_cancel_during_model_call_stops_before_any_tool_runs(client_a: AuthedClient):
    owner = client_a.user
    workflow = start(owner)

    def cancel_then_ask(_request: Any):
        client_a.post(f"{BASE}/workflows/{workflow.pk}/cancel")
        return call("finance_list_categories")

    drive(workflow, [cancel_then_ask, say("never")])
    assert workflow.state == "cancelled"
    assert not workflow.steps.filter(state="succeeded").exists()


def test_cancel_foreign_workflow_is_404(client_a: AuthedClient, client_b: AuthedClient):
    workflow = start(client_a.user)
    assert client_b.post(f"{BASE}/workflows/{workflow.pk}/cancel").status_code == 404


# -- settings -----------------------------------------------------------------------------


def test_settings_default_grants_reads_only(client_a: AuthedClient):
    body = client_a.get(f"{BASE}/settings").json()
    assert body["granted_permissions"] == ["dashboard.read", "finance.read"]


def test_settings_put_grants_write_and_audits(client_a: AuthedClient):
    response = client_a.put(
        f"{BASE}/settings",
        {"granted_permissions": ["finance.read", "finance.write"]},
        format="json",
    )
    assert response.status_code == 200
    assert client_a.get(f"{BASE}/settings").json()["granted_permissions"] == [
        "finance.read",
        "finance.write",
    ]
    entry = AuditEntry.objects.get(action="agent.permissions_changed")
    assert entry.detail["granted"] == ["finance.write"]
    assert sorted(entry.detail["revoked"]) == ["dashboard.read"]


def test_settings_rejects_unknown_permission(client_a: AuthedClient):
    response = client_a.put(f"{BASE}/settings", {"granted_permissions": ["root"]}, format="json")
    assert response.status_code == 400


def test_write_grant_alone_never_runs_a_change(client_a: AuthedClient):
    allow_writes(client_a.user)
    tx = TransactionFactory(owner=client_a.user)
    category = CategoryFactory(owner=client_a.user)
    workflow = start(client_a.user)
    drive(
        workflow,
        [
            call(
                "finance_set_transaction_category",
                {"transaction_id": str(tx.pk), "category_id": str(category.pk)},
            )
        ],
    )
    tx.refresh_from_db()
    assert workflow.state == "awaiting_approval"
    assert tx.category_id is None


def test_unauthenticated_requests_are_rejected(db):
    from rest_framework.test import APIClient

    assert APIClient().get(f"{BASE}/conversations").status_code == 401
    assert APIClient().get(f"{BASE}/settings").status_code == 401
