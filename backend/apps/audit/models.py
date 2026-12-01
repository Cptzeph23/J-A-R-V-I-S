"""Append-only audit log.

Immutability is enforced in two layers:
1. Python: save() on an existing row, delete(), and queryset update()/delete() raise.
2. PostgreSQL: a trigger (migration 0002) rejects UPDATE and DELETE, so raw SQL and
   other code paths cannot rewrite history either.

`owner_id` is a plain UUID, not a foreign key: audit rows must survive deletion of the
user they describe. TRUNCATE is not blocked by the row trigger; production hardening
(Phase 14) revokes TRUNCATE/UPDATE/DELETE from the application database role.
"""

from __future__ import annotations

import uuid
from typing import Any

from django.db import models
from django.utils import timezone


class AppendOnlyError(RuntimeError):
    """Raised on any attempt to modify or delete an audit entry."""


class AuditActor(models.TextChoices):
    USER = "user", "User"
    AGENT = "agent", "Agent"
    SYSTEM = "system", "System"


class AuditQuerySet(models.QuerySet["AuditEntry"]):
    def update(self, **kwargs: Any) -> int:
        raise AppendOnlyError("audit entries cannot be updated")

    def delete(self) -> tuple[int, dict[str, int]]:
        raise AppendOnlyError("audit entries cannot be deleted")


class AuditEntry(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner_id = models.UUIDField(null=True, blank=True)
    actor = models.CharField(max_length=16, choices=AuditActor.choices)
    action = models.CharField(max_length=64)
    target_type = models.CharField(max_length=64, blank=True, default="")
    target_id = models.CharField(max_length=64, blank=True, default="")
    device_id = models.UUIDField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    occurred_at = models.DateTimeField(default=timezone.now)

    objects = AuditQuerySet.as_manager()

    class Meta:
        db_table = "audit_log"
        indexes = [
            models.Index(fields=["owner_id", "-occurred_at"], name="audit_owner_time_idx"),
            models.Index(fields=["action"], name="audit_action_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(actor__in=["user", "agent", "system"]),
                name="audit_actor_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.occurred_at.isoformat()} {self.actor} {self.action}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise AppendOnlyError("audit entries cannot be modified")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        raise AppendOnlyError("audit entries cannot be deleted")
