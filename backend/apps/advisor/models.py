"""Recommendations (docs/05-database-schema.md `recommendations`).

A recommendation is a stored, reviewable object, never free text. Its `payload` must contain
data, assumptions, impact, tradeoffs, uncertainty and tracking (enforced by the engine and,
independently, by a database CHECK on the top-level keys).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.db import models

from apps.common.models import OwnedModel

REQUIRED_PAYLOAD_KEYS = ["data", "assumptions", "impact", "tradeoffs", "uncertainty", "tracking"]


class RecommendationState(models.TextChoices):
    NEW = "new", "New"
    ACCEPTED = "accepted", "Accepted"
    REJECTED = "rejected", "Rejected"
    EXPIRED = "expired", "No longer applies"


class RejectReason(models.TextChoices):
    NOT_RELEVANT = "not_relevant", "Not relevant to me"
    ALREADY_HANDLED = "already_handled", "Already dealt with"
    DISAGREE = "disagree", "I disagree"
    OTHER = "other", "Other"


class Recommendation(OwnedModel):
    kind = models.CharField(max_length=32)
    # Identifies the subject (a merchant, a budget, a category and month) so refreshing
    # never creates a second open recommendation for the same thing.
    dedupe_key = models.CharField(max_length=200)
    title = models.CharField(max_length=200)
    summary = models.TextField()
    currency = models.CharField(max_length=3)
    estimated_monthly_minor = models.BigIntegerField()
    payload = models.JSONField()
    rules_version = models.PositiveIntegerField(default=1)
    state = models.CharField(
        max_length=16, choices=RecommendationState.choices, default=RecommendationState.NEW
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    reject_reason = models.CharField(max_length=24, blank=True, default="")
    review_on = models.DateField(null=True, blank=True)
    # Filled when the tracking window has passed: {"actual_minor", "baseline_minor",
    # "target_minor", "result": met|partial|not_met|inconclusive, "measured_on", ...}.
    outcome = models.JSONField(null=True, blank=True)

    class Meta:
        db_table = "recommendations"
        ordering = ["-created_at", "id"]
        indexes = [
            models.Index(fields=["owner", "state"], name="rec_owner_state_idx"),
            models.Index(fields=["state", "review_on"], name="rec_review_idx"),
        ]
        constraints = [
            # One open (new or accepted) recommendation per subject.
            models.UniqueConstraint(
                fields=["owner", "dedupe_key"],
                condition=models.Q(state__in=["new", "accepted"]),
                name="rec_one_open_per_subject",
            ),
            models.CheckConstraint(
                condition=models.Q(payload__has_keys=REQUIRED_PAYLOAD_KEYS),
                name="rec_payload_has_required_keys",
            ),
        ]

    @property
    def is_open(self) -> bool:
        return self.state in (RecommendationState.NEW, RecommendationState.ACCEPTED)

    def review_due(self, today: date) -> bool:
        return (
            self.state == RecommendationState.ACCEPTED
            and self.outcome is None
            and self.review_on is not None
            and self.review_on <= today
        )

    def __str__(self) -> str:
        return f"{self.kind}: {self.title[:50]}"


def payload_of(recommendation: Recommendation) -> dict[str, Any]:
    value = recommendation.payload
    return value if isinstance(value, dict) else {}
