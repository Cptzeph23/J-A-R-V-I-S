"""The user model.

Deliberately minimal: no PermissionsMixin, no is_staff/is_superuser, no Django admin.
Authorization in this system is owner-scoping plus the agent policy engine, not Django
model permissions. TOTP credentials live in their own tables (MfaCredential,
MfaRecoveryCode), not on the user row.
"""

from __future__ import annotations

from typing import Any, ClassVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.core.exceptions import ValidationError
from django.db import models

from apps.common.models import BaseModel, OwnedModel
from apps.common.money import CURRENCY_EXPONENTS


def validate_timezone(value: str) -> None:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValidationError(f"Unknown timezone: {value!r}") from exc


def validate_currency(value: str) -> None:
    if value not in CURRENCY_EXPONENTS:
        raise ValidationError(f"Unsupported currency: {value!r}")


def normalize_email(email: str) -> str:
    return email.strip().lower()


class UserManager(BaseUserManager["User"]):
    use_in_migrations = True

    def create_user(self, email: str, password: str, **extra_fields: Any) -> User:
        email = normalize_email(email)
        if not email:
            raise ValueError("An email address is required.")
        if not password:
            raise ValueError("A password is required.")
        user = self.model(email=email, **extra_fields)
        user.full_clean(exclude=["password"])
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(BaseModel, AbstractBaseUser):
    email = models.EmailField(max_length=254, unique=True)
    timezone = models.CharField(
        max_length=64, default="Africa/Nairobi", validators=[validate_timezone]
    )
    default_currency = models.CharField(max_length=3, default="KES", validators=[validate_currency])
    is_active = models.BooleanField(default=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    class Meta:
        db_table = "users"

    def __str__(self) -> str:
        return self.email


class MfaCredential(OwnedModel):
    """The owner's TOTP secret (RFC 6238). At most one row per owner.

    A row without `confirmed_at` is a pending enrolment and does not protect login. The secret
    is sealed (AES-GCM, bound to the owner) and is never returned after enrolment starts.
    `last_used_step` is the newest accepted 30-second step: a code can never be used twice.
    """

    secret_sealed = models.TextField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_used_step = models.BigIntegerField(default=0)

    class Meta:
        db_table = "mfa_credentials"
        constraints = [
            models.UniqueConstraint(fields=["owner"], name="mfa_credential_one_per_owner"),
        ]


class MfaRecoveryCode(OwnedModel):
    """One single-use recovery code, stored only as a SHA-256 digest."""

    code_hash = models.CharField(max_length=64)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "mfa_recovery_codes"
        constraints = [
            models.UniqueConstraint(fields=["owner", "code_hash"], name="mfa_recovery_unique"),
        ]
