import urllib.parse
import uuid

import pytest

from apps.social.models import PostState, SocialPost
from apps.social.providers.base import PageGrant
from tests.factories import UserFactory
from tests.social_fixtures import connect_page, state_from

pytestmark = pytest.mark.django_db
BASE = "/api/v1/social"


def key() -> dict[str, str]:
    return {"HTTP_IDEMPOTENCY_KEY": uuid.uuid4().hex}


@pytest.fixture
def connected(owner_a, fake_fb):
    connect_page(owner_a)
    return owner_a


def create(client, text="Hello world", **extra):
    return client.post(f"{BASE}/posts", {"text": text, **extra}, format="json", **key())


def test_everything_needs_authentication(api_client):
    for method, path in [
        ("get", "/account"),
        ("post", "/connect"),
        ("get", "/posts"),
        ("post", "/posts"),
        ("get", "/analytics"),
        ("post", "/analytics/refresh"),
    ]:
        assert getattr(api_client, method)(BASE + path).status_code == 401


def test_account_404_before_connecting_then_visible(client_a, owner_a, fake_fb):
    assert client_a.get(f"{BASE}/account").status_code == 404
    connect_page(owner_a)
    body = client_a.get(f"{BASE}/account").json()
    assert body["page_name"] == "Acme Page"
    assert body["status"] == "connected"
    assert "token" not in str(body).lower()


def test_connect_flow_through_the_api(client_a, api_client, fake_fb, settings):
    settings.SOCIAL_POST_CONNECT_URL = "https://app.example.com/social"
    url = client_a.post(f"{BASE}/connect").json()["authorization_url"]
    resp = api_client.get(f"{BASE}/oauth/callback", {"state": state_from(url), "code": "c"})
    assert resp.status_code == 302
    assert resp["Location"].endswith("?status=connected")
    assert client_a.get(f"{BASE}/account").status_code == 200


def test_callback_with_a_bad_state_redirects_with_a_reason_and_connects_nothing(
    api_client, fake_fb, settings
):
    settings.SOCIAL_POST_CONNECT_URL = "https://app.example.com/social"
    resp = api_client.get(f"{BASE}/oauth/callback", {"state": "forged", "code": "c"})
    assert resp.status_code == 302
    query = urllib.parse.parse_qs(urllib.parse.urlparse(resp["Location"]).query)
    assert query["status"] == ["error"]
    assert query["reason"] == ["invalid_oauth_state"]


def test_callback_without_a_configured_target_returns_the_error_envelope(
    api_client, fake_fb, settings
):
    settings.SOCIAL_POST_CONNECT_URL = ""
    resp = api_client.get(f"{BASE}/oauth/callback", {"state": "forged", "code": "c"})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_oauth_state"


def test_choose_between_pages(client_a, api_client, fake_fb, settings):
    settings.SOCIAL_POST_CONNECT_URL = ""
    fake_fb.pages = [PageGrant("p1", "One", "t1"), PageGrant("p2", "Two", "t2")]
    url = client_a.post(f"{BASE}/connect").json()["authorization_url"]
    assert api_client.get(
        f"{BASE}/oauth/callback", {"state": state_from(url), "code": "c"}
    ).json() == {"status": "select_page"}
    assert client_a.get(f"{BASE}/connect/candidates").json() == [
        {"page_id": "p1", "name": "One"},
        {"page_id": "p2", "name": "Two"},
    ]
    assert (
        client_a.post(f"{BASE}/connect/select", {"page_id": "zzz"}, format="json").status_code
        == 400
    )
    assert (
        client_a.post(f"{BASE}/connect/select", {"page_id": "p2"}, format="json").json()["page_id"]
        == "p2"
    )


def test_cannot_create_without_a_connected_page(client_a, fake_fb):
    resp = create(client_a)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "social_not_connected"


def test_create_requires_an_idempotency_key_and_replays(client_a, connected):
    assert client_a.post(f"{BASE}/posts", {"text": "x"}, format="json").status_code == 400
    headers = key()
    first = client_a.post(f"{BASE}/posts", {"text": "once"}, format="json", **headers)
    second = client_a.post(f"{BASE}/posts", {"text": "once"}, format="json", **headers)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert SocialPost.objects.count() == 1


@pytest.mark.parametrize(
    "body",
    [{"text": ""}, {"text": "x", "link": "http://insecure.example"}, {"text": "x" * 2001}, {}],
)
def test_invalid_posts_are_rejected(client_a, connected, body):
    resp = client_a.post(f"{BASE}/posts", body, format="json", **key())
    assert resp.status_code == 400


