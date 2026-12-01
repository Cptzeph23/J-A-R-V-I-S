from collections.abc import Iterator

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

pytest_plugins = [
    "tests.auth_fixtures",
    "tests.agent_fixtures",
    "tests.mail_fixtures",
    "tests.notification_fixtures",
    "tests.social_fixtures",
]


@pytest.fixture(autouse=True)
def _clean_cache() -> Iterator[None]:
    """Throttle/lockout counters must never leak between tests."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def api_client() -> APIClient:
    return APIClient()
