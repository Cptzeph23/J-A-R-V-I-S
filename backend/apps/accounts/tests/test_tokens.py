import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from django.conf import settings

from apps.accounts import tokens
from apps.accounts.tokens import TokenError

USER = uuid.uuid4()
DEVICE = uuid.uuid4()


def payload(**overrides):
    now = datetime.now(UTC)
    base = {
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "sub": str(USER),
        "did": str(DEVICE),
        "jti": "abc",
        "typ": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
    }
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}


def forge(claims, key=None, algorithm="HS256"):
    return jwt.encode(claims, key or settings.JWT_SIGNING_KEY, algorithm=algorithm)


def test_round_trip():
    token, expires = tokens.issue_access_token(user_id=USER, device_id=DEVICE)
    claims = tokens.decode_access_token(token)
    assert claims.user_id == USER
    assert claims.device_id == DEVICE
    assert claims.expires_at == expires.replace(microsecond=0)
    assert len(claims.jti) == 32


def test_each_token_has_a_unique_jti():
    a, _ = tokens.issue_access_token(user_id=USER, device_id=DEVICE)
    b, _ = tokens.issue_access_token(user_id=USER, device_id=DEVICE)
    assert tokens.decode_access_token(a).jti != tokens.decode_access_token(b).jti


def test_lifetime_follows_settings(settings):
    settings.ACCESS_TOKEN_LIFETIME_SECONDS = 120
    now = datetime.now(UTC)
    _, expires = tokens.issue_access_token(user_id=USER, device_id=DEVICE, now=now)
    assert expires - now == timedelta(seconds=120)


def test_expired_token_is_rejected():
    long_ago = datetime.now(UTC) - timedelta(hours=2)
    token, _ = tokens.issue_access_token(user_id=USER, device_id=DEVICE, now=long_ago)
    with pytest.raises(TokenError):
        tokens.decode_access_token(token)


def test_token_signed_with_another_key_is_rejected():
    with pytest.raises(TokenError):
        tokens.decode_access_token(forge(payload(), key="x" * 64))


def test_alg_none_token_is_rejected():
    unsigned = jwt.encode(payload(), key="", algorithm="none")
    with pytest.raises(TokenError):
        tokens.decode_access_token(unsigned)


@pytest.mark.filterwarnings("ignore:The HMAC key")
def test_other_hmac_algorithm_is_rejected():
    with pytest.raises(TokenError):
        tokens.decode_access_token(forge(payload(), algorithm="HS512"))


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "someone-else"},
        {"iss": "someone-else"},
        {"typ": "refresh"},
        {"typ": None},
        {"sub": None},
        {"did": None},
        {"jti": None},
        {"exp": None},
        {"iat": None},
        {"sub": "not-a-uuid"},
        {"did": "not-a-uuid"},
    ],
)
def test_invalid_claims_are_rejected(overrides):
    with pytest.raises(TokenError):
        tokens.decode_access_token(forge(payload(**overrides)))


@pytest.mark.parametrize("garbage", ["", "abc", "a.b.c", "Bearer x", "\x00"])
def test_garbage_is_rejected(garbage):
    with pytest.raises(TokenError):
        tokens.decode_access_token(garbage)


def test_separate_jwt_signing_key_is_honoured(settings):
    settings.JWT_SIGNING_KEY = "j" * 64
    token, _ = tokens.issue_access_token(user_id=USER, device_id=DEVICE)
    assert tokens.decode_access_token(token).user_id == USER
    # A token signed with the Django secret key must not be accepted.
    with pytest.raises(TokenError):
        tokens.decode_access_token(forge(payload(), key=settings.SECRET_KEY))


def test_refresh_secrets_are_unique_and_hash_is_deterministic():
    secrets_ = {tokens.new_refresh_secret() for _ in range(50)}
    assert len(secrets_) == 50
    secret = tokens.new_refresh_secret()
    assert tokens.hash_refresh_secret(secret) == tokens.hash_refresh_secret(secret)
    assert tokens.hash_refresh_secret(secret) != secret
    assert len(tokens.hash_refresh_secret(secret)) == 64
