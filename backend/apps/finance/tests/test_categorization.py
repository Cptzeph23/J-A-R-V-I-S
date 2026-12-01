import uuid

from hypothesis import given
from hypothesis import strategies as st

from apps.finance.categorization import Rule, match_rule

GROCERIES = uuid.UUID(int=10)
FUEL = uuid.UUID(int=11)
GENERIC = uuid.UUID(int=12)


def rule(match_type, pattern, category, priority=100):
    return Rule(match_type, pattern, category, priority)


def category_of(rules, *texts):
    found = match_rule(rules, *texts)
    assert found is not None, "expected a matching rule"
    return found.category_id


def test_contains_matches_case_insensitively():
    assert category_of([rule("contains", "NAIVAS", GROCERIES)], "naivas westlands") == GROCERIES


def test_exact_and_starts_with():
    rules = [rule("exact", "shell", FUEL), rule("starts_with", "naivas", GROCERIES)]
    assert category_of(rules, "Shell") == FUEL
    assert match_rule(rules, "Shell Karen") is None
    assert category_of(rules, "Naivas Kilimani") == GROCERIES
    assert match_rule(rules, "The Naivas") is None


def test_lower_priority_number_wins():
    rules = [rule("contains", "shell", GENERIC, 200), rule("contains", "shell", FUEL, 10)]
    assert category_of(rules, "shell karen") == FUEL


def test_longer_pattern_wins_at_equal_priority():
    rules = [rule("contains", "shell", GENERIC), rule("contains", "shell select", GROCERIES)]
    assert category_of(rules, "shell select karen") == GROCERIES


def test_any_supplied_text_can_match():
    assert category_of([rule("contains", "uber", FUEL)], "ride", "UBER TRIP") == FUEL


def test_empty_pattern_never_matches_everything():
    assert (
        match_rule([rule("contains", "", GENERIC), rule("contains", "   ", GENERIC)], "x") is None
    )


def test_no_text_or_no_rules_gives_none():
    assert match_rule([rule("contains", "a", GROCERIES)]) is None
    assert match_rule([rule("contains", "a", GROCERIES)], "") is None
    assert match_rule([], "anything") is None


def test_unknown_match_type_never_matches():
    assert match_rule([rule("regex", ".*", GROCERIES)], "anything") is None


rules_strategy = st.lists(
    st.builds(
        Rule,
        match_type=st.sampled_from(["contains", "exact", "starts_with"]),
        pattern=st.text(alphabet="abc ", min_size=0, max_size=4),
        category_id=st.sampled_from([GROCERIES, FUEL, GENERIC]),
        priority=st.integers(min_value=1, max_value=3),
    ),
    max_size=8,
)


@given(rules_strategy, st.text(alphabet="abc ", max_size=8), st.randoms())
def test_result_does_not_depend_on_rule_order(rules, text, rng):
    shuffled = list(rules)
    rng.shuffle(shuffled)
    assert match_rule(rules, text) == match_rule(shuffled, text)


def test_identical_rules_with_different_categories_resolve_deterministically():
    # Regression: found by the property test. The tie used to depend on input order.
    first = rule("contains", "a", GROCERIES)
    second = rule("contains", "a", FUEL)
    assert match_rule([first, second], "a") == match_rule([second, first], "a")
