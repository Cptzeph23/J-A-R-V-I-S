from __future__ import annotations

from typing import Any

from rest_framework import serializers

from ..models import Device


class DeviceSerializer(serializers.ModelSerializer[Device]):
    is_current = serializers.SerializerMethodField()
    push_provider = serializers.CharField(read_only=True)
    push_enabled = serializers.SerializerMethodField()

    class Meta:
        model = Device
        fields = [
            "id",
            "platform",
            "name",
            "app_version",
            "last_seen_at",
            "revoked_at",
            "created_at",
            "is_current",
            "push_provider",
            "push_enabled",
        ]
        read_only_fields = fields

    def get_push_enabled(self, obj: Device) -> bool:
        return bool(obj.push_token_hash)

    def get_is_current(self, obj: Device) -> bool:
        current: Any = self.context.get("current_device_id")
        return current is not None and obj.id == current


class DeviceUpdateSerializer(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=100, trim_whitespace=True)


class PushTokenSerializer(serializers.Serializer[Any]):
    provider = serializers.ChoiceField(choices=["fcm", "apns"])
    token = serializers.CharField(min_length=20, max_length=4096, trim_whitespace=True)
