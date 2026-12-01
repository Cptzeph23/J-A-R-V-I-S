import uuid
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from apps.approvals.hashing import build_action_payload, canonical_json, payload_sha256

OWNER = uuid.UUID(int=1)
WORKFLOW = uuid.UUID(int=2)


def _payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "owner_id": OWNER,
        "workflow_id": WORKFLOW,
        "step_seq": 3,
        "tool_name": "finance_set_transaction_category",
        "args": {"transaction_id": str(uuid.UUID(int=9)), "category_id": None},
    }
    base.update(overrides)
    return build_action_payload(**base)


def test_key_order_does_not_change_the_hash():
    a = payload_sha256({"x": 1, "y": {"b": 2, "a": 1}})
    b = payload_sha256({"y": {"a": 1, "b": 2}, "x": 1})
    assert a == b


def test_hash_is_hex_sha256():
    digest = payload_sha256(_payload())
    assert len(digest) == 64
    int(digest, 16)


@pytest.mark.parametrize(
    "overrides",
    [
        {"owner_id": uuid.UUID(int=99)},
        {"workflow_id": uuid.UUID(int=99)},
        {"step_seq": 4},
        {"tool_name": "other_tool"},
        {"args": {"transaction_id": str(uuid.UUID(int=10)), "category_id": None}},
        {"args": {"transaction_id": str(uuid.UUID(int=9)), "category_id": str(uuid.UUID(int=5))}},
    ],
)
def test_any_change_to_the_action_changes_the_hash(overrides):
    assert payload_sha256(_payload()) != payload_sha256(_payload(**overrides))


def test_approval_cannot_be_replayed_for_another_step_or_workflow():
    assert payload_sha256(_payload(step_seq=1)) != payload_sha256(_payload(step_seq=2))
    assert payload_sha256(_payload()) != payload_sha256(_payload(workflow_id=uuid.UUID(int=7)))


def test_nan_and_non_json_values_are_refused():
    with pytest.raises(ValueError, match="Out of range"):
        canonical_json({"x": float("nan")})
    with pytest.raises(TypeError):
        canonical_json({"x": object()})


def test_unicode_is_escaped_so_the_form_is_ascii():
    assert canonical_json({"name": "café"}) == b'{"name":"caf\\u00e9"}'


json_values = st.recursive(
    st.none() | st.booleans() | st.integers(-(2**53), 2**53) | st.text(max_size=20),
    lambda children: (
        st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=8), children, max_size=4)
    ),
    max_leaves=12,
)


@given(st.dictionaries(st.text(max_size=8), json_values, max_size=5))
def test_hash_is_stable_across_a_serialization_round_trip(value):
    import json

    assert payload_sha256(value) == payload_sha256(json.loads(canonical_json(value)))
