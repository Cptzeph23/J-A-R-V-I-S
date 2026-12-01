from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotAuthenticated
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.models import User
from apps.common.errors import ErrorEnvelopeSerializer
from apps.common.pagination import CursorPage
from apps.common.permissions import IsObjectOwner, OwnerScopedQuerysetMixin
from apps.finance.reports import InvalidMonthError, month_bounds
from apps.finance.services import records

from .. import presenters
from ..models import Recommendation
from ..services import analysis, recommendations, scenario
from . import serializers as s

TAG = "advisor"


def _user(request: Request) -> User:
    user = request.user
    if not isinstance(user, User):
        raise NotAuthenticated()
    return user


def _month(request: Request, today: date) -> date:
    raw = request.query_params.get("month") or today.strftime("%Y-%m")
    try:
        return month_bounds(raw)[0]
    except InvalidMonthError as exc:
        raise serializers.ValidationError({"month": [str(exc)]}) from exc


class RecurringView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = serializers.Serializer
    pagination_class = None

    @extend_schema(
        operation_id="advisor_recurring",
        tags=[TAG],
        responses={200: OpenApiTypes.OBJECT},
        description="Charges that repeat at a steady interval, with the evidence for each. "
        "A pattern in recorded transactions, not knowledge of a contract.",
    )
    def get(self, request: Request) -> Response:
        owner = _user(request)
        today = records.owner_today(owner, timezone.now())
        report = analysis.recurring(owner, today=today, currency=owner.default_currency)
        return Response(presenters.recurring_dict(report))


class AnomalyView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = serializers.Serializer
    pagination_class = None

    @extend_schema(
        operation_id="advisor_anomalies",
        tags=[TAG],
        parameters=[OpenApiParameter("month", OpenApiTypes.STR, description="YYYY-MM")],
        responses={200: OpenApiTypes.OBJECT, 400: ErrorEnvelopeSerializer},
        description="Categories and purchases far above the owner's own history. Needs at "
        "least three earlier months of data in a category.",
    )
    def get(self, request: Request) -> Response:
        owner = _user(request)
        today = records.owner_today(owner, timezone.now())
        report = analysis.anomalies(
            owner, month=_month(request, today), currency=owner.default_currency
        )
        return Response(presenters.anomalies_dict(report, records.category_names(owner)))


class RecommendationListView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.RecommendationSerializer
    pagination_class = CursorPage

    @extend_schema(
        operation_id="advisor_recommendations_list",
        tags=[TAG],
        parameters=[OpenApiParameter("state", OpenApiTypes.STR)],
        responses={200: s.RecommendationSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        rows = Recommendation.objects.for_owner(_user(request)).order_by("-created_at", "id")
        state = request.query_params.get("state")
        if state:
            rows = rows.filter(state=state)
        page = self.paginate_queryset(rows)
        return self.get_paginated_response(s.RecommendationSerializer(page, many=True).data)


class RecommendationRefreshView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = serializers.Serializer
    pagination_class = None

    @extend_schema(
        operation_id="advisor_recommendations_refresh",
        tags=[TAG],
        request=None,
        responses={200: OpenApiTypes.OBJECT},
        description="Recompute recommendations from the recorded data. Safe to repeat: open "
        "recommendations are updated, never duplicated, and rejected ones stay hidden for 90 days.",
    )
    def post(self, request: Request) -> Response:
        counts = recommendations.refresh(_user(request), now=timezone.now())
        return Response(counts)


class _DecisionView(OwnerScopedQuerysetMixin, GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.RecommendationSerializer
    queryset = Recommendation.objects.all()
    permission_classes = [IsAuthenticated, IsObjectOwner]
    pagination_class = None


class RecommendationAcceptView(_DecisionView):
    @extend_schema(
        operation_id="advisor_recommendations_accept",
        tags=[TAG],
        request=None,
        responses={
            200: s.RecommendationSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
        description="Records the decision and starts a 30 day measurement window. Nothing is "
        "changed in your accounts; you make any real-world change yourself.",
    )
    def post(self, request: Request, pk: uuid.UUID) -> Response:
        row = recommendations.accept(_user(request), self.get_object(), now=timezone.now())
        return Response(s.RecommendationSerializer(row).data)


class RecommendationRejectView(_DecisionView):
    @extend_schema(
        operation_id="advisor_recommendations_reject",
        tags=[TAG],
        request=s.RejectSerializer,
        responses={
            200: s.RecommendationSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, pk: uuid.UUID) -> Response:
        data = s.RejectSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        row = recommendations.reject(
            _user(request),
            self.get_object(),
            reason=data.validated_data["reason"],
            now=timezone.now(),
        )
        return Response(s.RecommendationSerializer(row).data)


class ScenarioView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.ScenarioRequestSerializer
    pagination_class = None

    @extend_schema(
        operation_id="advisor_scenarios_run",
        tags=[TAG],
        request=s.ScenarioRequestSerializer,
        responses={200: OpenApiTypes.OBJECT, 400: ErrorEnvelopeSerializer},
        description="What-if arithmetic on the last complete months. Nothing is stored and "
        "nothing in your accounts changes.",
    )
    def post(self, request: Request) -> Response:
        data = s.ScenarioRequestSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v: dict[str, Any] = data.validated_data
        result = scenario.run(
            _user(request),
            adjustments=[dict(a) for a in v["adjustments"]],
            horizon_months=v["horizon_months"],
            now=timezone.now(),
        )
        return Response(scenario.result_dict(result))
