from __future__ import annotations

from datetime import date, timedelta

import pytest
from rest_framework.exceptions import ValidationError

from apps.advisor.models import Recommendation, RecommendationState
from apps.advisor.services import recommendations
from apps.audit.models import AuditEntry
from apps.common.errors import ConflictError
from tests.advisor_db import NOW, TODAY, category, spend, subscription

pytestmark = pytest.mark.django_db


def open_keys(owner):
    return sorted(
        Recommendation.objects.for_owner(owner)
        .filter(state__in=["new", "accepted"])
        .values_list("dedupe_key", flat=True)
    )


@pytest.fixture
def seeded(owner_a):
    subscription(owner_a, "Netflix", 120_000)
    return owner_a


def test_refresh_creates_complete_recommendations(seeded):
    counts = recommendations.refresh(seeded, now=NOW)
    assert counts["created"] == 1
    rec = Recommendation.objects.get(owner=seeded)
    assert rec.kind == "review_recurring"
    assert rec.state == "new"
    assert rec.currency == "KES"
    assert rec.estimated_monthly_minor == 120_000
    for key in ("data", "assumptions", "impact", "tradeoffs", "uncertainty", "tracking"):
        assert rec.payload[key]


def test_refresh_is_idempotent_and_never_duplicates(seeded):
    recommendations.refresh(seeded, now=NOW)
    again = recommendations.refresh(seeded, now=NOW)
    assert again["created"] == 0
    assert Recommendation.objects.for_owner(seeded).count() == 1


def test_refresh_expires_a_new_recommendation_whose_cause_has_gone(seeded):
    recommendations.refresh(seeded, now=NOW)
    from apps.finance.models import Transaction as seeded_tx

    seeded_tx.objects.filter(owner=seeded).delete()
    counts = recommendations.refresh(seeded, now=NOW)
    assert counts["expired"] == 1
    assert Recommendation.objects.get(owner=seeded).state == "expired"


def test_accepted_recommendations_are_not_expired_or_rewritten(seeded):
    recommendations.refresh(seeded, now=NOW)
    rec = Recommendation.objects.get(owner=seeded)
    recommendations.accept(seeded, rec, now=NOW)
    from apps.finance.models import Transaction

    Transaction.objects.filter(owner=seeded).delete()
    recommendations.refresh(seeded, now=NOW)
    rec.refresh_from_db()
    assert rec.state == "accepted"


def test_accept_starts_a_thirty_day_window_and_is_idempotent(seeded):
    recommendations.refresh(seeded, now=NOW)
    rec = Recommendation.objects.get(owner=seeded)
    recommendations.accept(seeded, rec, now=NOW)
    assert rec.state == "accepted"
    assert rec.review_on == TODAY + timedelta(days=30)
    first_decided = rec.decided_at
    recommendations.accept(seeded, rec, now=NOW + timedelta(days=2))
    assert rec.decided_at == first_decided
    assert AuditEntry.objects.filter(action="advisor.recommendation_accepted").count() == 1


def test_reject_hides_the_subject_for_ninety_days_then_it_may_return(seeded):
    recommendations.refresh(seeded, now=NOW)
    rec = Recommendation.objects.get(owner=seeded)
    recommendations.reject(seeded, rec, reason="already_handled", now=NOW)
    assert rec.state == "rejected"
    assert rec.reject_reason == "already_handled"

    counts = recommendations.refresh(seeded, now=NOW)
    assert (counts["created"], counts["suppressed"]) == (0, 1)

    Recommendation.objects.filter(pk=rec.pk).update(decided_at=NOW - timedelta(days=89))
    assert recommendations.refresh(seeded, now=NOW)["suppressed"] == 1
    Recommendation.objects.filter(pk=rec.pk).update(decided_at=NOW - timedelta(days=91))
    counts = recommendations.refresh(seeded, now=NOW)
    assert counts["created"] == 1
    assert open_keys(seeded) == ["recurring:netflix"]


def test_state_machine_conflicts(seeded):
    recommendations.refresh(seeded, now=NOW)
    rec = Recommendation.objects.get(owner=seeded)
    recommendations.reject(seeded, rec, reason="other", now=NOW)
    with pytest.raises(ConflictError):
        recommendations.accept(seeded, rec, now=NOW)
    assert recommendations.reject(seeded, rec, reason="other", now=NOW) is rec  # idempotent
    rec.state = RecommendationState.EXPIRED
    with pytest.raises(ConflictError):
        recommendations.reject(seeded, rec, reason="other", now=NOW)


def test_unknown_reject_reason_is_refused(seeded):
    recommendations.refresh(seeded, now=NOW)
    rec = Recommendation.objects.get(owner=seeded)
    with pytest.raises(ValidationError):
        recommendations.reject(seeded, rec, reason="because", now=NOW)


