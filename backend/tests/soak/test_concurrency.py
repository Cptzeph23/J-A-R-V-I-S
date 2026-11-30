"""Duplicate side effects under real concurrency (PRD success metric: zero).

Each test releases N threads at once against the real database (separate connections, row
locks and unique constraints are the only protection) and asserts the effect happened once.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from django.db import connections

from apps.accounts.services import auth
from apps.agent.llm.fake import FakeLLM, call, say
from apps.agent.models import ToolInvocation
from apps.agent.orchestrator import run_workflow
from apps.agent.services import permissions
from apps.approvals.models import Approval
from apps.devices.models import RefreshToken
from apps.finance.models import Transaction
from apps.social.models import PostState, SocialPost
from apps.social.services import posts
from tests.agent_fixtures import decide, start
from tests.auth_fixtures import authenticate
from tests.factories import FinancialAccountFactory, UserFactory
from tests.social_fixtures import approved_post, connect_page

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.soak]
THREADS = 12


def parallel[T](fn: Callable[[int], T], n: int = THREADS) -> list[T | BaseException]:
    """Run fn(i) in n threads that all start together; return results or exceptions."""
    barrier = threading.Barrier(n)

    def worker(i: int) -> T | BaseException:
        try:
            barrier.wait(timeout=10)
            return fn(i)
        except BaseException as exc:  # collected for the assertions, never swallowed
            return exc
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(worker, range(n)))


def errors_of(results: list[Any]) -> list[BaseException]:
    return [r for r in results if isinstance(r, BaseException)]


def test_same_idempotency_key_creates_one_transaction():
    owner = UserFactory()
    account = FinancialAccountFactory(owner=owner)
    key = uuid.uuid4().hex
    body = {
        "account": str(account.pk),
        "amount": {"amount_minor": -2500, "currency": account.currency},
        "posted_on": "2026-11-20",
        "description": "Soak",
    }
    clients = [authenticate(owner, name=f"d{i}") for i in range(THREADS)]

    def post(i: int) -> tuple[int, Any]:
        resp = clients[i].post(
            "/api/v1/finance/transactions", body, format="json", HTTP_IDEMPOTENCY_KEY=key
        )
        return resp.status_code, resp.json().get("id")

    results = parallel(post)
    assert not errors_of(results)
    ids = {r[1] for r in results if isinstance(r, tuple) and r[0] in (200, 201)}
    assert len(ids) == 1, results
    assert Transaction.objects.filter(owner=owner).count() == 1
    # The rest were told the request is still in flight, never given a second row.
    assert {r[0] for r in results if isinstance(r, tuple)} <= {200, 201, 409}


def test_concurrent_refresh_with_one_token_yields_at_most_one_successor():
    owner = UserFactory()
    client = authenticate(owner)
    token = client.pair.refresh_token

    def rotate(_: int) -> str:
        return auth.refresh(refresh_token=token).refresh_token

    results = parallel(rotate, 6)
    winners = [r for r in results if isinstance(r, str)]
    assert len(winners) == 1, results
    live = RefreshToken.objects.filter(
        device=client.pair.device, used_at__isnull=True, revoked_at__isnull=True
    ).count()
    assert live <= 1


def test_a_queued_post_is_sent_once_by_many_workers(fake_fb):
    owner = UserFactory()
    connect_page(owner)
    post = approved_post(owner)
    posts.request_publish(owner, post.pk)

    results = parallel(lambda _: posts.execute_publish(post.pk))
    assert not errors_of(results), errors_of(results)
    assert len(fake_fb.publish_calls) == 1
    assert SocialPost.objects.get(pk=post.pk).state == PostState.PUBLISHED
    assert len(fake_fb.live) == 1


def test_many_queue_requests_make_one_queued_post(fake_fb):
    owner = UserFactory()
    connect_page(owner)
    post = approved_post(owner)

    results = parallel(lambda _: posts.request_publish(owner, post.pk).state)
    assert not errors_of(results), errors_of(results)
    # Queueing enqueues the sender (eagerly here), so a thread may already see it in flight.
    assert set(results) <= {PostState.QUEUED, PostState.PUBLISHING, PostState.PUBLISHED}
    posts.execute_publish(post.pk)
    assert len(fake_fb.publish_calls) == 1


def test_the_same_assistant_step_creates_one_post(fake_fb):
    owner = UserFactory()
    connect_page(owner)

    def create(_: int) -> uuid.UUID:
        return posts.create_from_approval(
            owner, text="Once only", link="", request_key="step-key-1", approval=None
        ).pk

    results = parallel(create)
    assert not errors_of(results), errors_of(results)
    assert len(set(results)) == 1
    assert SocialPost.objects.filter(owner=owner).count() == 1


def test_one_approval_decided_many_times_runs_the_tool_once(fake_fb, monkeypatch):
    import apps.agent.orchestrator as orchestrator

    # Starting and deciding both wake the workflow (eagerly, after commit) in the calling thread.
    scripts = iter([[call("social_publish_post", {"text": "Soak post"})]])
    monkeypatch.setattr(orchestrator, "get_llm_client", lambda: FakeLLM(next(scripts, [say("ok")])))
    owner = UserFactory()
    connect_page(owner)
    permissions.set_permissions(owner, [*permissions.granted_permissions(owner), "social.write"])
    wf = start(owner)
    wf.refresh_from_db()
    assert wf.state == "awaiting_approval", wf.state
    approval = Approval.objects.get()

    results = parallel(lambda _: decide(owner, approval).state, 6)
    assert not errors_of(results), errors_of(results)

    # Several workers are woken for the same workflow; only one may drive it.
    parallel(lambda _: run_workflow(wf.pk, llm=FakeLLM([say("ok")])), 6)
    assert SocialPost.objects.filter(owner=owner).count() == 1
    assert ToolInvocation.objects.count() == 1
    post = SocialPost.objects.get()
    parallel(lambda _: posts.execute_publish(post.pk), 6)
    assert len(fake_fb.publish_calls) == 1
