from __future__ import annotations

from django.db import models
from django.utils import timezone

from apps.common.models import OwnedModel


class Provider(models.TextChoices):
    GOOGLE = "google", "Google"


class Kind(models.TextChoices):
    MAIL = "mail", "Mail"
    CALENDAR = "calendar", "Calendar"


class IntegrationStatus(models.TextChoices):
    CONNECTED = "connected", "Connected"
    DEGRADED = "degraded", "Degraded"  # provider unavailable; retrying, nothing lost
    REAUTH_REQUIRED = "reauth_required", "Reconnect needed"  # grant expired or revoked at provider
    REVOKED = "revoked", "Disconnected"
    ERROR = "error", "Error"


class Integration(OwnedModel):
    provider = models.CharField(max_length=16, choices=Provider.choices)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    status = models.CharField(
        max_length=20, choices=IntegrationStatus.choices, default=IntegrationStatus.CONNECTED
    )
    granted_scopes = models.JSONField(default=list)
    external_account_id = models.CharField(max_length=320, blank=True, default="")
    sync_cursor = models.CharField(max_length=64, blank=True, default="")
    last_synced_at = models.DateTimeField(null=True, blank=True)
    next_sync_after = models.DateTimeField(null=True, blank=True)
    sync_lease_until = models.DateTimeField(null=True, blank=True)
    consecutive_failures = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=64, blank=True, default="")  # a code, never text

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "provider", "kind"], name="integration_one_per_owner_kind"
            ),
        ]

    @property
    def is_active(self) -> bool:
        return self.status in {IntegrationStatus.CONNECTED, IntegrationStatus.DEGRADED}


class OAuthCredential(OwnedModel):
    """Sealed tokens. Deleting the row is what "disconnect" means for the secrets."""

    integration = models.OneToOneField(
        Integration, on_delete=models.CASCADE, related_name="credential"
    )
    access_token_sealed = models.TextField()
    refresh_token_sealed = models.TextField()
    expires_at = models.DateTimeField()
    key_id = models.CharField(max_length=32)

    def expiring(self, now: object, margin_seconds: int = 90) -> bool:
        from datetime import timedelta

        return now >= self.expires_at - timedelta(seconds=margin_seconds)  # type: ignore[operator]


class OAuthState(OwnedModel):
    """One pending authorization. Single use; only the hash of `state` is stored."""

    state_hash = models.CharField(max_length=64, unique=True)
    provider = models.CharField(max_length=16, choices=Provider.choices)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    scopes = models.JSONField(default=list)
    code_verifier_sealed = models.TextField()
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)

    def is_usable(self, now: object | None = None) -> bool:
        moment = now or timezone.now()
        return self.consumed_at is None and moment < self.expires_at  # type: ignore[operator]
