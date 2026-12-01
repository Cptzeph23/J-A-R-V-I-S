"""Tasks, approvals and notifications card (FR-DSH-006).

Counts only, never message text: what needs the owner's attention right now.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone

from apps.accounts.models import User
from apps.approvals.models import Approval, ApprovalState
from apps.notifications.models import PRIORITY_ORDER, Notification
from apps.workflows.models import Workflow

SOURCE = "agent"
ACTIVE_STATES = ("created", "planning", "awaiting_clarification", "awaiting_approval", "running")


def activity_card(owner: User) -> dict[str, Any]:
    now = timezone.now()
    pending = (
        Approval.objects.for_owner(owner)
        .filter(state=ApprovalState.PENDING, expires_at__gt=now)
        .count()
    )
    unread = Notification.objects.for_owner(owner).filter(state="dispatched", read_at__isnull=True)
    by_priority = dict.fromkeys(PRIORITY_ORDER, 0)
    for priority in unread.values_list("priority", flat=True):
        if priority in by_priority:
            by_priority[priority] += 1
    active = Workflow.objects.for_owner(owner).filter(state__in=ACTIVE_STATES).count()
    return {
        "available": True,
        "reason": None,
        "source": SOURCE,
        "data_as_of": now,
        "pending_approvals": pending,
        "unread_notifications": {"total": sum(by_priority.values()), "by_priority": by_priority},
        "active_workflows": active,
    }
