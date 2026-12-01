"""The email card is explicit about not being available when no mailbox is connected."""

from __future__ import annotations

import pytest

from tests.auth_fixtures import AuthedClient

pytestmark = pytest.mark.django_db


def test_email_card_is_unavailable_not_zero(client_a: AuthedClient):
    body = client_a.get("/api/v1/dashboard/email").json()
    assert body == {
        "available": False,
        "reason": "mail_not_connected",
        "source": "none",
        "data_as_of": None,
    }
