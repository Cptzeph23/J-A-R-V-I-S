"""Scenario 16 and the duplicate-protection rules: a post is sent at most once per approval,
an unknown outcome is never retried blindly, and a failure is reported as failed."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.events.models import Event
from apps.social import errors
from apps.social.models import AccountStatus, PostState, SocialAccount, SocialPost
from apps.social.services import accounts, posts
from tests.factories import UserFactory
from tests.social_fixtures import approved_post, connect_page, queued_post

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(fake_fb):
    user = UserFactory()
    connect_page(user)
    return user


def refreshed(post: SocialPost) -> SocialPost:
    post.refresh_from_db()
    return post


# --- only after approval ---------------------------------------------------------------------


def test_nothing_is_sent_without_approval(owner, fake_fb):
    draft = posts.create_draft(owner, text="draft")
    with pytest.raises(errors.NotApprovedError):
        posts.request_publish(owner, draft.pk)
    assert posts.execute_publish(draft.pk) == "draft"
    assert fake_fb.publish_calls == []


def test_execute_only_ever_sends_queued_posts(owner, fake_fb):
    approved = approved_post(owner)
    assert posts.execute_publish(approved.pk) == "approved"
    assert fake_fb.publish_calls == []


def test_approval_expired_before_the_send_fails_without_calling_the_platform(owner, fake_fb):
    post = queued_post(owner)
    SocialPost.objects.filter(pk=post.pk).update(approval_expires_at=timezone.now())
    assert posts.execute_publish(post.pk) == "failed"
    assert refreshed(post).error_code == "approval_expired"
    assert fake_fb.publish_calls == []


def test_text_changed_in_the_database_after_approval_is_never_sent(owner, fake_fb):
    post = queued_post(owner, "approved words")
    SocialPost.objects.filter(pk=post.pk).update(text="different words")
    assert posts.execute_publish(post.pk) == "failed"
    assert refreshed(post).error_code == "approval_mismatch"
    assert fake_fb.publish_calls == []


def test_page_changed_after_approval_is_never_sent(owner, fake_fb):
    post = queued_post(owner)
    SocialAccount.objects.update(page_id="another-page")
    assert posts.execute_publish(post.pk) == "failed"
    assert refreshed(post).error_code == "account_unavailable"
    assert fake_fb.publish_calls == []


# --- success and idempotency -----------------------------------------------------------------


def test_publish_sends_exactly_the_approved_text_once(owner, fake_fb):
    post = approved_post(owner, "Launch day!", link="https://example.com/launch")
    posts.request_publish(owner, post.pk)
    assert posts.execute_publish(post.pk) == "published"
    assert fake_fb.publish_calls == [
        ("page-1", "page-token-1", "Launch day!", "https://example.com/launch")
    ]
    done = refreshed(post)
    assert done.external_post_id == "page-1_1"
    assert done.published_at is not None
    assert done.publish_attempts == 1


def test_repeating_everything_never_sends_twice(owner, fake_fb):
    post = approved_post(owner)
    for _ in range(3):
        posts.request_publish(owner, post.pk)
        posts.execute_publish(post.pk)
    assert len(fake_fb.publish_calls) == 1
    assert len(fake_fb.live) == 1
    assert refreshed(post).state == PostState.PUBLISHED


def test_a_second_queue_request_while_in_flight_is_harmless(owner, fake_fb):
    post = approved_post(owner)
    posts.request_publish(owner, post.pk)
    again = posts.request_publish(owner, post.pk)
    assert again.state == PostState.QUEUED
    posts.execute_publish(post.pk)
    assert len(fake_fb.publish_calls) == 1


def test_queue_request_enqueues_one_job_on_commit(
    owner, fake_fb, django_capture_on_commit_callbacks
):
    post = approved_post(owner)
    with django_capture_on_commit_callbacks(execute=True):
        posts.request_publish(owner, post.pk)
    assert refreshed(post).state == PostState.PUBLISHED  # eager celery ran the job
    assert len(fake_fb.publish_calls) == 1


# --- definite failures (scenario 16) -----------------------------------------------------------


def test_a_refusal_is_reported_as_failed_not_published(owner, fake_fb):
    fake_fb.script = ["reject"]
    post = queued_post(owner)
    assert posts.execute_publish(post.pk) == "failed"
    failed = refreshed(post)
    assert failed.error_code == "publish_rejected"
    assert failed.external_post_id == ""
    assert fake_fb.live == []
    assert Event.objects.filter(owner=owner, type="social.publish_failed").count() == 1


def test_failed_post_can_be_approved_again_and_then_publishes_once(owner, fake_fb):
    fake_fb.script = ["reject", "ok"]
    post = queued_post(owner)
    posts.execute_publish(post.pk)
    with pytest.raises(errors.NotApprovedError):
        posts.request_publish(owner, post.pk)  # a retry needs a new, explicit approval
    posts.approve(owner, post.pk, echoed_sha256=refreshed(post).content_sha256)
    posts.request_publish(owner, post.pk)
    assert posts.execute_publish(post.pk) == "published"
    assert len(fake_fb.live) == 1
    assert refreshed(post).publish_attempts == 2


def test_rate_limit_is_failed_with_its_own_code(owner, fake_fb):
    fake_fb.script = ["rate"]
    post = queued_post(owner)
    assert posts.execute_publish(post.pk) == "failed"
    assert refreshed(post).error_code == "provider_rate_limited"


def test_a_rejected_token_fails_the_post_and_asks_for_reconnection(owner, fake_fb):
    fake_fb.script = ["token"]
    post = queued_post(owner)
    assert posts.execute_publish(post.pk) == "failed"
    account = SocialAccount.objects.get()
    assert account.status == AccountStatus.REAUTH_REQUIRED
    assert account.token_sealed == ""
    assert Event.objects.filter(owner=owner, type="social.reauth_required").exists()
    with pytest.raises(errors.SocialNotConnectedError):
        posts.create_draft(owner, text="x")


# --- unknown outcomes ----------------------------------------------------------------------


def test_a_lost_reply_is_uncertain_and_is_never_retried(owner, fake_fb):
    fake_fb.script = ["unknown"]
    post = queued_post(owner)
    assert posts.execute_publish(post.pk) == "uncertain"
    assert Event.objects.filter(owner=owner, type="social.publish_uncertain").count() == 1
    with pytest.raises(errors.UncertainOutcomeError):
        posts.request_publish(owner, post.pk)
    assert posts.execute_publish(post.pk) == "uncertain"
    with pytest.raises(errors.WrongStateError):
        posts.approve(owner, post.pk, echoed_sha256=refreshed(post).content_sha256)
    assert len(fake_fb.publish_calls) == 1


def test_an_unexpected_error_after_sending_is_uncertain_too(owner, fake_fb, monkeypatch):
    post = queued_post(owner)

    def boom(**_: object) -> str:
        raise RuntimeError("socket exploded")

    monkeypatch.setattr(fake_fb, "publish", boom)
    assert posts.execute_publish(post.pk) == "uncertain"
    assert refreshed(post).error_code == "unexpected_error"


def test_reconcile_finds_the_post_that_was_created_but_whose_reply_was_lost(owner, fake_fb):
    fake_fb.script = ["unknown_but_created"]
    post = queued_post(owner, "Found me")
    posts.execute_publish(post.pk)
    assert posts.reconcile(post.pk) == "published"
    done = refreshed(post)
    assert done.state == PostState.PUBLISHED
    assert done.external_post_id == "page-1_1"
    assert len(fake_fb.live) == 1  # reconciling never creates anything


def test_reconcile_waits_then_fails_when_the_post_is_not_on_the_page(owner, fake_fb):
    fake_fb.script = ["unknown"]
    post = queued_post(owner)
    posts.execute_publish(post.pk)
    assert posts.reconcile(post.pk) == "uncertain"  # too early to be sure
    later = timezone.now() + timedelta(minutes=11)
    assert posts.reconcile(post.pk, now=later) == "failed"
    assert refreshed(post).error_code == "not_found_on_page"
    assert len(fake_fb.live) == 0


def test_reconcile_stays_uncertain_when_the_page_cannot_be_read(owner, fake_fb):
    fake_fb.script = ["unknown"]
    post = queued_post(owner)
    posts.execute_publish(post.pk)
    fake_fb.read_error = True
    later = timezone.now() + timedelta(hours=2)
    assert posts.reconcile(post.pk, now=later) == "uncertain"


def test_reconcile_does_not_claim_a_post_already_matched_to_another(owner, fake_fb):
    first = queued_post(owner, "Same words")
    posts.execute_publish(first.pk)
    fake_fb.script = ["unknown"]
    second = queued_post(owner, "Same words")
    posts.execute_publish(second.pk)
    later = timezone.now() + timedelta(minutes=11)
    assert posts.reconcile(second.pk, now=later) == "failed"  # the only match belongs to `first`


def test_owner_can_resolve_an_unknown_outcome(owner, fake_fb):
    fake_fb.script = ["unknown", "unknown"]
    a, b = queued_post(owner, "a"), queued_post(owner, "b")
    posts.execute_publish(a.pk)
    posts.execute_publish(b.pk)
    assert posts.resolve(owner, a.pk, outcome="published").state == PostState.PUBLISHED
    resolved = posts.resolve(owner, b.pk, outcome="not_published")
    assert resolved.state == PostState.FAILED
    assert resolved.error_code == "owner_confirmed"
    with pytest.raises(errors.WrongStateError):
        posts.resolve(owner, a.pk, outcome="published")


# --- recovery ----------------------------------------------------------------------------


def test_a_worker_that_died_mid_send_leaves_an_uncertain_post_not_a_duplicate(owner, fake_fb):
    post = queued_post(owner)
    SocialPost.objects.filter(pk=post.pk).update(
        state=PostState.PUBLISHING, lease_until=timezone.now() - timedelta(seconds=1)
    )
    assert posts.recover()["marked_uncertain"] == 1
    assert refreshed(post).state == PostState.UNCERTAIN
    assert refreshed(post).error_code == "worker_lost"
    assert posts.execute_publish(post.pk) == "uncertain"
    assert fake_fb.publish_calls == []


def test_a_live_lease_is_left_alone(owner, fake_fb):
    post = queued_post(owner)
    SocialPost.objects.filter(pk=post.pk).update(
        state=PostState.PUBLISHING, lease_until=timezone.now() + timedelta(seconds=60)
    )
    assert posts.recover()["marked_uncertain"] == 0


def test_a_stuck_queue_entry_is_requeued_and_sent_once(
    owner, fake_fb, django_capture_on_commit_callbacks
):
    post = queued_post(owner)
    SocialPost.objects.filter(pk=post.pk).update(updated_at=timezone.now() - timedelta(minutes=10))
    assert posts.recover()["requeued"] == 1  # eager celery runs the job
    assert refreshed(post).state == PostState.PUBLISHED
    posts.recover()
    assert len(fake_fb.publish_calls) == 1


def test_a_late_success_upgrades_an_uncertain_post(owner, fake_fb):
    post = queued_post(owner)
    SocialPost.objects.filter(pk=post.pk).update(state=PostState.UNCERTAIN)
    posts._finish(post.pk, PostState.PUBLISHED, external_id="late_1")
    done = refreshed(post)
    assert done.state == PostState.PUBLISHED
    assert done.external_post_id == "late_1"


def test_a_guess_never_overwrites_a_final_state(owner, fake_fb):
    post = queued_post(owner)
    posts.execute_publish(post.pk)
    posts._finish(post.pk, PostState.UNCERTAIN, code="worker_lost")
    assert refreshed(post).state == PostState.PUBLISHED


def test_reconcile_all_resolves_what_it_can(owner, fake_fb):
    fake_fb.script = ["unknown_but_created"]
    post = queued_post(owner, "Hello again")
    posts.execute_publish(post.pk)
    assert posts.reconcile_all() == 1
    assert refreshed(post).state == PostState.PUBLISHED
    assert accounts.active_account(owner)  # still connected
