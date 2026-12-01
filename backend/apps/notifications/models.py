"""Notifications, their per-device deliveries, and the owner's preferences.

Titles and bodies are deliberately generic: they pass through Google's push servers, so they
never contain a subject, an event title, a name or an amount. The app fetches detail itself
using the identifiers in `data`.
"""

from __future__ import annotations

from django.db import models

from apps.common.models import OwnedModel


class Priority(models.TextChoices):
    LOW = "low", "Low"
    NORMAL = "normal", "Normal"
    HIGH = "high", "High"
    CRITICAL = "critical", "Critical"


PRIORITY_ORDER = {"low": 0, "normal": 1, "high": 2, "critical": 3}


class Category(models.TextChoices):
    MAIL = "mail", "Mail"
    CALENDAR = "calendar", "Calendar"
    APPROVALS = "approvals", "Approvals"
    SYSTEM = "system", "System"


class NotificationState(models.TextChoices):
    HELD = "held", "Held"
    READY = "ready", "Ready"
    DISPATCHED = "dispatched", "Dispatched"
    SUPPRESSED = "suppressed", "Suppressed"


class Notification(OwnedModel):
    category = models.CharField(max_length=16, choices=Category.choices)
    priority = models.CharField(max_length=16, choices=Priority.choices)
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=240)
    data = models.JSONField(default=dict, blank=True)
    group_key = models.CharField(max_length=80)
    group_count = models.PositiveIntegerField(default=1)
    state = models.CharField(max_length=16, choices=NotificationState.choices)
    reason = models.CharField(max_length=60, blank=True, default="")
    scheduled_for = models.DateTimeField(null=True, blank=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "id"]
        indexes = [
            models.Index(fields=["owner", "-created_at"], name="notif_owner_created_idx"),
            models.Index(fields=["owner", "group_key", "state"], name="notif_group_idx"),
            models.Index(fields=["state", "scheduled_for"], name="notif_due_idx"),
        ]


class DeliveryStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    SENT = "sent", "Sent"
    FAILED_RETRY = "failed_retry", "Failed, will retry"
    FAILED_PERMANENT = "failed_permanent", "Failed"
    DELIVERED_ACK = "delivered_ack", "Opened on device"


class NotificationDelivery(OwnedModel):
    notification = models.ForeignKey(
        Notification, on_delete=models.CASCADE, related_name="deliveries"
    )
    device = models.ForeignKey(
        "devices.Device", on_delete=models.CASCADE, related_name="notification_deliveries"
    )
    provider = models.CharField(max_length=16)
    status = models.CharField(
        max_length=24, choices=DeliveryStatus.choices, default=DeliveryStatus.QUEUED
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=60, blank=True, default="")
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    acked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["notification", "device"], name="delivery_one_per_device"
            ),
        ]
        indexes = [models.Index(fields=["status", "next_attempt_at"], name="delivery_due_idx")]


class NotificationPreference(OwnedModel):
    category = models.CharField(max_length=16, choices=Category.choices)
    enabled = models.BooleanField(default=True)
    min_priority = models.CharField(max_length=16, choices=Priority.choices, default=Priority.LOW)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "category"], name="notification_pref_one_per_category"
            ),
        ]


class NotificationSettings(OwnedModel):
    """Quiet hours are local times in the owner's time zone; start after end wraps midnight."""

    owner = models.OneToOneField(
        "accounts.User", on_delete=models.CASCADE, related_name="notification_settings"
    )
    quiet_start = models.TimeField(null=True, blank=True)
    quiet_end = models.TimeField(null=True, blank=True)
    critical_overrides_quiet = models.BooleanField(default=False)
