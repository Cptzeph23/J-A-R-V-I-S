"""Gmail metadata sync (SRS-INT / scenarios 3 and 10).

Incremental by history cursor. The cursor only moves in the same transaction that stores the
messages it covers, so an interrupted run resumes exactly where it stopped. An expired cursor
(the provider keeps history for a limited time) triggers a full re-sync. Provider trouble
backs off with jitter and marks the integration degraded; nothing already stored is touched.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import structlog
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.common import secretbox
from apps.integrations.models import Integration, Kind
from apps.integrations.providers.base import (
    HistoryExpired,
    MailProvider,
    MessageMeta,
    ProviderError,
)
from apps.integrations.providers.registry import get_mail_provider
from apps.integrations.services import syncing
from apps.integrations.services.credentials import access_token_for
from apps.integrations.services.errors import IntegrationUnusableError
from apps.integrations.services.syncing import backoff_seconds

from .classify import Classification, classify
from .hashing import sender_hash
from .models import MailMessage

logger = structlog.get_logger(__name__)
SUBJECT_MAX = 500
__all__ = ["SyncResult", "backoff_seconds", "run_sync"]


@dataclass(slots=True)
class SyncResult:
    outcome: str  # synced | partial | busy | unusable | degraded | reauth_required
    stored: int = 0
    deleted: int = 0
    full: bool = False


def run_sync(integration_id: uuid.UUID, *, now: datetime | None = None) -> SyncResult:
    moment = now or timezone.now()
    integration = syncing.claim(integration_id, Kind.MAIL, moment)
    if integration is None:
        return SyncResult("busy")
    try:
        return _run(integration, moment)
    finally:
        syncing.release(integration.pk)


def _run(integration: Integration, now: datetime) -> SyncResult:
    provider = get_mail_provider(integration.provider)
    try:
        token = access_token_for(integration, now=now)
        if integration.sync_cursor:
            try:
                result = _incremental(integration, provider, token, now)
            except HistoryExpired:
                logger.info("mail_history_expired", integration=str(integration.pk))
                Integration.objects.filter(pk=integration.pk).update(sync_cursor="")
                integration.sync_cursor = ""
                result = _full(integration, provider, token, now)
        else:
            result = _full(integration, provider, token, now)
    except IntegrationUnusableError:
        return SyncResult("unusable")
    except ProviderError as exc:
        return SyncResult(syncing.settle_failure(integration, exc, now))

    more = result.outcome == "partial"
    syncing.settle_success(
        integration, now, next_in_seconds=0 if more else settings.MAIL_SYNC_INTERVAL_SECONDS
    )
    return result


def _upsert(integration: Integration, meta: MessageMeta) -> bool:
    """Store one message; True when it was not stored before."""
    own = integration.external_account_id.casefold()
    verdict = classify(
        labels=meta.labels, bulk_headers=meta.bulk_headers, from_self=meta.from_address == own
    )
    row_id = (
        MailMessage.objects.filter(integration=integration, provider_message_id=meta.id)
        .values_list("pk", flat=True)
        .first()
    )
    pk = row_id or uuid.uuid4()
    MailMessage.objects.update_or_create(
        integration=integration,
        provider_message_id=meta.id,
        defaults={
            "id": pk,
            "owner_id": integration.owner_id,
            "thread_id": meta.thread_id,
            "received_at": meta.received_at,
            "from_hash": sender_hash(integration.owner_id, meta.from_address),
            "subject_sealed": secretbox.seal(meta.subject[:SUBJECT_MAX], f"mail.subject:{pk}"),
            "labels": list(meta.labels),
            "is_unread": verdict.is_unread,
            "is_important": verdict.is_important,
            "needs_reply": verdict.needs_reply,
            "category": verdict.category,
            "classification": verdict.as_dict(),
            "history_id": meta.history_id,
        },
    )
    if row_id is None:
        _announce(integration, pk, meta, verdict)
    return row_id is None


def _full(
    integration: Integration, provider: MailProvider, token: str, now: datetime
) -> SyncResult:
    # Read the mailbox position first: anything arriving while we list is then seen by the
    # next incremental run instead of falling into a gap.
    start_position = provider.profile(token).history_id
    wanted = settings.MAIL_INITIAL_SYNC_MAX
    ids: list[str] = []
    page = ""
    while len(ids) < wanted:
        batch, page = provider.list_recent_ids(
            token, max_results=wanted - len(ids), page_token=page
        )
        ids.extend(batch)
        if not page or not batch:
            break
    seen: list[MessageMeta] = []
    for message_id in ids:
        meta = provider.get_metadata(token, message_id)
        if meta is None:
            continue
        with transaction.atomic():
            _upsert(integration, meta)
        seen.append(meta)

    deleted = 0
    listed_everything = len(ids) < wanted  # the inbox ended before the cap was reached
    with transaction.atomic():
        stale = MailMessage.objects.filter(integration=integration).exclude(
            provider_message_id__in=[m.id for m in seen]
        )
        if not listed_everything:
            # Only the newest `wanted` were listed: judge rows inside that window only.
            oldest = min((m.received_at for m in seen), default=None)
            stale = stale.filter(received_at__gte=oldest) if oldest else stale.none()
        deleted = stale.count()
        stale.delete()
        Integration.objects.filter(pk=integration.pk).update(sync_cursor=start_position)
    return SyncResult("synced", stored=len(seen), deleted=deleted, full=True)


def _incremental(
    integration: Integration, provider: MailProvider, token: str, now: datetime
) -> SyncResult:
    cursor = integration.sync_cursor
    stored = deleted = 0
    page_token = ""  # nosec B105 - pagination cursor, not a credential
    budget = settings.MAIL_SYNC_MAX_MESSAGES_PER_RUN
    while True:
        page = provider.history(token, start_history_id=cursor, page_token=page_token)
        metas: list[MessageMeta] = []
        gone = list(page.deleted_ids)
        for message_id in page.changed_ids:
            meta = provider.get_metadata(token, message_id)
            if meta is None:
                gone.append(message_id)
            else:
                metas.append(meta)
        drained = not page.next_page_token
        new_cursor = (page.history_id or cursor) if drained else (page.last_record_id or cursor)
        with transaction.atomic():
            for meta in metas:
                _upsert(integration, meta)
            if gone:
                deleted += MailMessage.objects.filter(
                    integration=integration, provider_message_id__in=gone
                ).delete()[0]
            Integration.objects.filter(pk=integration.pk).update(sync_cursor=new_cursor)
        stored += len(metas)
        if drained:
            return SyncResult("synced", stored=stored, deleted=deleted)
        # Not drained: continue from the new cursor (a fresh history query), within budget.
        cursor, page_token = new_cursor, ""
        budget -= len(page.changed_ids) or 1
        if budget <= 0:
            return SyncResult("partial", stored=stored, deleted=deleted)


NOTIFY_WITHIN = timedelta(hours=24)


def _announce(
    integration: Integration, pk: uuid.UUID, meta: MessageMeta, verdict: Classification
) -> None:
    """A newly arrived message that matters becomes an event. Only incremental syncs announce:
    the first full sync stores history, and a backlog must not become a burst of notifications."""
    if not integration.sync_cursor or not verdict.is_unread:
        return
    if not (verdict.is_important or verdict.needs_reply):
        return
    if meta.received_at < timezone.now() - NOTIFY_WITHIN:
        return
    from apps.events.models import Source
    from apps.events.services.ingest import safe_ingest

    safe_ingest(
        integration.owner_id,
        Source.GMAIL,
        f"mail:{meta.id}",
        "mail.important",
        {
            "mail_id": str(pk),
            "important": verdict.is_important,
            "needs_reply": verdict.needs_reply,
        },
    )
