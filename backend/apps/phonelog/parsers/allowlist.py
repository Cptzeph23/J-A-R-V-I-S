"""Sender allowlist for financial SMS (threat T14).

Only messages whose sender id is on the allowlist are ever parsed. The comparison is exact
after trimming and casefolding, never a substring match: "MPESA-REFUND" or "MPESA " with a
lookalike character must not pass.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable


def _normalize(sender: str) -> str:
    return unicodedata.normalize("NFKC", sender).strip().casefold()


def is_allowed_sender(sender: str, allowed: Iterable[str]) -> bool:
    candidate = _normalize(sender)
    if not candidate:
        return False
    return any(candidate == _normalize(item) for item in allowed if item.strip())
