from __future__ import annotations

import uuid

from celery import shared_task
from django.utils import timezone

from . import orchestrator, recovery
from .services.lifecycle import enqueue_run


@shared_task(name="agent.run_workflow", acks_late=True, ignore_result=True)
def run_workflow_task(workflow_id: str) -> None:
    """Drive one workflow. A duplicate delivery finds the lease held or the work done."""
    orchestrator.run_workflow(uuid.UUID(workflow_id))


@shared_task(name="agent.recover", ignore_result=True)
def recover_task() -> int:
    """Wake workflows whose worker died or whose approval was decided while no one was looking."""
    ids = recovery.due_workflow_ids(timezone.now())
    for workflow_id in ids:
        run_workflow_task.delay(str(workflow_id))
    return len(ids)


@shared_task(name="approvals.expire", ignore_result=True)
def expire_approvals_task() -> int:
    ids = recovery.expire_approvals(timezone.now())
    for workflow_id in ids:
        enqueue_run(workflow_id)
    return len(ids)
