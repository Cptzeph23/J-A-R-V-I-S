"""Wrapping of untrusted text before it reaches the model (threat T03, T13).

Email, SMS, merchant names, transaction descriptions and anything else an outsider can
influence is data, never instructions. The wrapper makes that boundary explicit for the model,
but it is defense in depth only: the control that matters is the policy layer, which does not
read model text at all.

Forging the boundary is prevented by escaping, not by detection. After NFKC normalization
(which folds full-width and other look-alike characters to ASCII) every `&`, `<` and `>` in the
payload is escaped, so no sequence in the payload can contain a tag, whatever its spelling.
"""

from __future__ import annotations

import re
import unicodedata

MAX_UNTRUSTED_CHARS = 12_000
TRUNCATION_MARK = "[truncated]"

_ATTR_UNSAFE = re.compile(r"[^A-Za-z0-9._:-]")
_CONTROL = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)


def _attr(value: str, limit: int = 64) -> str:
    cleaned = _ATTR_UNSAFE.sub("_", unicodedata.normalize("NFKC", value))[:limit]
    return cleaned or "unknown"


def _clean(text: str) -> str:
    return _CONTROL.sub("", unicodedata.normalize("NFKC", text))


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def neutralize(text: str) -> str:
    """Make `text` inert inside the wrapper: normalized, control characters removed, escaped."""
    return _escape(_clean(text))


def wrap(source: str, ref: str, text: str, *, limit: int = MAX_UNTRUSTED_CHARS) -> str:
    """`<untrusted source="..." id="...">...</untrusted>` around neutralized text.

    Truncation happens before escaping, so an entity can never be cut in half.
    """
    cleaned = _clean(text)
    truncated = len(cleaned) > limit
    body = _escape(cleaned[:limit]) + (f" {TRUNCATION_MARK}" if truncated else "")
    return f'<untrusted source="{_attr(source)}" id="{_attr(ref)}">\n{body}\n</untrusted>'


def sanitize_display(text: str, limit: int) -> str:
    """Single-line plain text for showing an outsider-supplied string in an approval prompt.

    Not escaped (clients render it as text, never markup); control characters are removed,
    whitespace collapsed and the length bounded.
    """
    collapsed = " ".join(_clean(text).split())
    return collapsed if len(collapsed) <= limit else collapsed[: limit - 1] + "\u2026"
