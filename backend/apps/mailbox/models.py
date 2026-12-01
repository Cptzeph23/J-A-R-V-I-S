from __future__ import annotations

from django.db import models

from apps.common.models import OwnedModel
from apps.integrations.models import Integration


class MailMessage(OwnedModel):
    """Metadata only. Bodies are fetched from the provider on demand and never stored."""

    integration = models.ForeignKey(Integration, on_delete=models.CASCADE, related_name="messages")
    provider_message_id = models.CharField(max_length=64)
    thread_id = models.CharField(max_length=64, blank=True, default="")
    received_at = models.DateTimeField()
    from_hash = models.CharField(max_length=64, blank=True, default="")
    subject_sealed = models.TextField(blank=True, default="")
    labels = models.JSONField(default=list)
    is_unread = models.BooleanField(default=False)
    is_important = models.BooleanField(default=False)
    needs_reply = models.BooleanField(default=False)
    category = models.CharField(max_length=16, blank=True, default="")
    classification = models.JSONField(default=dict)
    history_id = models.CharField(max_length=32, blank=True, default="")

    class Meta:
        ordering = ["-received_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["integration", "provider_message_id"], name="mail_one_row_per_message"
            ),
        ]
        indexes = [
            models.Index(fields=["owner", "-received_at"], name="mail_owner_received_idx"),
            models.Index(fields=["owner", "is_unread"], name="mail_owner_unread_idx"),
        ]
