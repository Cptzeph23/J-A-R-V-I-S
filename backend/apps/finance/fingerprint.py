"""Transaction fingerprints: the identity used to stop duplicate imports (SRS-FIN-02).

With a provider reference (for example an M-Pesa transaction code) the reference alone
identifies the transaction, so differently formatted exports of the same record still
collide. Without one, the identity is date + signed amount + currency + normalized
description. Manual entries get a random fingerprint because the owner is deliberately
recording them (two identical coffees are two coffees).

Bumping FINGERPRINT_VERSION would make every old row look new to the importer; change it
only together with a data migration.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import date

from .domain import normalize_text

FINGERPRINT_VERSION = "v1"
_SEP = "\x1f"


def _digest(parts: list[str]) -> str:
    return hashlib.sha256(_SEP.join(parts).encode("utf-8")).hexdigest()


def import_fingerprint(
    *,
    owner_id: uuid.UUID | str,
    account_id: uuid.UUID | str,
    posted_on: date,
    amount_minor: int,
    currency: str,
    description: str,
    provider_ref: str = "",
) -> str:
    reference = normalize_text(provider_ref)
    if reference:
        return _digest(
            [FINGERPRINT_VERSION, "ref", str(owner_id), str(account_id), currency, reference]
        )
    return _digest(
        [
            FINGERPRINT_VERSION,
            "row",
            str(owner_id),
            str(account_id),
            posted_on.isoformat(),
            str(amount_minor),
            currency,
            normalize_text(description),
        ]
    )


def manual_fingerprint() -> str:
    return _digest([FINGERPRINT_VERSION, "manual", uuid.uuid4().hex])
