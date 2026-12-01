"""Cross-owner (IDOR) harness: SRS-SEC-03, threat T06.

1. Every concrete OwnedModel must be registered in endpoints.REGISTRY.
2. For every registered endpoint, owner B must get 404 on owner A's object, and the object
   must be unchanged afterwards.
3. Anonymous callers must get 401 on every registered endpoint.
"""

from __future__ import annotations

import pytest
from django.apps import apps

from apps.common.models import OwnedModel
from tests.idor import assert_foreign_access_hidden, assert_unauthenticated_rejected
from tests.security.endpoints import REGISTRY, NoEndpoint

CASES = [
    pytest.param(label, endpoint, method, id=f"{label}-{method}")
    for label, entry in REGISTRY.items()
    if not isinstance(entry, NoEndpoint)
    for endpoint in entry
    for method in endpoint.methods
]


def test_every_owned_model_is_registered():
    owned = {
        f"{m._meta.app_label}.{m.__name__}"
        for m in apps.get_models()
        if issubclass(m, OwnedModel) and not m._meta.abstract
    }
    missing = owned - set(REGISTRY)
    assert not missing, (
        f"Owned models without a cross-owner test registration: {sorted(missing)}. "
        "Add them to tests/security/endpoints.py (an endpoint or NoEndpoint with a reason)."
    )
    stale = set(REGISTRY) - owned
    assert not stale, f"Registry lists models that no longer exist: {sorted(stale)}"


def test_no_endpoint_entries_carry_a_reason():
    for label, entry in REGISTRY.items():
        if isinstance(entry, NoEndpoint):
            assert len(entry.reason) > 20, f"{label}: give a real reason"


@pytest.mark.django_db
@pytest.mark.parametrize(("label", "endpoint", "method"), CASES)
def test_foreign_owner_cannot_reach_the_object(label, endpoint, method, owner_a, client_b):
    obj = endpoint.create(owner_a)
    before = type(obj).objects.values().get(pk=obj.pk)
    url = endpoint.url.format(id=obj.pk)
    kwargs = {"data": endpoint.payload} if endpoint.payload else {}

    assert_foreign_access_hidden(client_b, method, url, **kwargs)

    assert type(obj).objects.values().get(pk=obj.pk) == before, "foreign request mutated the row"


@pytest.mark.django_db
@pytest.mark.parametrize(("label", "endpoint", "method"), CASES)
def test_anonymous_callers_are_rejected(label, endpoint, method, owner_a):
    obj = endpoint.create(owner_a)
    kwargs = {"data": endpoint.payload} if endpoint.payload else {}
    assert_unauthenticated_rejected(method, endpoint.url.format(id=obj.pk), **kwargs)
