import pytest

from apps.agent.tests.test_policy import READ, WRITE, _tool
from apps.agent.tools.registry import ToolRegistry, invariant_violations


def test_register_and_lookup():
    registry = ToolRegistry()
    registry.register(READ)
    assert registry.get(READ.name) is READ
    assert registry.get("missing") is None
    assert len(registry) == 1


def test_duplicate_names_are_refused():
    registry = ToolRegistry()
    registry.register(READ)
    with pytest.raises(ValueError, match="Duplicate"):
        registry.register(READ)


def test_iteration_is_sorted_by_name_for_stable_prompts():
    registry = ToolRegistry()
    registry.register(WRITE)
    registry.register(READ)
    assert [t.name for t in registry] == sorted([READ.name, WRITE.name])


@pytest.mark.parametrize(
    "name",
    [
        "finance_send_money",
        "bank_transfer_funds",
        "mpesa_pay_bill",
        "finance_withdraw_cash",
        "social_post_update",
        "mail_send_message",
    ],
)
def test_money_moving_or_outbound_names_fail_the_invariants(name):
    registry = ToolRegistry()
    registry.register(_tool(name=name))
    assert invariant_violations(registry)


def test_clean_registry_has_no_violations():
    registry = ToolRegistry()
    registry.register(READ)
    registry.register(WRITE)
    assert invariant_violations(registry) == []


def test_only_the_social_publish_tool_is_allowed_to_be_outbound():
    from apps.agent.tools.registry import ALLOWED_OUTBOUND, default_registry

    assert {"social_publish_post"} == ALLOWED_OUTBOUND
    registry = default_registry()
    tool = registry.get("social_publish_post")
    assert tool is not None
    assert tool.mutating
    assert tool.sensitive
    assert tool.permission == "social.write"


def test_an_allowed_outbound_name_still_has_to_meet_its_invariants():
    from apps.agent.tools.registry import ToolRegistry, invariant_violations

    registry = ToolRegistry()
    registry.register(_tool(name="social_publish_post"))  # read-only, not sensitive
    assert invariant_violations(registry)
