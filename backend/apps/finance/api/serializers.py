from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.common.fields import StrictDateTimeField
from apps.common.money import CURRENCY_EXPONENTS, Money

from ..domain import KIND_HINTS
from ..importers.csv_importer import AMOUNT_MODES
from ..models import (
    AccountingPolicy,
    AccountType,
    Budget,
    Category,
    CategoryRule,
    FinancialAccount,
    ImportBatch,
    ImportPolicy,
    Merchant,
    RuleMatchType,
    Transaction,
    Verification,
)
from ..services.imports import DATE_FORMATS


class MoneySerializer(serializers.Serializer[Any]):
    amount_minor = serializers.IntegerField(min_value=-(10**15), max_value=10**15)
    currency = serializers.CharField(min_length=3, max_length=3)

    def validate_currency(self, value: str) -> str:
        code = value.upper()
        if code not in CURRENCY_EXPONENTS:
            raise serializers.ValidationError("Unsupported currency.")
        return code

    def to_internal_value(self, data: Any) -> Money:
        validated = super().to_internal_value(data)
        return Money(validated["amount_minor"], validated["currency"])


def money_out(amount_minor: int, currency: str) -> dict[str, Any]:
    return Money(amount_minor, currency).to_dict()


class AccountSerializer(serializers.ModelSerializer[FinancialAccount]):
    reported_balance = serializers.SerializerMethodField()

    class Meta:
        model = FinancialAccount
        fields = [
            "id",
            "name",
            "type",
            "currency",
            "include_in_spend",
            "reported_balance",
            "reported_balance_at",
            "created_at",
        ]
        read_only_fields = fields

    @extend_schema_field(MoneySerializer(allow_null=True))
    def get_reported_balance(self, obj: FinancialAccount) -> dict[str, Any] | None:
        if obj.reported_balance_minor is None:
            return None
        return money_out(obj.reported_balance_minor, obj.currency)


class AccountCreateSerializer(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=100, trim_whitespace=True)
    type = serializers.ChoiceField(choices=AccountType.choices, default=AccountType.OTHER)
    currency = serializers.CharField(min_length=3, max_length=3)
    include_in_spend = serializers.BooleanField(default=True)
    reported_balance = MoneySerializer(required=False, allow_null=True)
    reported_balance_at = StrictDateTimeField(required=False, allow_null=True)

    def validate_currency(self, value: str) -> str:
        code = value.upper()
        if code not in CURRENCY_EXPONENTS:
            raise serializers.ValidationError("Unsupported currency.")
        return code


class AccountUpdateSerializer(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=100, trim_whitespace=True, required=False)
    type = serializers.ChoiceField(choices=AccountType.choices, required=False)
    include_in_spend = serializers.BooleanField(required=False)
    reported_balance = MoneySerializer(required=False, allow_null=True)
    reported_balance_at = StrictDateTimeField(required=False, allow_null=True)


class CategorySerializer(serializers.ModelSerializer[Category]):
    class Meta:
        model = Category
        fields = ["id", "name", "parent", "essential", "created_at"]
        read_only_fields = fields


class CategoryCreateSerializer(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=100, trim_whitespace=True)
    # `parent` shadows Field.parent for the type checker only; DRF removes declared fields.
    parent = serializers.UUIDField(required=False, allow_null=True)  # type: ignore[assignment]
    essential = serializers.BooleanField(default=False)


class CategoryUpdateSerializer(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=100, trim_whitespace=True, required=False)
    # `parent` shadows Field.parent for the type checker only; DRF removes declared fields.
    parent = serializers.UUIDField(required=False, allow_null=True)  # type: ignore[assignment]
    essential = serializers.BooleanField(required=False)


class MerchantSerializer(serializers.ModelSerializer[Merchant]):
    class Meta:
        model = Merchant
        fields = ["id", "name", "default_category"]
        read_only_fields = fields


class RuleSerializer(serializers.ModelSerializer[CategoryRule]):
    class Meta:
        model = CategoryRule
        fields = ["id", "match_type", "pattern", "category", "priority", "created_at"]
        read_only_fields = fields


class RuleCreateSerializer(serializers.Serializer[Any]):
    match_type = serializers.ChoiceField(choices=RuleMatchType.choices)
    pattern = serializers.CharField(max_length=200, trim_whitespace=True)
    category = serializers.UUIDField()
    priority = serializers.IntegerField(min_value=0, max_value=10_000, default=100)


class PolicySerializer(serializers.ModelSerializer[AccountingPolicy]):
    class Meta:
        model = AccountingPolicy
        fields = ["treat_transfers_as_spend"]
        read_only_fields = fields


class PolicyUpdateSerializer(serializers.Serializer[Any]):
    treat_transfers_as_spend = serializers.BooleanField()


