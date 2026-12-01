from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from django.conf import settings
from django.utils import timezone
from rest_framework import serializers

from apps.common.fields import StrictDateTimeField

from ..models import MAX_RETENTION_DAYS, CallDirection, CollectionSettings, MessageDirection

EARLIEST = datetime(2000, 1, 1, tzinfo=UTC)
MAX_BODY_CHARS = 5000
MAX_CALL_SECONDS = 24 * 3600


def _plausible(value: Any) -> Any:
    if value < EARLIEST:
        raise serializers.ValidationError("Must be after 2000-01-01.")
    if value > timezone.now() + timedelta(days=1):
        raise serializers.ValidationError("Must not be in the future.")
    return value


class BatchEnvelopeSerializer(serializers.Serializer[Any]):
    """Only checks the envelope; each record is validated on its own so one bad record does
    not reject the batch."""

    records = serializers.ListField(child=serializers.DictField(), allow_empty=False)

    def validate_records(self, value: list[Any]) -> list[Any]:
        limit = settings.PHONE_MAX_BATCH
        if len(value) > limit:
            raise serializers.ValidationError(f"At most {limit} records per batch.")
        return value


class _RecordBase(serializers.Serializer[Any]):
    source_record_id = serializers.CharField(min_length=1, max_length=64, trim_whitespace=True)


class CallRecordSerializer(_RecordBase):
    direction = serializers.ChoiceField(choices=CallDirection.choices)
    started_at = StrictDateTimeField()
    duration_seconds = serializers.IntegerField(min_value=0, max_value=MAX_CALL_SECONDS)
    counterpart = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")

    def validate_started_at(self, value: Any) -> Any:
        return _plausible(value)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["direction"] in ("missed", "rejected") and attrs["duration_seconds"] != 0:
            raise serializers.ValidationError(
                {"duration_seconds": ["A missed or rejected call has no duration."]}
            )
        return attrs


class MessageRecordSerializer(_RecordBase):
    direction = serializers.ChoiceField(choices=MessageDirection.choices)
    occurred_at = StrictDateTimeField()
    length_chars = serializers.IntegerField(min_value=0, max_value=100_000)
    counterpart = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")

    def validate_occurred_at(self, value: Any) -> Any:
        return _plausible(value)


class FinancialSmsRecordSerializer(_RecordBase):
    sender = serializers.CharField(min_length=1, max_length=32, trim_whitespace=True)
    received_at = StrictDateTimeField()
    body = serializers.CharField(max_length=MAX_BODY_CHARS, trim_whitespace=False)

    def validate_received_at(self, value: Any) -> Any:
        return _plausible(value)


class RejectionSerializer(serializers.Serializer[Any]):
    index = serializers.IntegerField()
    # `errors` shadows Serializer.errors for the type checker only; DRF removes declared fields.
    errors = serializers.DictField(  # type: ignore[assignment]
        child=serializers.ListField(child=serializers.CharField())
    )


class BatchResultSerializer(serializers.Serializer[Any]):
    received = serializers.IntegerField()
    created = serializers.IntegerField()
    duplicates = serializers.IntegerField()
    rejected = RejectionSerializer(many=True)


class SmsOutcomeSerializer(serializers.Serializer[Any]):
    source_record_id = serializers.CharField()
    status = serializers.ChoiceField(
        choices=["parsed", "unparsed", "rejected", "duplicate", "invalid"]
    )
    template = serializers.CharField(allow_blank=True)
    reason = serializers.CharField(allow_blank=True)


class SmsBatchResultSerializer(serializers.Serializer[Any]):
    received = serializers.IntegerField()
    parsed = serializers.IntegerField()
    unparsed = serializers.IntegerField()
    rejected = serializers.IntegerField()
    duplicates = serializers.IntegerField()
    transactions_created = serializers.IntegerField()
    results = SmsOutcomeSerializer(many=True)
    invalid = RejectionSerializer(many=True)


class CollectionSettingsSerializer(serializers.ModelSerializer[CollectionSettings]):
    paused = serializers.BooleanField(read_only=True)
    device_supported = serializers.SerializerMethodField()

    class Meta:
        model = CollectionSettings
        fields = ["enabled", "paused", "retention_days", "last_upload_at", "device_supported"]
        read_only_fields = fields

    def get_device_supported(self, obj: CollectionSettings) -> bool:
        return bool(obj.device.platform == "android")


class CollectionSettingsUpdateSerializer(serializers.Serializer[Any]):
    enabled = serializers.BooleanField(required=False)
    paused = serializers.BooleanField(required=False)
    retention_days = serializers.IntegerField(
        required=False, min_value=1, max_value=MAX_RETENTION_DAYS
    )


class PurgeResultSerializer(serializers.Serializer[Any]):
    deleted = serializers.DictField(child=serializers.IntegerField())
