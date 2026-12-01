import itertools

import pytest

from apps.agent.state_machine import (
    ACTIVE,
    TERMINAL,
    TRANSITIONS,
    InvalidTransition,
    WorkflowState,
    can_transition,
    check_transition,
)

S = WorkflowState


def test_every_state_has_a_row():
    assert set(TRANSITIONS) == set(WorkflowState)


def test_terminal_states_have_no_exits():
    assert {S.SUCCEEDED, S.FAILED, S.CANCELLED} == TERMINAL
    for state in TERMINAL:
        assert TRANSITIONS[state] == frozenset()


def test_needs_review_can_only_be_closed():
    assert {S.FAILED, S.CANCELLED} == TRANSITIONS[S.NEEDS_REVIEW]


def test_every_non_terminal_state_can_be_cancelled_or_failed():
    for state in ACTIVE - {S.NEEDS_REVIEW}:
        assert S.CANCELLED in TRANSITIONS[state]
        assert S.FAILED in TRANSITIONS[state]


def test_a_workflow_cannot_skip_planning_on_the_way_in():
    assert not can_transition(S.CREATED, S.RUNNING)
    assert not can_transition(S.CREATED, S.SUCCEEDED)


def test_approval_cannot_be_bypassed_into_running_from_planning_without_a_step():
    # planning -> running exists for read-only steps; awaiting_approval is only left by a
    # decision, never straight to success.
    assert not can_transition(S.AWAITING_APPROVAL, S.SUCCEEDED)


def test_nothing_returns_to_created():
    for state in WorkflowState:
        assert not can_transition(state, S.CREATED)


@pytest.mark.parametrize(("source", "target"), list(itertools.product(WorkflowState, repeat=2)))
def test_check_transition_matches_the_table_for_every_pair(source, target):
    if can_transition(source, target):
        check_transition(source, target)
    else:
        with pytest.raises(InvalidTransition):
            check_transition(source, target)


def test_unknown_state_names_are_illegal():
    with pytest.raises(InvalidTransition):
        check_transition("planning", "paused")
    with pytest.raises(InvalidTransition):
        check_transition("bogus", "planning")
