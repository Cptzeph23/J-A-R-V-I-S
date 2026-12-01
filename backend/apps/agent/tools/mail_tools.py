"""Read-only mail tools. Subjects and bodies are written by outsiders, so results are untrusted."""

from __future__ import annotations

import uuid
from typing import Any

from django.conf import settings
from pydantic import Field

from apps.common import secretbox
from apps.integrations.models import Integration, IntegrationStatus, Kind
from apps.integrations.providers.base import ProviderError
from apps.integrations.providers.registry import get_mail_provider
from apps.integrations.services.credentials import access_token_for
from apps.integrations.services.errors import IntegrationUnusableError
from apps.mailbox.models import MailMessage

from ..services.executor import ToolError
from .base import PERM_MAIL_READ, Tool, ToolContext, ToolInput


class ListInput(ToolInput):
    unread_only: bool = False
    needs_reply_only: bool = False
    limit: int = Field(default=10, ge=1, le=20)


class ReadInput(ToolInput):
    message_id: uuid.UUID = Field(description="The id from mail_list_recent")


def _subject(row: MailMessage) -> str:
    try:
        return secretbox.open_sealed(row.subject_sealed, f"mail.subject:{row.pk}")
    except secretbox.SecretBoxError:
        return ""


def _list(ctx: ToolContext, args: ListInput) -> dict[str, Any]:
    if (
        not Integration.objects.for_owner(ctx.owner)
        .filter(
            kind=Kind.MAIL, status__in=[IntegrationStatus.CONNECTED, IntegrationStatus.DEGRADED]
        )
        .exists()
    ):
        return {"available": False, "reason": "mail_not_connected", "messages": []}
    queryset = MailMessage.objects.for_owner(ctx.owner)
    if args.unread_only:
        queryset = queryset.filter(is_unread=True)
    if args.needs_reply_only:
        queryset = queryset.filter(needs_reply=True)
    return {
        "available": True,
        "messages": [
            {
                "id": str(m.pk),
                "received_at": m.received_at.isoformat(),
                "subject": _subject(m),
                "is_unread": m.is_unread,
                "is_important": m.is_important,
                "needs_reply": m.needs_reply,
                "category": m.category,
            }
            for m in queryset[: args.limit]
        ],
    }


def _read(ctx: ToolContext, args: ReadInput) -> dict[str, Any]:
    row = (
        MailMessage.objects.for_owner(ctx.owner)
        .select_related("integration")
        .filter(pk=args.message_id)
        .first()
    )
    if row is None:
        raise ToolError("not_found", "No such message.")
    integration = row.integration
    try:
        token = access_token_for(integration)
        body = get_mail_provider(integration.provider).get_body_text(
            token, row.provider_message_id, max_chars=settings.MAIL_BODY_MAX_CHARS
        )
    except IntegrationUnusableError as exc:
        raise ToolError("mail_unavailable", "The mailbox needs to be reconnected.") from exc
    except ProviderError as exc:
        raise ToolError("mail_unavailable", "The mail provider could not be reached.") from exc
    if body is None:
        raise ToolError("not_found", "That message no longer exists.")
    return {"id": str(row.pk), "subject": _subject(row), "body": body}


TOOLS: list[Tool] = [
    Tool(
        name="mail_list_recent",
        description="Recent inbox messages (subject, time, unread, needs-reply), newest first.",
        input_model=ListInput,
        handler=_list,
        permission=PERM_MAIL_READ,
        untrusted_result=True,
    ),
    Tool(
        name="mail_read_message",
        description="Read the text of one message by the id from mail_list_recent.",
        input_model=ReadInput,
        handler=_read,
        permission=PERM_MAIL_READ,
        untrusted_result=True,
    ),
]
