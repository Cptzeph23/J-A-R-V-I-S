"""Abstract base models shared by every app."""

from __future__ import annotations

import uuid
from typing import Any, Self, TypeVar

from django.conf import settings
from django.db import models


class UUIDModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class BaseModel(UUIDModel, TimeStampedModel):
    """UUID primary key plus created_at / updated_at."""

    class Meta:
        abstract = True


_M = TypeVar("_M", bound=models.Model)


class OwnedQuerySet(models.QuerySet[_M]):
    def for_owner(self, owner: Any) -> Self:
        """Restrict to rows owned by `owner` (a user instance or a user id)."""
        return self.filter(owner_id=getattr(owner, "pk", owner))


class OwnedManager(models.Manager[_M]):
    def get_queryset(self) -> OwnedQuerySet[_M]:
        return OwnedQuerySet(self.model, using=self._db)

    def all(self) -> OwnedQuerySet[_M]:
        return self.get_queryset()

    def for_owner(self, owner: Any) -> OwnedQuerySet[_M]:
        return self.get_queryset().for_owner(owner)


class OwnedModel(BaseModel):
    """A row that belongs to exactly one user.

    Every view over owned data must scope its queryset with `for_owner` (the
    `OwnerScopedQuerysetMixin` does this) so a foreign id yields 404, never data.
    The cross-owner test harness in tests/ asserts this for every endpoint.
    """

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+", editable=False
    )

    objects = OwnedManager()

    class Meta:
        abstract = True


class IdempotencyKey(OwnedModel):
    """A completed mutating request, remembered so a retry replays instead of repeating.

    A row exists only for requests whose handler succeeded: the row is written in the same
    database transaction as the handler's own effects, so "effects happened" and "key
    recorded" can never diverge. Expired rows are ignored and purged.
    """

    endpoint = models.CharField(max_length=100)
    key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField()
    response_body = models.JSONField(null=True, blank=True)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        db_table = "idempotency_keys"
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "endpoint", "key"], name="idem_owner_endpoint_key_uniq"
            )
        ]

    def __str__(self) -> str:
        return f"{self.endpoint}:{self.key}"
