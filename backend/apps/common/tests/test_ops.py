"""ops_report: each check passes on a healthy system and fails on its own fault."""

from __future__ import annotations

import io
import json
import os
import time
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.common import ops
from apps.integrations.models import Integration, IntegrationStatus, Kind, Provider
from apps.social.models import PostState, SocialPost
from apps.workflows.models import Workflow
from tests.agent_fixtures import start
from tests.factories import UserFactory
from tests.social_fixtures import connect_page, fake_fb, queued_post  # noqa: F401


class _Redis:
    depth = 0

    @classmethod
    def from_url(cls, *_a: object, **_k: object) -> _Redis:
        return cls()

    def llen(self, _name: str) -> int:
        return _Redis.depth


@pytest.fixture(autouse=True)
def _queue(monkeypatch: pytest.MonkeyPatch) -> None:
    import redis

    _Redis.depth = 0
    monkeypatch.setattr(redis, "Redis", _Redis)


@pytest.fixture
def backups(tmp_path: Path) -> Path:
    (tmp_path / "jarvis-20261130T000000Z.dump.age").write_bytes(b"x")
    return tmp_path


def by_name(findings: list[ops.Finding]) -> dict[str, ops.Finding]:
    return {f.name: f for f in findings}


def age(path: Path, hours: float) -> None:
    moment = time.time() - hours * 3600
    os.utime(path, (moment, moment))


@pytest.mark.django_db
def test_a_quiet_system_is_healthy(backups: Path) -> None:
    findings = ops.run_all(timezone.now(), str(backups))
    assert [f.name for f in findings if not f.ok] == []


def test_queue_depth_over_the_limit_fails() -> None:
    _Redis.depth = ops.QUEUE_DEPTH_MAX + 1
    assert not ops.check_queue_depth().ok
    _Redis.depth = ops.QUEUE_DEPTH_MAX
    assert ops.check_queue_depth().ok


@pytest.mark.django_db
def test_a_workflow_that_stopped_moving_is_reported() -> None:
    wf = start(UserFactory())
    now = timezone.now()
    assert ops.check_stuck_workflows(now).ok
    Workflow.objects.filter(pk=wf.pk).update(updated_at=now - timedelta(minutes=11))
    assert not ops.check_stuck_workflows(now).ok


@pytest.mark.django_db
def test_stuck_and_uncertain_posts_are_reported(fake_fb) -> None:  # noqa: F811
    owner = UserFactory()
    connect_page(owner)
    post = queued_post(owner)
    now = timezone.now()
    assert all(f.ok for f in ops.check_social_posts(now))

    SocialPost.objects.filter(pk=post.pk).update(updated_at=now - timedelta(minutes=6))
    assert not by_name(ops.check_social_posts(now))["social_posts_stuck"].ok

    SocialPost.objects.filter(pk=post.pk).update(
        state=PostState.UNCERTAIN, updated_at=now - timedelta(minutes=16)
    )
    found = by_name(ops.check_social_posts(now))
    assert found["social_posts_stuck"].ok
    assert not found["social_posts_uncertain"].ok


@pytest.mark.django_db
def test_a_sync_that_stopped_is_reported_and_a_reconnect_is_flagged() -> None:
    owner = UserFactory()
    integration = Integration.objects.create(
        owner=owner,
        provider=Provider.GOOGLE,
        kind=Kind.MAIL,
        status=IntegrationStatus.CONNECTED,
        last_synced_at=timezone.now(),
    )
    now = timezone.now()
    assert ops.check_sync_staleness(now).ok
    Integration.objects.filter(pk=integration.pk).update(last_synced_at=now - timedelta(hours=7))
    assert not ops.check_sync_staleness(now).ok

    Integration.objects.filter(pk=integration.pk).update(status=IntegrationStatus.REAUTH_REQUIRED)
    assert ops.check_sync_staleness(now).ok  # reconnect is reported separately
    assert not ops.check_reauth_needed().ok


def test_backup_age_checks(tmp_path: Path, backups: Path) -> None:
    now = timezone.now()
    assert not ops.check_backup_age(now, "").ok
    assert not ops.check_backup_age(now, str(tmp_path / "missing")).ok
    newest = next(backups.glob("*.age"))
    assert ops.check_backup_age(now, str(backups)).ok
    age(newest, 37)
    assert not ops.check_backup_age(now, str(backups)).ok


@pytest.mark.django_db
def test_command_exits_nonzero_on_a_failure_and_zero_when_healthy(
    backups: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BACKUP_DIR", str(backups))
    out = io.StringIO()
    call_command("ops_report", "--json", stdout=out)
    assert json.loads(out.getvalue())["ok"] is True

    _Redis.depth = 10_000
    out = io.StringIO()
    with pytest.raises(SystemExit) as stopped:
        call_command("ops_report", "--json", stdout=out)
    assert stopped.value.code == 1
    report = json.loads(out.getvalue())
    assert report["ok"] is False
    assert [c["name"] for c in report["checks"] if not c["ok"]] == ["queue_depth"]
