from __future__ import annotations

import pytest

from apps.mailbox.classify import classify

H: frozenset[str] = frozenset()


def test_personal_inbox_message_needs_a_reply():
    result = classify(
        labels=("INBOX", "UNREAD", "CATEGORY_PERSONAL"), bulk_headers=H, from_self=False
    )
    assert (result.category, result.needs_reply, result.is_unread) == ("primary", True, True)
    assert "needs_reply:personal_inbox_message" in result.rules


@pytest.mark.parametrize(
    ("labels", "bulk", "from_self", "reason"),
    [
        (("INBOX", "CATEGORY_PROMOTIONS"), H, False, "category:promotions"),
        (("INBOX", "CATEGORY_UPDATES"), H, False, "category:updates"),
        (("INBOX",), frozenset({"list-unsubscribe"}), False, "bulk_headers"),
        (("INBOX",), H, True, "from_self"),
        (("SENT",), H, False, "not_in_inbox"),
        (("INBOX", "SPAM"), H, False, "spam_or_trash"),
    ],
)
def test_conservative_cases_do_not_need_a_reply(labels, bulk, from_self, reason):
    result = classify(labels=labels, bulk_headers=bulk, from_self=from_self)
    assert result.needs_reply is False
    assert any(reason in rule for rule in result.rules)


def test_important_and_starred_flag_importance():
    assert classify(labels=("IMPORTANT",), bulk_headers=H, from_self=False).is_important
    assert classify(labels=("STARRED",), bulk_headers=H, from_self=False).is_important
    assert not classify(labels=("INBOX",), bulk_headers=H, from_self=False).is_important


def test_result_is_explainable_and_versioned():
    assert classify(labels=("INBOX",), bulk_headers=H, from_self=False).as_dict()["version"] == "v1"
