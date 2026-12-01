"""Inbound events: something happened that may deserve the owner's attention.

An event carries identifiers, never content (no subjects, titles or bodies). Each event is
recorded once per (owner, source, external id); a repeat is counted and dropped.
"""

from __future__ import annotations

from django.db import models

from apps.common.models import OwnedModel


class Source(models.TextChoices):
    GMAIL = "gmail", "Gmail"
    CALENDAR = "calendar", "Calendar"
    FINANCE = "finance", "Finance"
    PHONE = "phone", "Phone"
    SOCIAL = "social", "Social"
    SYSTEM = "system", "System"


class EventStatus(models.TextChoices):
    NEW = "new", "New"
    PROCESSED = "processed", "Processed"


class Importance(models.TextChoices):
    LOW = "low", "Low"
    NORMAL = "normal", "Normal"
    HIGH = "high", "High"
    CRITICAL = "critical", "Critical"


class Event(OwnedModel):
    source = models.CharField(max_length=16, choices=Source.choices)
    external_event_id = models.CharField(max_length=200)
    type = models.CharField(max_length=64)
    payload = models.JSONField(default=dict, blank=True)
    importance = models.CharField(max_length=16, choices=Importance.choices, blank=True, default="")
    reason = models.CharField(max_length=120, blank=True, default="")
    status = models.CharField(max_length=16, choices=EventStatus.choices, default=EventStatus.NEW)
    processed_at = models.DateTimeField(null=True, blank=True)
    duplicate_count = models.PositiveIntegerField(default=0)
    notification = models.ForeignKey(
        "notifications.Notification",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="events",
    )

    class Meta:
        ordering = ["-created_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "source", "external_event_id"], name="events_one_per_external_id"
            ),
        ]
        indexes = [models.Index(fields=["owner", "status", "created_at"], name="events_status_idx")]
