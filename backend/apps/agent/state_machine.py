"""Workflow states and the only legal transitions between them (SRS-AGT-06).

The table is data, unit-tested exhaustively, and enforced by `workflows.services.transition`.
Terminal states have no outgoing transitions. `needs_review` means the system cannot tell
whether a side effect happened (for example after a crash during a mutating step) and a human
must look; it can only be closed as failed or cancelled.
"""

from __future__ import annotations

from enum import StrEnum


class WorkflowState(StrEnum):
    CREATED = "created"
    PLANNING = "planning"
    AWAITING_CLARIFICATION = "awaiting_clarification"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NEEDS_REVIEW = "needs_review"


S = WorkflowState

TRANSITIONS: dict[WorkflowState, frozenset[WorkflowState]] = {
    S.CREATED: frozenset({S.PLANNING, S.CANCELLED, S.FAILED}),
    S.PLANNING: frozenset(
        {
            S.RUNNING,
            S.AWAITING_CLARIFICATION,
            S.AWAITING_APPROVAL,
            S.SUCCEEDED,
            S.FAILED,
            S.CANCELLED,
            S.NEEDS_REVIEW,
        }
    ),
    S.AWAITING_CLARIFICATION: frozenset({S.PLANNING, S.CANCELLED, S.FAILED}),
    S.AWAITING_APPROVAL: frozenset({S.RUNNING, S.PLANNING, S.CANCELLED, S.FAILED, S.NEEDS_REVIEW}),
    S.RUNNING: frozenset(
        {S.PLANNING, S.AWAITING_APPROVAL, S.SUCCEEDED, S.FAILED, S.CANCELLED, S.NEEDS_REVIEW}
    ),
    S.NEEDS_REVIEW: frozenset({S.FAILED, S.CANCELLED}),
    S.SUCCEEDED: frozenset(),
    S.FAILED: frozenset(),
    S.CANCELLED: frozenset(),
}

TERMINAL: frozenset[WorkflowState] = frozenset(
    state for state, targets in TRANSITIONS.items() if not targets
)
# States in which a worker may be doing work (a lease is meaningful).
WORKING: frozenset[WorkflowState] = frozenset({S.PLANNING, S.RUNNING})
# States waiting for a person; no worker holds the workflow.
WAITING: frozenset[WorkflowState] = frozenset({S.AWAITING_APPROVAL, S.AWAITING_CLARIFICATION})
ACTIVE: frozenset[WorkflowState] = frozenset(WorkflowState) - TERMINAL


class InvalidTransition(Exception):
    def __init__(self, source: str, target: str) -> None:
        super().__init__(f"Illegal workflow transition {source} -> {target}")
        self.source = source
        self.target = target


def can_transition(source: WorkflowState, target: WorkflowState) -> bool:
    return target in TRANSITIONS[source]


def check_transition(source: str, target: str) -> None:
    try:
        src, dst = WorkflowState(source), WorkflowState(target)
    except ValueError as exc:
        raise InvalidTransition(source, target) from exc
    if not can_transition(src, dst):
        raise InvalidTransition(source, target)
