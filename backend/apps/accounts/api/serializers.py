from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.devices.api.serializers import DeviceSerializer
from apps.devices.models import DevicePlatform


class DeviceInfoSerializer(serializers.Serializer[Any]):
    """Client-declared device details. Pass `id` to re-use an existing, non-revoked device."""

    id = serializers.UUIDField(required=False)
    platform = serializers.ChoiceField(choices=DevicePlatform.choices)
    name = serializers.CharField(max_length=100, trim_whitespace=True)
    app_version = serializers.CharField(
        max_length=32, required=False, allow_blank=True, default="", trim_whitespace=True
    )


class LoginRequestSerializer(serializers.Serializer[Any]):
    email = serializers.EmailField(max_length=254)
    # Bounded so a huge body cannot be used to burn CPU in the password hasher.
    password = serializers.CharField(max_length=256, trim_whitespace=False, write_only=True)
    device = DeviceInfoSerializer()


class RefreshRequestSerializer(serializers.Serializer[Any]):
    refresh_token = serializers.CharField(max_length=256, write_only=True)


class TokenResponseSerializer(serializers.Serializer[Any]):
    token_type = serializers.SerializerMethodField()
    access_token = serializers.CharField()
    access_expires_at = serializers.DateTimeField()
    refresh_token = serializers.CharField()
    refresh_expires_at = serializers.DateTimeField()
    device = DeviceSerializer()

    def get_token_type(self, obj: Any) -> str:
        return "Bearer"
