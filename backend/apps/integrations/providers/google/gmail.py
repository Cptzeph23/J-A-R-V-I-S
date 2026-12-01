"""Gmail REST (read only). Scope: https://www.googleapis.com/auth/gmail.readonly.

`gmail.metadata` would be narrower but cannot return bodies, which the assistant reads on
demand; the readonly scope is the minimum that supports that (docs/07 T09).
"""

from __future__ import annotations

import base64
import re
import urllib.parse
from datetime import UTC, datetime
from email.utils import parseaddr
from html import unescape
from typing import Any

from ..base import HistoryExpired, HistoryPage, MessageMeta, Profile, ProviderUnavailable
from . import http

BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
SCOPE_MAIL_READ = "https://www.googleapis.com/auth/gmail.readonly"
_BULK_HEADERS = ("list-unsubscribe", "list-id", "precedence", "auto-submitted")
_META_HEADERS = ("From", "Subject", "List-Unsubscribe", "List-Id", "Precedence", "Auto-Submitted")
_TAGS = re.compile(r"<[^>]+>")
_SCRIPT_STYLE = re.compile(r"(?is)<(script|style)\b.*?</\1>")


def _url(path: str, params: list[tuple[str, str]]) -> str:
    return f"{BASE}{path}?{urllib.parse.urlencode(params)}" if params else f"{BASE}{path}"


class GmailClient:
    def __init__(self, opener: http.Opener | None = None) -> None:
        self._opener = opener

    def _get(self, token: str, path: str, params: list[tuple[str, str]]) -> dict[str, Any]:
        return http.call("GET", _url(path, params), bearer=token, opener=self._opener)

    def profile(self, access_token: str) -> Profile:
        body = self._get(access_token, "/profile", [])
        email, history_id = body.get("emailAddress"), body.get("historyId")
        if not isinstance(email, str) or not history_id:
            raise ProviderUnavailable("profile response was incomplete")
        return Profile(email=email, history_id=str(history_id))

    def list_recent_ids(
        self, access_token: str, *, max_results: int, page_token: str = ""
    ) -> tuple[list[str], str]:
        params = [("maxResults", str(min(max_results, 500))), ("labelIds", "INBOX")]
        if page_token:
            params.append(("pageToken", page_token))
        body = self._get(access_token, "/messages", params)
        ids = [m["id"] for m in body.get("messages", []) if isinstance(m, dict) and "id" in m]
        return ids, str(body.get("nextPageToken", ""))

    def get_metadata(self, access_token: str, message_id: str) -> MessageMeta | None:
        params = [("format", "metadata")] + [("metadataHeaders", h) for h in _META_HEADERS]
        try:
            body = self._get(
                access_token, f"/messages/{urllib.parse.quote(message_id, safe='')}", params
            )
        except HistoryExpired:  # a 404 here means the message was deleted
            return None
        headers = {
            h.get("name", "").lower(): h.get("value", "")
            for h in body.get("payload", {}).get("headers", [])
            if isinstance(h, dict)
        }
        millis = body.get("internalDate")
        try:
            received = datetime.fromtimestamp(int(str(millis)) / 1000, tz=UTC)
        except (TypeError, ValueError):
            raise ProviderUnavailable("message had no usable date") from None
        return MessageMeta(
            id=str(body.get("id", message_id)),
            thread_id=str(body.get("threadId", "")),
            received_at=received,
            from_address=parseaddr(headers.get("from", ""))[1].lower(),
            subject=headers.get("subject", ""),
            labels=tuple(str(x) for x in body.get("labelIds", [])),
            bulk_headers=frozenset(h for h in _BULK_HEADERS if h in headers),
            history_id=str(body.get("historyId", "")),
        )

    def history(
        self, access_token: str, *, start_history_id: str, page_token: str = ""
    ) -> HistoryPage:
        params = [("startHistoryId", start_history_id), ("maxResults", "500")]
        params += [
            ("historyTypes", t)
            for t in ("messageAdded", "messageDeleted", "labelAdded", "labelRemoved")
        ]
        if page_token:
            params.append(("pageToken", page_token))
        body = self._get(access_token, "/history", params)  # 404 -> HistoryExpired
        changed: dict[str, None] = {}
        deleted: dict[str, None] = {}
        last = ""
        for record in body.get("history", []):
            last = str(record.get("id", last))
            for key in ("messagesAdded", "labelsAdded", "labelsRemoved"):
                for item in record.get(key, []):
                    changed[str(item["message"]["id"])] = None
            for item in record.get("messagesDeleted", []):
                deleted[str(item["message"]["id"])] = None
        for gone in deleted:
            changed.pop(gone, None)
        return HistoryPage(
            changed_ids=tuple(changed),
            deleted_ids=tuple(deleted),
            next_page_token=str(body.get("nextPageToken", "")),
            history_id=str(body.get("historyId", "")),
            last_record_id=last,
        )

    def get_body_text(self, access_token: str, message_id: str, *, max_chars: int) -> str | None:
        try:
            body = self._get(
                access_token,
                f"/messages/{urllib.parse.quote(message_id, safe='')}",
                [("format", "full")],
            )
        except HistoryExpired:
            return None
        plain, html = _collect(body.get("payload", {}))
        text = plain or _TAGS.sub(" ", _SCRIPT_STYLE.sub(" ", unescape(html)))
        return " ".join(text.split())[:max_chars]


def _collect(part: dict[str, Any], depth: int = 0) -> tuple[str, str]:
    """First text/plain and text/html bodies found; depth bounded against hostile nesting."""
    if depth > 8:
        return "", ""
    plain = html = ""
    mime = part.get("mimeType", "")
    data = part.get("body", {}).get("data")
    if data and mime in {"text/plain", "text/html"}:
        text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
        plain, html = (text, "") if mime == "text/plain" else ("", text)
    for child in part.get("parts", [])[:50]:
        p, h = _collect(child, depth + 1)
        plain, html = plain or p, html or h
    return plain, html