def test_full_owner_flow_draft_approve_publish_analytics(client_a, connected, fake_fb):
    post = create(client_a, "Big news", link="https://example.com/news").json()
    assert post["state"] == "draft"
    assert len(post["content_sha256"]) == 64
    pid = post["id"]

    # Cannot publish a draft, and the wrong hash cannot approve.
    assert client_a.post(f"{BASE}/posts/{pid}/publish").status_code == 409
    wrong = client_a.post(
        f"{BASE}/posts/{pid}/approve",
        {"content_sha256": "0" * 64, "confirmation": "tap"},
        format="json",
    )
    assert wrong.status_code == 409
    assert wrong.json()["error"]["code"] == "content_changed"
    bad_confirmation = client_a.post(
        f"{BASE}/posts/{pid}/approve",
        {"content_sha256": post["content_sha256"], "confirmation": "voice"},
        format="json",
    )
    assert bad_confirmation.status_code == 400

    approved = client_a.post(
        f"{BASE}/posts/{pid}/approve",
        {"content_sha256": post["content_sha256"], "confirmation": "tap"},
        format="json",
    )
    assert approved.status_code == 200
    assert approved.json()["state"] == "approved"
    assert fake_fb.publish_calls == []  # approving alone sends nothing

    queued = client_a.post(f"{BASE}/posts/{pid}/publish")
    assert queued.status_code == 202
    assert client_a.post(f"{BASE}/posts/{pid}/publish").status_code == 202  # repeat is safe

    from apps.social.services import posts

    posts.execute_publish(uuid.UUID(pid))
    posts.execute_publish(uuid.UUID(pid))
    final = client_a.get(f"{BASE}/posts/{pid}").json()
    assert final["state"] == "published"
    assert final["external_post_id"] == "page-1_1"
    assert len(fake_fb.publish_calls) == 1

    assert client_a.post(f"{BASE}/analytics/refresh").json() == {"refreshed": 1}
    stats = client_a.get(f"{BASE}/analytics?days=7").json()
    assert stats["totals"] == {"reactions": 3, "comments": 2, "shares": 1}
    assert stats["window_days"] == 7


def test_patch_returns_an_approved_post_to_draft(client_a, connected):
    post = create(client_a, "v1").json()
    client_a.post(
        f"{BASE}/posts/{post['id']}/approve",
        {"content_sha256": post["content_sha256"], "confirmation": "tap"},
        format="json",
    )
    edited = client_a.patch(f"{BASE}/posts/{post['id']}", {"text": "v2"}, format="json").json()
    assert edited["state"] == "draft"
    assert edited["approved_at"] is None
    assert edited["content_sha256"] != post["content_sha256"]


def test_list_filters_by_state_and_hides_other_owners(client_a, client_b, connected):
    create(client_a, "mine")
    assert len(client_a.get(f"{BASE}/posts").json()["results"]) == 1
    assert client_a.get(f"{BASE}/posts?state=published").json()["results"] == []
    assert client_b.get(f"{BASE}/posts").json()["results"] == []


def test_uncertain_post_flow_over_the_api(client_a, connected, fake_fb):
    from apps.social.services import posts

    fake_fb.script = ["unknown_but_created"]
    post = create(client_a, "Maybe live").json()
    client_a.post(
        f"{BASE}/posts/{post['id']}/approve",
        {"content_sha256": post["content_sha256"], "confirmation": "tap"},
        format="json",
    )
    client_a.post(f"{BASE}/posts/{post['id']}/publish")
    posts.execute_publish(uuid.UUID(post["id"]))
    assert client_a.get(f"{BASE}/posts/{post['id']}").json()["state"] == "uncertain"
    again = client_a.post(f"{BASE}/posts/{post['id']}/publish")
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "outcome_uncertain"
    found = client_a.post(f"{BASE}/posts/{post['id']}/reconcile")
    assert found.json()["state"] == "published"
    assert client_a.post(f"{BASE}/posts/{post['id']}/reconcile").status_code == 409


def test_resolve_and_cancel_endpoints(client_a, connected, fake_fb):
    from apps.social.services import posts

    fake_fb.script = ["unknown"]
    post = create(client_a, "x").json()
    pid = post["id"]
    client_a.post(
        f"{BASE}/posts/{pid}/approve",
        {"content_sha256": post["content_sha256"], "confirmation": "tap"},
        format="json",
    )
    client_a.post(f"{BASE}/posts/{pid}/publish")
    posts.execute_publish(uuid.UUID(pid))
    bad = client_a.post(f"{BASE}/posts/{pid}/resolve", {"outcome": "maybe"}, format="json")
    assert bad.status_code == 400
    done = client_a.post(f"{BASE}/posts/{pid}/resolve", {"outcome": "not_published"}, format="json")
    assert done.json()["state"] == "failed"
    cancelled = client_a.post(f"{BASE}/posts/{pid}/cancel")
    assert cancelled.json()["state"] == PostState.CANCELLED


def test_disconnect_endpoint(client_a, connected):
    assert client_a.delete(f"{BASE}/account").json()["status"] == "revoked"
    assert client_a.delete(f"{BASE}/account").status_code == 200
    assert create(client_a).status_code == 409


def test_disconnect_without_an_account_is_404(client_a):
    assert client_a.delete(f"{BASE}/account").status_code == 404


def test_analytics_defaults_for_a_junk_days_value(client_a, connected):
    assert client_a.get(f"{BASE}/analytics?days=abc").json()["window_days"] == 30
    assert client_a.get(f"{BASE}/analytics?days=500").json()["window_days"] == 30


def test_two_owners_are_isolated_end_to_end(client_a, client_b, owner_a, fake_fb):
    other = UserFactory()
    connect_page(owner_a)
    post = create(client_a).json()
    assert client_b.get(f"{BASE}/posts/{post['id']}").status_code == 404
    assert other.pk != owner_a.pk
