from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.integrations.models import Integration, Kind, Provider


class IntegrationSerializer(serializers.ModelSerializer[Integration]):
    class Meta:
        model = Integration
        fields = [
            "id",
            "provider",
            "kind",
            "status",
            "external_account_id",
            "granted_scopes",
            "last_synced_at",
            "next_sync_after",
            "consecutive_failures",
            "last_error",
            "created_at",
        ]
        read_only_fields = fields


class ConnectRequestSerializer(serializers.Serializer[Any]):
    provider = serializers.ChoiceField(choices=Provider.values)
    kind = serializers.ChoiceField(choices=Kind.values)


class ConnectResponseSerializer(serializers.Serializer[Any]):
    authorization_url = serializers.URLField()
