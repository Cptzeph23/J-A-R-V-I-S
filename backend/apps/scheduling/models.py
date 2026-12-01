from __future__ import annotations

from django.db import models
from django.db.models import F, Q

from apps.common.models import OwnedModel
from apps.integrations.models import Integration


class EventStatus(models.TextChoices):
    CONFIRMED = "confirmed", "Confirmed"
    TENTATIVE = "tentative", "Tentative"


class CalendarEvent(OwnedModel):
    """One occurrence. Repeating events are stored expanded, one row per occurrence in the sync
    window. Descriptions and attendee addresses are never stored; title and location are sealed."""

    integration = models.ForeignKey(Integration, on_delete=models.CASCADE, related_name="events")
    provider_event_id = models.CharField(max_length=256)
    recurring_event_id = models.CharField(max_length=256, blank=True, default="")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()  # exclusive
    all_day = models.BooleanField(default=False)
    timezone = models.CharField(max_length=64, default="UTC")
    title_sealed = models.TextField(blank=True, default="")
    location_sealed = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=12, choices=EventStatus.choices, default=EventStatus.CONFIRMED
    )
    # Whether the event occupies the owner's time. All-day, free-marked and declined events do not.
    blocks_time = models.BooleanField(default=True)
    self_response = models.CharField(max_length=16, blank=True, default="")
    is_organizer = models.BooleanField(default=False)
    attendee_count = models.PositiveIntegerField(default=0)
    has_conference = models.BooleanField(default=False)
    etag = models.CharField(max_length=128, blank=True, default="")
    provider_updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["starts_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["integration", "provider_event_id"], name="calendar_one_row_per_event"
            ),
            models.CheckConstraint(
                condition=Q(ends_at__gte=F("starts_at")), name="calendar_event_ends_after_start"
            ),
        ]
        indexes = [models.Index(fields=["owner", "starts_at"], name="calendar_owner_start_idx")]
