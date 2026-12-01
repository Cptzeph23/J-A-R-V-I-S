import uuid
from datetime import date

from apps.finance.fingerprint import import_fingerprint, manual_fingerprint

OWNER = uuid.UUID(int=1)
ACCOUNT = uuid.UUID(int=2)
BASE = {
    "owner_id": OWNER,
    "account_id": ACCOUNT,
    "posted_on": date(2026, 10, 1),
    "amount_minor": -12500,
    "currency": "KES",
    "description": "NAIVAS WESTLANDS",
}


def fp(**overrides):
    return import_fingerprint(**{**BASE, **overrides})


def test_fingerprint_is_stable_and_64_hex_chars():
    assert fp() == fp()
    assert len(fp()) == 64
    int(fp(), 16)


def test_description_case_and_spacing_do_not_matter():
    assert fp(description="  naivas   westlands ") == fp()


def test_each_identity_field_changes_the_fingerprint():
    variants = [
        fp(posted_on=date(2026, 10, 2)),
        fp(amount_minor=-12501),
        fp(currency="USD"),
        fp(description="Quickmart"),
        fp(account_id=uuid.UUID(int=3)),
        fp(owner_id=uuid.UUID(int=9)),
    ]
    assert len({fp(), *variants}) == 7


def test_provider_reference_alone_identifies_the_transaction():
    a = fp(provider_ref="SJK7XYZ123", description="PAID TO NAIVAS", amount_minor=-100)
    b = fp(
        provider_ref="  sjk7xyz123 ",
        description="Naivas (different export wording)",
        amount_minor=-100,
        posted_on=date(2026, 10, 3),
    )
    assert a == b


def test_provider_reference_is_still_scoped_to_account_and_owner():
    base = fp(provider_ref="REF1")
    assert base != fp(provider_ref="REF1", account_id=uuid.UUID(int=3))
    assert base != fp(provider_ref="REF1", owner_id=uuid.UUID(int=9))


def test_manual_fingerprints_never_collide():
    assert len({manual_fingerprint() for _ in range(200)}) == 200