def test_a_rejected_recommendation_can_follow_an_accepted_one(seeded):
    recommendations.refresh(seeded, now=NOW)
    rec = Recommendation.objects.get(owner=seeded)
    recommendations.accept(seeded, rec, now=NOW)
    recommendations.reject(seeded, rec, reason="disagree", now=NOW)
    assert rec.state == "rejected"


def test_owners_never_see_each_others_recommendations(seeded, owner_b):
    recommendations.refresh(seeded, now=NOW)
    recommendations.refresh(owner_b, now=NOW)
    assert Recommendation.objects.for_owner(owner_b).count() == 0
    assert open_keys(seeded) == ["recurring:netflix"]


# --- measuring outcomes -------------------------------------------------------------------


def accepted(owner):
    recommendations.refresh(owner, now=NOW)
    rec = Recommendation.objects.get(owner=owner)
    return recommendations.accept(owner, rec, now=NOW)


def test_cancelled_subscription_is_measured_as_met(seeded):
    rec = accepted(seeded)
    spend(seeded, TODAY + timedelta(days=3), 5_000, merchant_name="Corner shop")  # other activity
    outcome = recommendations.measure(seeded, rec, now=NOW + timedelta(days=31))
    assert outcome["result"] == "met"
    assert outcome["actual_minor"] == 0
    assert outcome["baseline_minor"] == 120_000
    assert outcome["window_start"] == TODAY.isoformat()
    assert outcome["window_end"] == (TODAY + timedelta(days=29)).isoformat()


def test_still_paying_is_measured_as_not_met(seeded):
    rec = accepted(seeded)
    spend(seeded, TODAY + timedelta(days=10), 120_000, merchant_name="Netflix")
    outcome = recommendations.measure(seeded, rec, now=NOW + timedelta(days=31))
    assert outcome["result"] == "not_met"
    assert outcome["progress"] == "0.00"


def test_partial_progress_is_reported_as_partial(seeded):
    rec = accepted(seeded)
    spend(seeded, TODAY + timedelta(days=10), 50_000, merchant_name="Netflix")
    outcome = recommendations.measure(seeded, rec, now=NOW + timedelta(days=31))
    assert outcome["result"] == "partial"  # saved 70,000 of 120,000


def test_category_recommendation_with_no_data_is_inconclusive(owner_a):
    food = category(owner_a, "Food")
    for m in (10, 9, 8, 7, 6, 5):
        spend(owner_a, date(2026, m, 10), 300_000, category=food)
    spend(owner_a, date(2026, 11, 8), 900_000, category=food)
    recommendations.refresh(owner_a, now=NOW)
    rec = Recommendation.objects.get(owner=owner_a, kind="unusual_spend")
    recommendations.accept(owner_a, rec, now=NOW)
    outcome = recommendations.measure(owner_a, rec, now=NOW + timedelta(days=31))
    assert outcome["result"] == "inconclusive"
    assert "No transactions" in outcome["note"]


def test_category_measurement_counts_only_that_category(owner_a):
    food, fun = category(owner_a, "Food"), category(owner_a, "Fun")
    for m in (10, 9, 8, 7, 6, 5):
        spend(owner_a, date(2026, m, 10), 300_000, category=food)
    spend(owner_a, date(2026, 11, 8), 900_000, category=food)
    recommendations.refresh(owner_a, now=NOW)
    rec = Recommendation.objects.get(owner=owner_a, kind="unusual_spend")
    recommendations.accept(owner_a, rec, now=NOW)
    spend(owner_a, TODAY + timedelta(days=2), 250_000, category=food)
    spend(owner_a, TODAY + timedelta(days=2), 999_000, category=fun)
    outcome = recommendations.measure(owner_a, rec, now=NOW + timedelta(days=31))
    assert outcome["actual_minor"] == 250_000
    assert outcome["result"] == "met"  # target was the usual month, 300,000


def test_evaluate_due_waits_for_the_window_and_is_idempotent(seeded):
    rec = accepted(seeded)
    assert recommendations.evaluate_due(now=NOW + timedelta(days=10)) == 0
    assert recommendations.evaluate_due(now=NOW + timedelta(days=31)) == 1
    rec.refresh_from_db()
    assert rec.outcome["result"] == "met"
    assert recommendations.evaluate_due(now=NOW + timedelta(days=40)) == 0
    entry = AuditEntry.objects.get(action="advisor.outcome_measured")
    assert entry.actor == "system"


def test_background_tasks_run_for_every_owner_with_data(seeded, owner_b):
    from apps.advisor import tasks

    assert tasks.refresh_all() == 1  # owner_b has no transactions
    assert Recommendation.objects.for_owner(seeded).count() == 1
    assert tasks.evaluate_due() == 0
