from datetime import UTC, datetime, timedelta

from apps.agent.budgets import Budget, Usage, exceeded

T0 = datetime(2026, 10, 30, 9, 0, tzinfo=UTC)
BUDGET = Budget(max_llm_turns=3, max_tokens=1000, deadline_seconds=60, max_repairs=1)


def usage(turns=0, tin=0, tout=0):
    return Usage(llm_turns=turns, tokens_in=tin, tokens_out=tout, started_at=T0)


def test_within_budget():
    assert exceeded(BUDGET, usage(2, 400, 100), T0 + timedelta(seconds=30)) is None


def test_turn_limit():
    assert exceeded(BUDGET, usage(3), T0) == "max_llm_turns"


def test_token_limit_counts_input_and_output():
    assert exceeded(BUDGET, usage(1, 600, 400), T0) == "max_tokens"
    assert exceeded(BUDGET, usage(1, 600, 399), T0) is None


def test_deadline_is_inclusive_of_the_boundary():
    assert exceeded(BUDGET, usage(), T0 + timedelta(seconds=59)) is None
    assert exceeded(BUDGET, usage(), T0 + timedelta(seconds=60)) == "deadline"


def test_from_settings_reads_configuration(settings):
    settings.AGENT_MAX_LLM_TURNS = 2
    assert Budget.from_settings().max_llm_turns == 2
