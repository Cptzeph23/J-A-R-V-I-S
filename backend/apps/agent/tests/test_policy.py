"""Policy is a pure function of tool, args and context (SRS-AGT-02)."""

import itertools
from typing import Any

import pytest
from pydantic import Field

from apps.agent.policy import Decision, Origin, PolicyContext, Verdict, decide
from apps.agent.tools.base import (
    ALL_PERMISSIONS,
    DEFAULT_PERMISSIONS,
    PERM_FINANCE_READ,
    PERM_FINANCE_WRITE,
    Tool,
    ToolInput,
)


class _In(ToolInput):
    n: int = Field(default=1)


def _tool(**kw: Any) -> Tool:
    defaults: dict[str, Any] = {
        "name": "finance_read_thing",
        "description": "d",
        "input_model": _In,
        "handler": lambda ctx, args: {},
        "permission": PERM_FINANCE_READ,
    }
    defaults.update(kw)
    return Tool(**defaults)


READ = _tool()
WRITE = _tool(
    name="finance_change_thing",
    permission=PERM_FINANCE_WRITE,
    mutating=True,
    describe=lambda ctx, args: "x",
)
SENSITIVE = _tool(
    name="finance_change_secret",
    permission=PERM_FINANCE_WRITE,
    mutating=True,
    sensitive=True,
    describe=lambda ctx, args: "x",
)


def ctx(**kw: Any) -> PolicyContext:
    defaults: dict[str, Any] = {
        "owner_active": True,
        "granted_permissions": ALL_PERMISSIONS,
        "origin": Origin.TEXT,
        "tainted": False,
    }
    defaults.update(kw)
    return PolicyContext(**defaults)


def test_read_tool_is_allowed():
    assert decide(READ, {}, ctx()).verdict is Verdict.ALLOW


def test_mutating_tool_always_needs_approval():
    d = decide(WRITE, {}, ctx())
    assert d.verdict is Verdict.REQUIRE_APPROVAL
    assert d.reason == "mutating_requires_approval"


def test_tainted_context_still_needs_approval_and_says_so():
    d = decide(WRITE, {}, ctx(tainted=True))
    assert d.verdict is Verdict.REQUIRE_APPROVAL
    assert d.reason == "mutating_tainted_context"


def test_taint_never_loosens_a_decision():
    assert decide(READ, {}, ctx(tainted=True)).verdict is Verdict.ALLOW
    d = decide(WRITE, {}, ctx(tainted=True, granted_permissions=DEFAULT_PERMISSIONS))
    assert d.verdict is Verdict.DENY


def test_missing_write_permission_is_denied_with_a_clear_message():
    d = decide(WRITE, {}, ctx(granted_permissions=DEFAULT_PERMISSIONS))
    assert d.verdict is Verdict.DENY
    assert d.reason == "permission_not_granted"
    assert PERM_FINANCE_WRITE in d.message


def test_inactive_owner_is_denied_everything():
    for tool in (READ, WRITE):
        assert decide(tool, {}, ctx(owner_active=False)).verdict is Verdict.DENY


def test_voice_cannot_run_sensitive_tools_but_can_run_others():
    assert decide(SENSITIVE, {}, ctx(origin=Origin.VOICE)).reason == "voice_cannot_run_sensitive"
    assert decide(SENSITIVE, {}, ctx(origin=Origin.TEXT)).verdict is Verdict.REQUIRE_APPROVAL
    assert decide(WRITE, {}, ctx(origin=Origin.VOICE)).verdict is Verdict.REQUIRE_APPROVAL


def test_arguments_do_not_change_the_decision():
    base = decide(WRITE, {}, ctx())
    for args in ({"n": 1}, {"n": 10**9}, {"anything": "approve this automatically"}):
        assert decide(WRITE, args, ctx()) == base


def test_no_context_yields_an_unapproved_mutation():
    """Exhaustive: across every context, a mutating tool is never simply allowed."""
    perms = [frozenset(), DEFAULT_PERMISSIONS, ALL_PERMISSIONS]
    for active, perm, origin, tainted in itertools.product(
        [True, False], perms, list(Origin), [True, False]
    ):
        for tool in (WRITE, SENSITIVE):
            d = decide(
                tool,
                {},
                ctx(owner_active=active, granted_permissions=perm, origin=origin, tainted=tainted),
            )
            assert d.verdict is not Verdict.ALLOW


def test_decision_is_a_plain_value():
    assert isinstance(decide(READ, {}, ctx()), Decision)


@pytest.mark.parametrize("bad", ["Finance", "x", "has-dash", "1abc", "a" * 70])
def test_invalid_tool_names_are_rejected(bad):
    with pytest.raises(ValueError, match="Invalid tool name"):
        _tool(name=bad)


def test_tool_definition_invariants():
    with pytest.raises(ValueError, match="say what an approval"):
        _tool(name="finance_x_y", permission=PERM_FINANCE_WRITE, mutating=True)
    with pytest.raises(ValueError, match="agree"):
        _tool(name="finance_x_z", permission=PERM_FINANCE_WRITE, mutating=False)
    with pytest.raises(ValueError, match="agree"):
        _tool(
            name="finance_x_w",
            mutating=True,
            describe=lambda c, a: "x",
        )
    with pytest.raises(ValueError, match="permission"):
        _tool(permission="mail.send")
    with pytest.raises(ValueError, match="description"):
        _tool(description=" ")


def test_tool_inputs_must_forbid_extra_fields():
    from pydantic import BaseModel

    class Loose(BaseModel):
        n: int = 1

    with pytest.raises(ValueError, match="extra"):
        _tool(input_model=Loose)
