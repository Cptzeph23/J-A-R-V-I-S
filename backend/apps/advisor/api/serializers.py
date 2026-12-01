from __future__ import annotations

from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.common.money import Money
from apps.finance.api.serializers import MoneySerializer

from ..models import Recommendation, RejectReason
from ..scenarios import KINDS, MAX_HORIZON_MONTHS


class RecommendationSerializer(serializers.ModelSerializer[Recommendation]):
    estimated_monthly = serializers.SerializerMethodField()

    class Meta:
        model = Recommendation
        fields = [
            "id",
            "kind",
            "title",
            "summary",
            "state",
            "estimated_monthly",
            "payload",
            "review_on",
            "decided_at",
            "reject_reason",
            "outcome",
            "created_at",
        ]
        read_only_fields = fields

    @extend_schema_field(MoneySerializer())
    def get_estimated_monthly(self, obj: Recommendation) -> dict[str, Any]:
        return Money(obj.estimated_monthly_minor, obj.currency).to_dict()


class RejectSerializer(serializers.Serializer[Any]):
    reason = serializers.ChoiceField(choices=RejectReason.choices, default=RejectReason.OTHER)


class AdjustmentSerializer(serializers.Serializer[Any]):
    kind = serializers.ChoiceField(choices=sorted(KINDS))
    name = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    category_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    percent = serializers.DecimalField(
        max_digits=7, decimal_places=2, required=False, allow_null=True, default=None
    )
    amount_minor = serializers.IntegerField(
        min_value=-(10**12), max_value=10**12, required=False, allow_null=True, default=None
    )


class ScenarioRequestSerializer(serializers.Serializer[Any]):
    horizon_months = serializers.IntegerField(min_value=1, max_value=MAX_HORIZON_MONTHS, default=12)
    adjustments = serializers.ListField(child=AdjustmentSerializer(), min_length=1, max_length=10)
