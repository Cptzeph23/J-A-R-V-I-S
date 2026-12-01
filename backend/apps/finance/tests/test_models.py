import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.common.money import Money
from apps.finance.models import FinancialAccount, Transaction
from tests.factories import FinancialAccountFactory, TransactionFactory, UserFactory

pytestmark = pytest.mark.django_db


def test_money_property_reflects_amount_and_currency():
    tx = TransactionFactory(amount_minor=-123450)
    assert tx.money == Money(-123450, "KES")


@pytest.mark.parametrize(
    ("kind", "amount"),
    [
        ("expense", 100),
        ("fee", 100),
        ("transfer_out", 100),
        ("income", -100),
        ("refund", -100),
        ("transfer_in", -100),
        ("expense", 0),
        ("income", 0),
    ],
)
def test_database_rejects_a_sign_that_contradicts_the_kind(kind, amount):
    with pytest.raises(IntegrityError), transaction.atomic():
        TransactionFactory(kind=kind, amount_minor=amount)


@pytest.mark.parametrize(
    ("kind", "amount"),
    [
        ("expense", -1),
        ("fee", -1),
        ("transfer_out", -1),
        ("income", 1),
        ("refund", 1),
        ("transfer_in", 1),
    ],
)
def test_valid_sign_and_kind_combinations_are_accepted(kind, amount):
    assert TransactionFactory(kind=kind, amount_minor=amount).pk


def test_live_fingerprint_is_unique_per_account():
    first = TransactionFactory(fingerprint="a" * 64)
    with pytest.raises(IntegrityError), transaction.atomic():
        TransactionFactory(owner=first.owner, account=first.account, fingerprint="a" * 64)


def test_same_fingerprint_is_allowed_in_another_account_or_owner():
    first = TransactionFactory(fingerprint="b" * 64)
    other_account = FinancialAccountFactory(owner=first.owner)
    assert TransactionFactory(owner=first.owner, account=other_account, fingerprint="b" * 64).pk
    assert TransactionFactory(fingerprint="b" * 64).pk  # different owner


def test_soft_deleted_row_frees_its_fingerprint():
    first = TransactionFactory(fingerprint="c" * 64)
    first.soft_delete()
    assert TransactionFactory(owner=first.owner, account=first.account, fingerprint="c" * 64).pk


def test_live_for_owner_hides_deleted_and_foreign_rows():
    mine = TransactionFactory()
    gone = TransactionFactory(owner=mine.owner, account=mine.account)
    gone.deleted_at = timezone.now()
    gone.save()
    TransactionFactory()  # someone else's
    assert list(Transaction.objects.live_for_owner(mine.owner)) == [mine]


def test_account_name_is_unique_per_owner_but_not_across_owners():
    owner = UserFactory()
    FinancialAccountFactory(owner=owner, name="M-Pesa")
    with pytest.raises(IntegrityError), transaction.atomic():
        FinancialAccountFactory(owner=owner, name="M-Pesa")
    assert FinancialAccountFactory(name="M-Pesa").pk


def test_reported_balance_needs_both_value_and_timestamp():
    with pytest.raises(IntegrityError), transaction.atomic():
        FinancialAccountFactory(reported_balance_minor=5000)
    with pytest.raises(IntegrityError), transaction.atomic():
        FinancialAccountFactory(reported_balance_at=timezone.now())
    account = FinancialAccountFactory(
        reported_balance_minor=5000, reported_balance_at=timezone.now()
    )
    assert isinstance(account, FinancialAccount)
