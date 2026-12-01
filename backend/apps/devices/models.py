"""Device sessions and refresh tokens.

A Device is one signed-in client. Revoking a device invalidates its access tokens
immediately (authentication checks the row on every request) and all its refresh
tokens. A device may also hold one push registration (sealed token, provider).
"""

from __future__ import annotations

from datetime import datetime

from django.db import models
from django.utils import timezone

from apps.common.models import OwnedModel


class DevicePlatform(models.TextChoices):
    ANDROID = "android", "Android"
    IOS = "ios", "iOS"
    WEB = "web", "Web"
    DESKTOP = "desktop", "Desktop"


class Device(OwnedModel):
    platform = models.CharField(max_length=16, choices=DevicePlatform.choices)
    name = models.CharField(max_length=100)
    app_version = models.CharField(max_length=32, blank=True, default="")
    last_seen_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    # Push registration (Phase 8). The token is sealed; the hash only finds a token that moved.
    push_provider = models.CharField(max_length=8, blank=True, default="")
    push_token_sealed = models.TextField(blank=True, default="")
    push_token_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    push_registered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "devices"
        indexes = [models.Index(fields=["owner", "revoked_at"], name="devices_owner_revoked_idx")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(platform__in=["android", "ios", "web", "desktop"]),
                name="devices_platform_valid",
            ),
        ]

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None

    def __str__(self) -> str:
        return f"{self.name} ({self.platform})"


class RefreshToken(OwnedModel):
    """One rotating refresh token. Only the SHA-256 of the secret is stored.

    Tokens form a family (one login = one family). Each use marks the token used and
    issues the next one in the same family; presenting a used token again is treated as
    theft and revokes the family and the device.
    """

    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="refresh_tokens")
    family_id = models.UUIDField(db_index=True)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "refresh_tokens"

    def is_expired(self, now: datetime | None = None) -> bool:
        return self.expires_at <= (now or timezone.now())
