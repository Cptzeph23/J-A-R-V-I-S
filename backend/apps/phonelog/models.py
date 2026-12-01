"""Phone activity metadata collected by the Android app (ADR-010).

Privacy rules enforced by the shape of these tables:
- Call and message rows hold direction, time, duration/length and a keyed hash of the other
  party's number. Numbers and contact names are never stored (the encrypted-field module that
  would allow storing them arrives in Phase 6).
- SMS bodies are never stored. A financial SMS leaves behind only its sender id, a SHA-256 of
  the body (for dedup), the parse outcome and the transaction it produced.
- Collection is opt-in per device, can be paused, and every record can be purged.
"""

from __future__ import annotations

from django.db import models

from apps.common.models import OwnedModel
from apps.devices.models import Device
from apps.finance.models import Transaction

DEFAULT_RETENTION_DAYS = 90
MAX_RETENTION_DAYS = 3650


class CallDirection(models.TextChoices):
    INCOMING = "incoming", "Incoming (answered)"
    OUTGOING = "outgoing", "Outgoing"
    MISSED = "missed", "Missed"
    REJECTED = "rejected", "Rejected"


class MessageDirection(models.TextChoices):
    INCOMING = "incoming", "Received"
    OUTGOING = "outgoing", "Sent"


class SmsParseStatus(models.TextChoices):
    PARSED = "parsed", "Parsed"
    UNPARSED = "unparsed", "Unparsed"
    REJECTED = "rejected", "Rejected"


class CollectionSettings(OwnedModel):
    """Per-device collection switch. Off until the owner turns it on."""

    device = models.OneToOneField(Device, on_delete=models.CASCADE, related_name="collection")
    enabled = models.BooleanField(default=False)
    paused_at = models.DateTimeField(null=True, blank=True)
    retention_days = models.PositiveIntegerField(default=DEFAULT_RETENTION_DAYS)
    last_upload_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "phone_collection_settings"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(retention_days__gte=1)
                & models.Q(retention_days__lte=MAX_RETENTION_DAYS),
                name="phone_settings_retention_range",
            ),
        ]

    @property
    def paused(self) -> bool:
        return self.paused_at is not None

    @property
    def collecting(self) -> bool:
        return self.enabled and not self.paused

    def __str__(self) -> str:
        state = "collecting" if self.collecting else ("paused" if self.enabled else "off")
        return f"{self.device_id}: {state}"


class CallRecord(OwnedModel):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="+")
    source_record_id = models.CharField(max_length=64)
    direction = models.CharField(max_length=16, choices=CallDirection.choices)
    started_at = models.DateTimeField()
    duration_seconds = models.PositiveIntegerField(default=0)
    counterpart_hash = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "phone_call_records"
        constraints = [
            models.UniqueConstraint(
                fields=["device", "source_record_id"], name="phone_call_device_source_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(direction__in=["incoming", "outgoing", "missed", "rejected"]),
                name="phone_call_direction_valid",
            ),
        ]
        indexes = [
            models.Index(fields=["owner", "-started_at"], name="phone_call_owner_time_idx"),
            models.Index(
                fields=["owner", "direction", "started_at"], name="phone_call_owner_dir_idx"
            ),
        ]


class MessageRecord(OwnedModel):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="+")
    source_record_id = models.CharField(max_length=64)
    direction = models.CharField(max_length=16, choices=MessageDirection.choices)
    occurred_at = models.DateTimeField()
    length_chars = models.PositiveIntegerField(default=0)
    counterpart_hash = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "phone_message_records"
        constraints = [
            models.UniqueConstraint(
                fields=["device", "source_record_id"], name="phone_msg_device_source_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(direction__in=["incoming", "outgoing"]),
                name="phone_msg_direction_valid",
            ),
        ]
        indexes = [
            models.Index(fields=["owner", "-occurred_at"], name="phone_msg_owner_time_idx"),
            models.Index(
                fields=["owner", "direction", "occurred_at"], name="phone_msg_owner_dir_idx"
            ),
        ]


class FinancialSmsRecord(OwnedModel):
    """What is kept of a financial SMS: provenance and outcome, never the text."""

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="+")
    source_record_id = models.CharField(max_length=64)
    sender = models.CharField(max_length=32)
    received_at = models.DateTimeField()
    parse_status = models.CharField(max_length=16, choices=SmsParseStatus.choices)
    template = models.CharField(max_length=32, blank=True, default="")
    reason = models.CharField(max_length=40, blank=True, default="")
    body_sha256 = models.CharField(max_length=64)
    transaction = models.ForeignKey(
        Transaction, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        db_table = "phone_financial_sms_records"
        constraints = [
            models.UniqueConstraint(
                fields=["device", "source_record_id"], name="phone_sms_device_source_uniq"
            ),
            models.CheckConstraint(
                condition=models.Q(parse_status__in=["parsed", "unparsed", "rejected"]),
                name="phone_sms_status_valid",
            ),
        ]
        indexes = [
            models.Index(fields=["owner", "-received_at"], name="phone_sms_owner_time_idx"),
            models.Index(fields=["owner", "parse_status"], name="phone_sms_owner_status_idx"),
        ]
