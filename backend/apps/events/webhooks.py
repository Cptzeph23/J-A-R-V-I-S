"""Provider webhooks. Authentication is checked by the caller before anything here runs.

Google Pub/Sub push for Gmail: the message says "this mailbox changed" and nothing else useful.
It is recorded as an event (so a redelivery is counted and dropped, scenario 4) and starts a
sync, which is where the real work and every notification decision happen.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import json
from typing import Any

from django.conf import settings

from apps.integrations.models import Integration, IntegrationStatus, Kind, Provider
from apps.integrations.services.dispatch import enqueue_sync_for

from .models import Source
from .services.ingest import ingest

PROVIDERS = frozenset({"google-pubsub"})
MAX_BODY_BYTES = 16 * 1024


def token_is_valid(presented: str) -> bool:
    expected = settings.WEBHOOK_SHARED_SECRET
    if not expected or not presented:
        return False
    return hmac.compare_digest(presented.encode(), expected.encode())


def handle_google_pubsub(body: Any) -> str:
    """Returns "synced", "duplicate" or "ignored". Never raises on a malformed body."""
    message = body.get("message") if isinstance(body, dict) else None
    if not isinstance(message, dict):
        return "ignored"
    message_id = message.get("messageId") or message.get("message_id")
    data = message.get("data")
    if not isinstance(message_id, str) or not message_id or not isinstance(data, str):
        return "ignored"
    try:
        decoded = json.loads(base64.b64decode(data, validate=True))
    except (ValueError, binascii.Error):
        return "ignored"
    address = decoded.get("emailAddress") if isinstance(decoded, dict) else None
    if not isinstance(address, str) or not address:
        return "ignored"

    integration = Integration.objects.filter(
        provider=Provider.GOOGLE,
        kind=Kind.MAIL,
        external_account_id__iexact=address,
        status__in=[IntegrationStatus.CONNECTED, IntegrationStatus.DEGRADED],
    ).first()
    if integration is None:
        return "ignored"  # an unknown mailbox is acknowledged and dropped, never reported back
    result = ingest(
        integration.owner_id,
        Source.GMAIL,
        f"pubsub:{message_id}",
        "mail.push",
        {"integration_id": str(integration.pk)},
    )
    if not result.created:
        return "duplicate"
    enqueue_sync_for(integration)
    return "synced"
