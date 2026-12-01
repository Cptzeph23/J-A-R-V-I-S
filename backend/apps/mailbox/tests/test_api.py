from __future__ import annotations

import pytest

from tests.auth_fixtures import AuthedClient
from tests.mail_fixtures import make_connected

pytestmark = pytest.mark.django_db
URL = "/api/v1/mail/messages"


def test_lists_synced_metadata_with_the_subject_decrypted(client_a: AuthedClient, fake_google):
    fake_google.add_message(
        "m1", subject="Quarterly invoice", labels=("INBOX", "UNREAD", "IMPORTANT")
    )
    fake_google.add_message("m2", subject="Sale!", labels=("INBOX", "CATEGORY_PROMOTIONS"))
    make_connected(client_a.user, fake_google)
    body = client_a.get(URL).json()["results"]
    assert {m["subject"] for m in body} == {"Quarterly invoice", "Sale!"}
    first = next(m for m in body if m["subject"] == "Quarterly invoice")
    assert first["is_unread"]
    assert first["is_important"]
    assert first["needs_reply"]
    assert "body" not in first
    assert "from" not in first


def test_filters(client_a: AuthedClient, fake_google):
    fake_google.add_message("m1", subject="A", labels=("INBOX", "UNREAD"))
    fake_google.add_message("m2", subject="B", labels=("INBOX", "CATEGORY_PROMOTIONS"))
    make_connected(client_a.user, fake_google)
    assert [m["subject"] for m in client_a.get(URL, {"needs_reply": "true"}).json()["results"]] == [
        "A"
    ]
    assert [
        m["subject"] for m in client_a.get(URL, {"category": "promotions"}).json()["results"]
    ] == ["B"]
    assert [m["subject"] for m in client_a.get(URL, {"unread": "false"}).json()["results"]] == ["B"]
    assert client_a.get(URL, {"unread": "maybe"}).status_code == 400


def test_other_owners_see_nothing(client_a: AuthedClient, client_b: AuthedClient, fake_google):
    fake_google.add_message("m1", subject="Private")
    make_connected(client_a.user, fake_google)
    assert client_b.get(URL).json()["results"] == []
