from __future__ import annotations

from typing import Any

from rest_framework import serializers

from ..models import SocialAccount, SocialPost
from ..services import content


class SocialAccountSerializer(serializers.ModelSerializer[SocialAccount]):
    class Meta:
        model = SocialAccount
        fields = ["id", "provider", "page_id", "page_name", "status", "connected_at", "last_error"]
        read_only_fields = fields


class SocialConnectResponseSerializer(serializers.Serializer[Any]):
    authorization_url = serializers.URLField()


class SocialCandidateSerializer(serializers.Serializer[Any]):
    page_id = serializers.CharField()
    name = serializers.CharField()


class SocialSelectSerializer(serializers.Serializer[Any]):
    page_id = serializers.CharField(max_length=64)


class SocialPostSerializer(serializers.ModelSerializer[SocialPost]):
    class Meta:
        model = SocialPost
        fields = [
            "id",
            "page_id",
            "page_name",
            "text",
            "link",
            "content_sha256",
            "state",
            "source",
            "tainted",
            "approved_at",
            "approval_expires_at",
            "approved_via",
            "queued_at",
            "publish_attempts",
            "last_attempt_at",
            "external_post_id",
            "published_at",
            "error_code",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class SocialPostCreateSerializer(serializers.Serializer[Any]):
    text = serializers.CharField(max_length=content.MAX_TEXT, trim_whitespace=False)
    link = serializers.CharField(
        max_length=content.MAX_LINK, required=False, allow_blank=True, default=""
    )


class SocialPostUpdateSerializer(serializers.Serializer[Any]):
    text = serializers.CharField(max_length=content.MAX_TEXT, required=False, trim_whitespace=False)
    link = serializers.CharField(max_length=content.MAX_LINK, required=False, allow_blank=True)


class SocialApproveSerializer(serializers.Serializer[Any]):
    content_sha256 = serializers.CharField(min_length=64, max_length=64)
    confirmation = serializers.ChoiceField(choices=["tap"])


class SocialResolveSerializer(serializers.Serializer[Any]):
    outcome = serializers.ChoiceField(choices=["published", "not_published"])
