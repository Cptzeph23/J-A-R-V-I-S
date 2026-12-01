"""Canonical form and SHA-256 of an approved action (SRS-AGT-03, threats T04, T11).

An approval binds the exact action: tool, arguments, owner, workflow and step. The hash is
computed when the approval is created, echoed back by the client when it decides, and
recomputed from the stored payload at execution time. A mismatch anywhere refuses the action.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from typing import Any


def canonical_json(value: Any) -> bytes:
    """Deterministic JSON: sorted keys, no whitespace, ASCII only, no NaN or Infinity."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def payload_sha256(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(dict(payload))).hexdigest()


def build_action_payload(
    *,
    owner_id: uuid.UUID,
    workflow_id: uuid.UUID,
    step_seq: int,
    tool_name: str,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    """The exact thing the owner is asked to approve. Ids are strings so the stored JSON and
    the hashed JSON are identical."""
    return {
        "v": 1,
        "owner": str(owner_id),
        "workflow": str(workflow_id),
        "step": step_seq,
        "tool": tool_name,
        "args": dict(args),
    }
