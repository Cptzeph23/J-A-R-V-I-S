from __future__ import annotations

from typing import Any

from rest_framework import serializers

from ..models import Category, Notification, NotificationDelivery, Priority


class DeliverySerializer(serializers.ModelSerializer[NotificationDelivery]):
    device_id = serializers.UUIDField(read_only=True)
    device_name = serializers.CharField(source="device.name", read_only=True)

    class Meta:
        model = NotificationDelivery
        fields = [
            "id",
            "device_id",
            "device_name",
            "provider",
            "status",
            "attempts",
            "last_error",
            "next_attempt_at",
            "sent_at",
            "acked_at",
        ]
        read_only_fields = fields


class NotificationSerializer(serializers.ModelSerializer[Notification]):
    deliveries = DeliverySerializer(many=True, read_only=True)

    class Meta:
        model = Notification
        fields = [
            "id",
            "category",
            "priority",
            "title",
            "body",
            "data",
            "group_count",
            "state",
            "reason",
            "scheduled_for",
            "created_at",
            "read_at",
            "deliveries",
        ]
        read_only_fields = fields


class CategoryPreferenceSerializer(serializers.Serializer[Any]):
    category = serializers.ChoiceField(choices=Category.choices)
    enabled = serializers.BooleanField()
    min_priority = serializers.ChoiceField(choices=Priority.choices, default="low")


class QuietHoursSerializer(serializers.Serializer[Any]):
    start = serializers.TimeField(allow_null=True, format="%H:%M", input_formats=["%H:%M"])
    end = serializers.TimeField(allow_null=True, format="%H:%M", input_formats=["%H:%M"])
    critical_overrides_quiet = serializers.BooleanField(default=False)
    timezone = serializers.CharField(read_only=True)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if (attrs.get("start") is None) != (attrs.get("end") is None):
            raise serializers.ValidationError("Give both start and end, or neither.")
        return attrs


class PreferencesSerializer(serializers.Serializer[Any]):
    preferences = CategoryPreferenceSerializer(many=True, required=False)
    quiet_hours = QuietHoursSerializer(required=False)

    def validate_preferences(self, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen = [item["category"] for item in value]
        if len(seen) != len(set(seen)):
            raise serializers.ValidationError("Each category may appear once.")
        return value
