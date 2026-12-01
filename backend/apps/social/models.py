"""Social publishing data (ADR-017).

A post is only ever published by `services.posts.execute_publish`, and only from the `queued`
state, which is reachable only through an owner approval of exactly this text, link and Page
(`approved_sha256`). The Graph API has no idempotency key, so duplicate protection is ours:
one publish attempt at a time under a lease, and an unknown outcome is `uncertain`, never
retried blindly.
"""

from __future__ import annotations

from django.db import models

from apps.approvals.models import Approval
from apps.common.models import OwnedModel


class Provider(models.TextChoices):
    FACEBOOK = "facebook", "Facebook Page"


class AccountStatus(models.TextChoices):
    CONNECTED = "connected", "Connected"
    REAUTH_REQUIRED = "reauth_required", "Reconnect needed"
    REVOKED = "revoked", "Disconnected"


class SocialAccount(OwnedModel):
    """The one Page the owner publishes to. The Page token is sealed; deleting it is what
    "disconnect" means."""

    provider = models.CharField(max_length=16, choices=Provider.choices, default=Provider.FACEBOOK)
    page_id = models.CharField(max_length=64)
    page_name = models.CharField(max_length=200)
    status = models.CharField(
        max_length=20, choices=AccountStatus.choices, default=AccountStatus.CONNECTED
    )
    token_sealed = models.TextField(blank=True, default="")
    key_id = models.CharField(max_length=32, blank=True, default="")
    connected_at = models.DateTimeField()
    last_error = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "social_accounts"
        constraints = [
            models.UniqueConstraint(fields=["owner"], name="social_one_account_per_owner"),
            models.CheckConstraint(
                condition=models.Q(status__in=AccountStatus.values), name="social_acct_status_valid"
            ),
        ]

    @property
    def is_active(self) -> bool:
        return self.status == AccountStatus.CONNECTED and bool(self.token_sealed)


class ConnectState(OwnedModel):
    """A single-use authorization state, then (when the login offers several Pages) the sealed
    candidate list waiting for the owner's choice."""

    state_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    candidates_sealed = models.TextField(blank=True, default="")
    candidates_expire_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "social_connect_states"


class PostState(models.TextChoices):
    DRAFT = "draft"
    APPROVED = "approved"
    QUEUED = "queued"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    FAILED = "failed"  # definitely not published; approving again allows a retry
    UNCERTAIN = "uncertain"  # may or may not be live; never retried until resolved
    CANCELLED = "cancelled"


class PostSource(models.TextChoices):
    OWNER = "owner"
    ASSISTANT = "assistant"


class SocialPost(OwnedModel):
    account = models.ForeignKey(
        SocialAccount, null=True, on_delete=models.SET_NULL, related_name="posts"
    )
    page_id = models.CharField(max_length=64)  # copied: a post stays tied to the Page it was for
    page_name = models.CharField(max_length=200)
    text = models.TextField()
    link = models.CharField(max_length=500, blank=True, default="")
    content_sha256 = models.CharField(max_length=64)
    state = models.CharField(max_length=12, choices=PostState.choices, default=PostState.DRAFT)
    source = models.CharField(max_length=12, choices=PostSource.choices, default=PostSource.OWNER)
    tainted = models.BooleanField(default=False)
    request_key = models.CharField(max_length=128, blank=True, default="")

    approved_at = models.DateTimeField(null=True, blank=True)
    approved_sha256 = models.CharField(max_length=64, blank=True, default="")
    approval_expires_at = models.DateTimeField(null=True, blank=True)
    approved_via = models.CharField(max_length=24, blank=True, default="")
    approval = models.ForeignKey(
        Approval, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    queued_at = models.DateTimeField(null=True, blank=True)
    publish_attempts = models.PositiveIntegerField(default=0)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    external_post_id = models.CharField(max_length=128, blank=True, default="")
    published_at = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "social_posts"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["owner", "state"], name="social_post_owner_state_idx"),
            models.Index(fields=["state", "updated_at"], name="social_post_state_upd_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(state__in=PostState.values), name="social_post_state_valid"
            ),
            # The same assistant step can never create two posts.
            models.UniqueConstraint(
                fields=["owner", "request_key"],
                condition=~models.Q(request_key=""),
                name="social_post_request_key_uniq",
            ),
            # A post that is live or in flight must have been approved for exactly its content.
            models.CheckConstraint(
                condition=~models.Q(state__in=["queued", "publishing", "published"])
                | models.Q(approved_sha256=models.F("content_sha256")),
                name="social_post_live_means_approved",
            ),
        ]


class PostMetric(OwnedModel):
    post = models.ForeignKey(SocialPost, on_delete=models.CASCADE, related_name="metrics")
    fetched_at = models.DateTimeField()
    reactions = models.PositiveIntegerField()
    comments = models.PositiveIntegerField()
    shares = models.PositiveIntegerField()

    class Meta:
        db_table = "social_post_metrics"
        ordering = ["-fetched_at"]
        indexes = [models.Index(fields=["post", "-fetched_at"], name="social_metric_post_idx")]