class TransactionSerializer(serializers.ModelSerializer[Transaction]):
    amount = serializers.SerializerMethodField()
    merchant = serializers.SerializerMethodField()

    class Meta:
        model = Transaction
        fields = [
            "id",
            "account",
            "posted_at",
            "posted_on",
            "has_time",
            "amount",
            "kind",
            "description",
            "merchant",
            "category",
            "category_source",
            "provider_ref",
            "verification",
            "created_at",
        ]
        read_only_fields = fields

    @extend_schema_field(MoneySerializer())
    def get_amount(self, obj: Transaction) -> dict[str, Any]:
        return money_out(obj.amount_minor, obj.currency)

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_merchant(self, obj: Transaction) -> str | None:
        return obj.merchant.name if obj.merchant else None


class TransactionCreateSerializer(serializers.Serializer[Any]):
    account = serializers.UUIDField()
    amount = MoneySerializer()
    posted_at = StrictDateTimeField(required=False)
    posted_on = serializers.DateField(required=False)
    kind = serializers.ChoiceField(
        choices=sorted(KIND_HINTS), required=False, allow_blank=True, default=""
    )
    description = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default=""
    )
    merchant = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    category = serializers.UUIDField(required=False, allow_null=True)
    provider_ref = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if ("posted_at" in attrs) == ("posted_on" in attrs):
            raise serializers.ValidationError(
                {"posted_at": ["Provide exactly one of posted_at or posted_on."]}
            )
        posted_on = attrs.get("posted_on")
        if posted_on and posted_on > timezone.localdate() + timedelta(days=1):
            raise serializers.ValidationError({"posted_on": ["Must not be in the future."]})
        return attrs


class TransactionUpdateSerializer(serializers.Serializer[Any]):
    description = serializers.CharField(max_length=500, required=False, allow_blank=True)
    merchant = serializers.CharField(max_length=200, required=False, allow_blank=True)
    category = serializers.UUIDField(required=False, allow_null=True)
    verification = serializers.ChoiceField(choices=Verification.choices, required=False)


class ImportBatchSerializer(serializers.ModelSerializer[ImportBatch]):
    class Meta:
        model = ImportBatch
        fields = [
            "id",
            "account",
            "source",
            "policy",
            "status",
            "file_name",
            "rows_total",
            "rows_imported",
            "rows_duplicate",
            "rows_rejected",
            "report",
            "created_at",
        ]
        read_only_fields = fields


class ImportUploadSerializer(serializers.Serializer[Any]):
    account = serializers.UUIDField()
    file = serializers.FileField(allow_empty_file=False)
    date_format = serializers.ChoiceField(choices=sorted(DATE_FORMATS), default="%Y-%m-%d")
    amount_mode = serializers.ChoiceField(choices=list(AMOUNT_MODES), default="signed")
    policy = serializers.ChoiceField(choices=ImportPolicy.choices, default=ImportPolicy.PARTIAL)
    column_map = serializers.JSONField(required=False)

    def validate_column_map(self, value: Any) -> dict[str, str]:
        allowed = {
            "date_column",
            "description_column",
            "amount_column",
            "debit_column",
            "credit_column",
            "currency_column",
            "reference_column",
            "merchant_column",
            "type_column",
        }
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError as exc:
                raise serializers.ValidationError("Must be valid JSON.") from exc
        if not isinstance(value, dict):
            raise serializers.ValidationError("Must be an object.")
        unknown = set(value) - allowed
        if unknown:
            raise serializers.ValidationError(f"Unknown keys: {', '.join(sorted(unknown))}.")
        cleaned: dict[str, str] = {}
        for key, item in value.items():
            if not isinstance(item, str) or not item.strip() or len(item) > 100:
                raise serializers.ValidationError(f"{key} must be a short non-empty string.")
            cleaned[key] = item.strip()
        return cleaned


class BudgetSerializer(serializers.ModelSerializer[Budget]):
    limit = serializers.SerializerMethodField()

    class Meta:
        model = Budget
        fields = ["id", "category", "limit", "created_at"]
        read_only_fields = fields

    @extend_schema_field(MoneySerializer())
    def get_limit(self, obj: Budget) -> dict[str, Any]:
        return obj.limit.to_dict()


class BudgetCreateSerializer(serializers.Serializer[Any]):
    # `category` shadows Field attributes for the type checker only.
    category = serializers.UUIDField(required=False, allow_null=True, default=None)
    limit_minor = serializers.IntegerField(min_value=1, max_value=10**15)
    currency = serializers.CharField(min_length=3, max_length=3, required=False)

    def validate_currency(self, value: str) -> str:
        code = value.upper()
        if code not in CURRENCY_EXPONENTS:
            raise serializers.ValidationError("Unsupported currency.")
        return code


class BudgetUpdateSerializer(serializers.Serializer[Any]):
    limit_minor = serializers.IntegerField(min_value=1, max_value=10**15)
