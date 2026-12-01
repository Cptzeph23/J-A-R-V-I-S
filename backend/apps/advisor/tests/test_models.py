from __future__ import annotations

import pytest
from django.db import IntegrityError, transaction

from apps.advisor.models import Recommendation

pytestmark = pytest.mark.django_db

GOOD = {k: [1] for k in ("data", "assumptions", "impact", "tradeoffs", "uncertainty", "tracking")}


def make(owner, key="k", state="new", payload=None):
    return Recommendation.objects.create(
        owner=owner,
        kind="review_recurring",
        dedupe_key=key,
        title="t",
        summary="s",
        currency="KES",
        estimated_monthly_minor=1,
        payload=GOOD if payload is None else payload,
        state=state,
    )


def test_database_refuses_a_payload_missing_a_required_part(owner_a):
    for missing in GOOD:
        bad = {k: v for k, v in GOOD.items() if k != missing}
        with pytest.raises(IntegrityError), transaction.atomic():
            make(owner_a, key=f"x-{missing}", payload=bad)


def test_only_one_open_recommendation_per_subject(owner_a):
    make(owner_a)
    with pytest.raises(IntegrityError), transaction.atomic():
        make(owner_a)
    # A closed one does not block a new open one, and other owners are independent.
    make(owner_a, key="other", state="rejected")
    make(owner_a, key="other")


def test_same_subject_for_two_owners_is_allowed(owner_a, owner_b):
    make(owner_a)
    make(owner_b)
    assert Recommendation.objects.count() == 2
