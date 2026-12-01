import importlib

import pytest
from django.contrib.auth.hashers import Argon2PasswordHasher
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.accounts.models import User, normalize_email
from tests.factories import DEFAULT_PASSWORD

pytestmark = pytest.mark.django_db


def test_create_user_normalizes_email_and_hashes_password():
    user = User.objects.create_user("  Owner@Example.COM ", DEFAULT_PASSWORD)
    assert user.email == "owner@example.com"
    assert user.password != DEFAULT_PASSWORD
    assert user.check_password(DEFAULT_PASSWORD)
    assert not user.check_password("wrong")
    assert user.is_active
    assert user.timezone == "Africa/Nairobi"
    assert user.default_currency == "KES"


@pytest.mark.parametrize(("email", "password"), [("", "x"), ("a@example.com", "")])
def test_create_user_requires_email_and_password(email, password):
    with pytest.raises(ValueError, match="required"):
        User.objects.create_user(email, password)


def test_invalid_timezone_is_rejected():
    with pytest.raises(ValidationError):
        User.objects.create_user("a@example.com", DEFAULT_PASSWORD, timezone="Mars/Olympus")


def test_unsupported_currency_is_rejected():
    with pytest.raises(ValidationError):
        User.objects.create_user("a@example.com", DEFAULT_PASSWORD, default_currency="XXX")


def test_email_is_unique():
    User.objects.create_user("a@example.com", DEFAULT_PASSWORD)
    with pytest.raises((ValidationError, IntegrityError)), transaction.atomic():
        User.objects.create_user("A@example.com", DEFAULT_PASSWORD)


def test_primary_key_is_a_uuid():
    user = User.objects.create_user("a@example.com", DEFAULT_PASSWORD)
    assert len(str(user.pk)) == 36


def test_normalize_email():
    assert normalize_email("  Mixed@Case.Org ") == "mixed@case.org"


def test_production_hashing_is_argon2_first():
    base = importlib.import_module("config.settings.base")
    assert base.PASSWORD_HASHERS[0].endswith("Argon2PasswordHasher")
    # Test settings use a fast hasher, so exercise Argon2 directly to prove it is usable.
    hasher = Argon2PasswordHasher()
    encoded = hasher.encode("correct horse", hasher.salt())
    assert encoded.startswith("argon2$")
    assert hasher.verify("correct horse", encoded)
    assert not hasher.verify("wrong", encoded)


def test_password_policy_has_minimum_length_12():
    base = importlib.import_module("config.settings.base")
    lengths = [
        v["OPTIONS"]["min_length"]
        for v in base.AUTH_PASSWORD_VALIDATORS
        if v["NAME"].endswith("MinimumLengthValidator")
    ]
    assert lengths == [12]
