"""Email card (FR-DSH-005): counts from synced mail metadata. Explicit when mail is not usable."""

from __future__ import annotations

from typing import Any

from django.db.models import Count, Q

from apps.accounts.models import User
from apps.integrations.models import Integration, IntegrationStatus, Kind
from apps.mailbox.models import MailMessage

from ._collection import unavailable_card

SOURCE = "gmail"


def email_card(owner: User) -> dict[str, Any]:
    integration = (
        Integration.objects.for_owner(owner)
        .filter(kind=Kind.MAIL)
        .exclude(status=IntegrationStatus.REVOKED)
        .first()
    )
    if integration is None:
        return unavailable_card("none", "mail_not_connected")
    if integration.status == IntegrationStatus.REAUTH_REQUIRED:
        return unavailable_card(SOURCE, "reconnect_needed", integration.last_synced_at)
    if integration.last_synced_at is None:
        return unavailable_card(SOURCE, "first_sync_pending")

    inbox = Q(labels__contains=["INBOX"])
    counts = (
        MailMessage.objects.for_owner(owner)
        .filter(integration=integration)
        .aggregate(
            unread=Count("id", filter=inbox & Q(is_unread=True)),
            important_unread=Count("id", filter=inbox & Q(is_unread=True, is_important=True)),
            needs_reply=Count("id", filter=inbox & Q(needs_reply=True)),
        )
    )
    return {
        "available": True,
        "reason": None,
        "source": SOURCE,
        "data_as_of": integration.last_synced_at,
        "degraded": integration.status != IntegrationStatus.CONNECTED,
        "account": integration.external_account_id,
        "unread": counts["unread"],
        "important_unread": counts["important_unread"],
        "needs_reply": counts["needs_reply"],
        "scope_note": "Counts cover the most recent synced inbox messages, not the whole mailbox.",
    }
