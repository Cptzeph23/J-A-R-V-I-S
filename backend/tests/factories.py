"""factory-boy factories shared by all apps' tests."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, TypeVar

from django.contrib.auth.hashers import make_password
from django.db.models import Model
from factory.declarations import LazyFunction, SelfAttribute, Sequence, SubFactory
from factory.django import DjangoModelFactory

from apps.accounts.models import User
from apps.devices.models import Device
from apps.finance.models import Category, FinancialAccount, Merchant, Transaction

DEFAULT_PASSWORD = "Correct-Horse-Battery-9!"


_M = TypeVar("_M", bound=Model)


class TypedFactory(DjangoModelFactory[_M]):
    """Base factory whose calls are typed as the model instance they return.

    factory-boy builds models through its metaclass, which mypy cannot see; the
    TYPE_CHECKING-only __new__ tells the type checker that `SomeFactory(...)` yields a
    model. It does not exist at runtime.
    """

    class Meta:
        abstract = True

    if TYPE_CHECKING:

        def __new__(cls, *args: Any, **kwargs: Any) -> _M: ...  # type: ignore[misc]


class UserFactory(TypedFactory[User]):
    class Meta:
        model = User

    email = Sequence(lambda n: f"owner{n}@example.com")
    password = LazyFunction(lambda: make_password(DEFAULT_PASSWORD))
    timezone = "Africa/Nairobi"
    default_currency = "KES"
    is_active = True


class DeviceFactory(TypedFactory[Device]):
    class Meta:
        model = Device

    owner = SubFactory(UserFactory)
    platform = "android"
    name = Sequence(lambda n: f"Phone {n}")


class FinancialAccountFactory(TypedFactory[FinancialAccount]):
    class Meta:
        model = FinancialAccount

    owner = SubFactory(UserFactory)
    name = Sequence(lambda n: f"Account {n}")
    type = "bank"
    currency = "KES"


class CategoryFactory(TypedFactory[Category]):
    class Meta:
        model = Category

    owner = SubFactory(UserFactory)
    name = Sequence(lambda n: f"Category {n}")


class MerchantFactory(TypedFactory[Merchant]):
    class Meta:
        model = Merchant

    owner = SubFactory(UserFactory)
    name = Sequence(lambda n: f"Merchant {n}")
    normalized_name = Sequence(lambda n: f"merchant {n}")


class TransactionFactory(TypedFactory[Transaction]):
    """Defaults to a KES 100.00 expense on 2026-10-15. Override `kind` together with the
    sign of `amount_minor`; the database rejects a sign that contradicts the kind."""

    class Meta:
        model = Transaction

    owner = SubFactory(UserFactory)
    account = SubFactory(FinancialAccountFactory, owner=SelfAttribute("..owner"))
    posted_at = LazyFunction(lambda: datetime(2026, 10, 15, 9, 0, tzinfo=UTC))
    posted_on = date(2026, 10, 15)
    amount_minor = -10000
    currency = "KES"
    kind = "expense"
    description = "Test purchase"
    fingerprint = Sequence(lambda n: f"{n:064d}")
