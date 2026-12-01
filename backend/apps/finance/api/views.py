from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import NotAuthenticated
from rest_framework.generics import GenericAPIView, ListAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.models import User
from apps.common.errors import ErrorEnvelopeSerializer
from apps.common.idempotency import execute_idempotent
from apps.common.money import Money
from apps.common.pagination import CursorPage
from apps.common.permissions import IsObjectOwner, OwnerScopedQuerysetMixin

from ..errors import ImportFileError
from ..importers.csv_importer import ColumnMapping
from ..models import (
    Budget,
    Category,
    CategoryRule,
    FinancialAccount,
    ImportBatch,
    Merchant,
    Transaction,
)
from ..reports import InvalidMonthError
from ..selectors.transactions import list_transactions
from ..services import accounts as account_service
from ..services import budgets as budget_service
from ..services import imports as import_service
from ..services import records, reporting, taxonomy
from ..services import transactions as tx_service
from . import serializers as s

TAG = "finance"
IDEMPOTENCY_PARAM = OpenApiParameter(
    "Idempotency-Key",
    OpenApiTypes.STR,
    OpenApiParameter.HEADER,
    required=True,
    description="8-128 characters of [A-Za-z0-9._~-]. A retry with the same key and body "
    "returns the first response with `Idempotent-Replay: true`.",
)


def _user(request: Request) -> User:
    user = request.user
    if not isinstance(user, User):
        raise NotAuthenticated()
    return user


class AccountListCreateView(OwnerScopedQuerysetMixin, ListAPIView):  # type: ignore[type-arg]
    serializer_class = s.AccountSerializer
    queryset = FinancialAccount.objects.all()

    def get_queryset(self) -> Any:
        return super().get_queryset().order_by("name", "id")

    @extend_schema(operation_id="finance_accounts_list", tags=[TAG])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="finance_accounts_create",
        tags=[TAG],
        request=s.AccountCreateSerializer,
        responses={201: s.AccountSerializer, 409: ErrorEnvelopeSerializer},
    )
    def post(self, request: Request) -> Response:
        data = s.AccountCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        account = account_service.create_account(
            _user(request),
            name=v["name"],
            account_type=v["type"],
            currency=v["currency"],
            include_in_spend=v["include_in_spend"],
            reported_balance=v.get("reported_balance"),
            reported_balance_at=v.get("reported_balance_at"),
        )
        return Response(s.AccountSerializer(account).data, status=status.HTTP_201_CREATED)


class AccountDetailView(OwnerScopedQuerysetMixin, GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.AccountSerializer
    queryset = FinancialAccount.objects.all()
    permission_classes = [IsAuthenticated, IsObjectOwner]
    pagination_class = None

    @extend_schema(
        operation_id="finance_accounts_retrieve",
        tags=[TAG],
        responses={200: s.AccountSerializer, 404: ErrorEnvelopeSerializer},
    )
    def get(self, request: Request, pk: uuid.UUID) -> Response:
        return Response(s.AccountSerializer(self.get_object()).data)

    @extend_schema(
        operation_id="finance_accounts_update",
        tags=[TAG],
        request=s.AccountUpdateSerializer,
        responses={200: s.AccountSerializer, 404: ErrorEnvelopeSerializer},
    )
    def patch(self, request: Request, pk: uuid.UUID) -> Response:
        account = self.get_object()
        data = s.AccountUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        kwargs: dict[str, Any] = {
            "name": v.get("name"),
            "account_type": v.get("type"),
            "include_in_spend": v.get("include_in_spend"),
        }
        if "reported_balance" in v:
            kwargs["reported_balance"] = v["reported_balance"]
        if "reported_balance_at" in v:
            kwargs["reported_balance_at"] = v["reported_balance_at"]
        account = account_service.update_account(account, **kwargs)
        return Response(s.AccountSerializer(account).data)


class CategoryListCreateView(OwnerScopedQuerysetMixin, ListAPIView):  # type: ignore[type-arg]
    serializer_class = s.CategorySerializer
    queryset = Category.objects.all()

    def get_queryset(self) -> Any:
        return super().get_queryset().order_by("name", "id")

    @extend_schema(operation_id="finance_categories_list", tags=[TAG])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="finance_categories_create",
        tags=[TAG],
        request=s.CategoryCreateSerializer,
        responses={201: s.CategorySerializer, 409: ErrorEnvelopeSerializer},
    )
    def post(self, request: Request) -> Response:
        data = s.CategoryCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        category = taxonomy.create_category(
            _user(request), name=v["name"], parent_id=v.get("parent"), essential=v["essential"]
        )
        return Response(s.CategorySerializer(category).data, status=status.HTTP_201_CREATED)


class CategoryDetailView(OwnerScopedQuerysetMixin, GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.CategorySerializer
    queryset = Category.objects.all()
    permission_classes = [IsAuthenticated, IsObjectOwner]
    pagination_class = None

    @extend_schema(
        operation_id="finance_categories_update",
        tags=[TAG],
        request=s.CategoryUpdateSerializer,
        responses={200: s.CategorySerializer, 404: ErrorEnvelopeSerializer},
    )
    def patch(self, request: Request, pk: uuid.UUID) -> Response:
        category = self.get_object()
        data = s.CategoryUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        category = taxonomy.update_category(
            _user(request),
            category,
            name=v.get("name"),
            essential=v.get("essential"),
            parent_id=v.get("parent"),
            clear_parent="parent" in v and v["parent"] is None,
        )
        return Response(s.CategorySerializer(category).data)


class MerchantListView(OwnerScopedQuerysetMixin, ListAPIView):  # type: ignore[type-arg]
    serializer_class = s.MerchantSerializer
    queryset = Merchant.objects.all()

    def get_queryset(self) -> Any:
        return super().get_queryset().order_by("name", "id")

    @extend_schema(operation_id="finance_merchants_list", tags=[TAG])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)


class RuleListCreateView(OwnerScopedQuerysetMixin, ListAPIView):  # type: ignore[type-arg]
    serializer_class = s.RuleSerializer
    queryset = CategoryRule.objects.all()

    def get_queryset(self) -> Any:
        return super().get_queryset().order_by("priority", "id")

    @extend_schema(operation_id="finance_rules_list", tags=[TAG])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="finance_rules_create",
        tags=[TAG],
        request=s.RuleCreateSerializer,
        responses={201: s.RuleSerializer, 409: ErrorEnvelopeSerializer},
    )
    def post(self, request: Request) -> Response:
        data = s.RuleCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        rule = taxonomy.create_rule(
            _user(request),
            match_type=v["match_type"],
            pattern=v["pattern"],
            category_id=v["category"],
            priority=v["priority"],
        )
        return Response(s.RuleSerializer(rule).data, status=status.HTTP_201_CREATED)


class RuleDetailView(OwnerScopedQuerysetMixin, GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.RuleSerializer
    queryset = CategoryRule.objects.all()
    permission_classes = [IsAuthenticated, IsObjectOwner]
    pagination_class = None

    @extend_schema(
        operation_id="finance_rules_delete",
        tags=[TAG],
        responses={204: None, 404: ErrorEnvelopeSerializer},
    )
    def delete(self, request: Request, pk: uuid.UUID) -> Response:
        taxonomy.delete_rule(self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)


class TransactionPage(CursorPage):
    ordering = ("-posted_at", "-id")


def _parse_uuid(request: Request, name: str) -> uuid.UUID | None:
    raw = request.query_params.get(name)
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise serializers.ValidationError({name: ["Must be a UUID."]}) from exc


def _parse_date(request: Request, name: str) -> date | None:
    raw = request.query_params.get(name)
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise serializers.ValidationError({name: ["Must be YYYY-MM-DD."]}) from exc


class TransactionListCreateView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.TransactionSerializer
    pagination_class = TransactionPage

    def get_queryset(self) -> Any:
        request = self.request
        kind = request.query_params.get("kind") or None
        return list_transactions(
            _user(request),
            account_id=_parse_uuid(request, "account"),
            category_id=_parse_uuid(request, "category"),
            merchant_id=_parse_uuid(request, "merchant"),
            kind=kind,
            date_from=_parse_date(request, "date_from"),
            date_to=_parse_date(request, "date_to"),
            uncategorized=request.query_params.get("uncategorized", "").lower() in {"1", "true"},
        )

    @extend_schema(
        operation_id="finance_transactions_list",
        tags=[TAG],
        parameters=[
            OpenApiParameter("account", OpenApiTypes.UUID),
            OpenApiParameter("category", OpenApiTypes.UUID),
            OpenApiParameter("merchant", OpenApiTypes.UUID),
            OpenApiParameter("kind", OpenApiTypes.STR),
            OpenApiParameter("date_from", OpenApiTypes.DATE),
            OpenApiParameter("date_to", OpenApiTypes.DATE),
            OpenApiParameter("uncategorized", OpenApiTypes.BOOL),
        ],
        responses={200: s.TransactionSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response(s.TransactionSerializer(page, many=True).data)

    @extend_schema(
        operation_id="finance_transactions_create",
        tags=[TAG],
        parameters=[IDEMPOTENCY_PARAM],
        request=s.TransactionCreateSerializer,
        responses={
            201: s.TransactionSerializer,
            400: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
        description="Record one manual transaction. The Idempotency-Key makes a retry after a "
        "lost response safe: the first response is replayed and no second row is created.",
    )
    def post(self, request: Request) -> Response:
        return execute_idempotent(
            request, scope="finance.transaction.create", handler=lambda: self._create(request)
        )

    def _create(self, request: Request) -> Response:
        data = s.TransactionCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        amount: Money = v["amount"]
        tx = tx_service.create_transaction(
            _user(request),
            account_id=v["account"],
            amount=amount,
            posted_at=v.get("posted_at"),
            posted_on=v.get("posted_on"),
            kind_hint=v.get("kind") or None,
            description=v["description"],
            merchant_name=v["merchant"],
            category_id=v.get("category"),
            provider_ref=v["provider_ref"],
        )
        tx = Transaction.objects.select_related("merchant").get(pk=tx.pk)
        return Response(s.TransactionSerializer(tx).data, status=status.HTTP_201_CREATED)


class TransactionDetailView(OwnerScopedQuerysetMixin, GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.TransactionSerializer
    queryset = Transaction.objects.select_related("merchant")
    permission_classes = [IsAuthenticated, IsObjectOwner]
    pagination_class = None

    def get_queryset(self) -> Any:
        return super().get_queryset().filter(deleted_at__isnull=True)

    @extend_schema(
        operation_id="finance_transactions_retrieve",
        tags=[TAG],
        responses={200: s.TransactionSerializer, 404: ErrorEnvelopeSerializer},
    )
    def get(self, request: Request, pk: uuid.UUID) -> Response:
        return Response(s.TransactionSerializer(self.get_object()).data)

    @extend_schema(
        operation_id="finance_transactions_update",
        tags=[TAG],
        request=s.TransactionUpdateSerializer,
        responses={200: s.TransactionSerializer, 404: ErrorEnvelopeSerializer},
    )
    def patch(self, request: Request, pk: uuid.UUID) -> Response:
        tx = self.get_object()
        data = s.TransactionUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        kwargs: dict[str, Any] = {
            "description": v.get("description"),
            "merchant_name": v.get("merchant"),
            "verification": v.get("verification"),
        }
        if "category" in v:
            kwargs["category_id"] = v["category"]
        tx = tx_service.update_transaction(_user(request), tx, **kwargs)
        tx = Transaction.objects.select_related("merchant").get(pk=tx.pk)
        return Response(s.TransactionSerializer(tx).data)

    @extend_schema(
        operation_id="finance_transactions_delete",
        tags=[TAG],
        responses={204: None, 404: ErrorEnvelopeSerializer},
    )
    def delete(self, request: Request, pk: uuid.UUID) -> Response:
        tx_service.delete_transaction(_user(request), self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)


class ImportListCreateView(OwnerScopedQuerysetMixin, ListAPIView):  # type: ignore[type-arg]
    serializer_class = s.ImportBatchSerializer
    queryset = ImportBatch.objects.all()

    def get_queryset(self) -> Any:
        return super().get_queryset().order_by("-created_at", "-id")

    @extend_schema(operation_id="finance_imports_list", tags=[TAG])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="finance_imports_create",
        tags=[TAG],
        parameters=[IDEMPOTENCY_PARAM],
        request={"multipart/form-data": s.ImportUploadSerializer},
        responses={
            201: s.ImportBatchSerializer,
            400: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
        description="Upload a CSV. Duplicates are skipped, never double counted. With "
        "policy=atomic any rejected row fails the whole batch (status 201, status=failed, "
        "nothing stored); with policy=partial valid rows are stored and rejected rows are "
        "listed in the report.",
    )
    def post(self, request: Request) -> Response:
        return execute_idempotent(
            request, scope="finance.import", handler=lambda: self._handle(request)
        )

    def _handle(self, request: Request) -> Response:
        user = _user(request)
        data = s.ImportUploadSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        account = FinancialAccount.objects.for_owner(user).filter(pk=v["account"]).first()
        if account is None:
            raise serializers.ValidationError({"account": ["Unknown id."]})
        upload = v["file"]
        if upload.size > import_service.MAX_UPLOAD_BYTES:
            raise ImportFileError("file_too_large", "The file is too large.")
        mapping = ColumnMapping(**v["column_map"]) if v.get("column_map") else ColumnMapping()
        batch = import_service.run_csv_import(
            user,
            import_service.ImportRequest(
                account=account,
                content=upload.read(),
                file_name=upload.name or "",
                date_format=v["date_format"],
                amount_mode=v["amount_mode"],
                policy=v["policy"],
                mapping=mapping,
            ),
        )
        return Response(s.ImportBatchSerializer(batch).data, status=status.HTTP_201_CREATED)


class ImportDetailView(OwnerScopedQuerysetMixin, GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.ImportBatchSerializer
    queryset = ImportBatch.objects.all()
    permission_classes = [IsAuthenticated, IsObjectOwner]
    pagination_class = None

    @extend_schema(
        operation_id="finance_imports_retrieve",
        tags=[TAG],
        responses={200: s.ImportBatchSerializer, 404: ErrorEnvelopeSerializer},
    )
    def get(self, request: Request, pk: uuid.UUID) -> Response:
        return Response(s.ImportBatchSerializer(self.get_object()).data)


class PolicyView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.PolicySerializer
    pagination_class = None

    @extend_schema(operation_id="finance_policy_retrieve", tags=[TAG])
    def get(self, request: Request) -> Response:
        return Response(s.PolicySerializer(taxonomy.get_policy(_user(request))).data)

    @extend_schema(
        operation_id="finance_policy_update",
        tags=[TAG],
        request=s.PolicyUpdateSerializer,
        responses={200: s.PolicySerializer},
    )
    def put(self, request: Request) -> Response:
        data = s.PolicyUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        policy = taxonomy.set_policy(
            _user(request),
            treat_transfers_as_spend=data.validated_data["treat_transfers_as_spend"],
        )
        return Response(s.PolicySerializer(policy).data)


class MonthlyReportView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = serializers.Serializer
    pagination_class = None

    @extend_schema(
        operation_id="finance_reports_monthly",
        tags=[TAG],
        parameters=[
            OpenApiParameter("month", OpenApiTypes.STR, required=True, description="YYYY-MM"),
            OpenApiParameter("currency", OpenApiTypes.STR, description="Defaults to the user's."),
        ],
        responses={200: OpenApiTypes.OBJECT, 400: ErrorEnvelopeSerializer},
    )
    def get(self, request: Request) -> Response:
        month = request.query_params.get("month", "")
        currency = (request.query_params.get("currency") or "").upper() or None
        try:
            report = reporting.monthly_report(_user(request), month=month, currency=currency)
        except InvalidMonthError as exc:
            raise serializers.ValidationError({"month": [str(exc)]}) from exc
        return Response(report)


class BudgetListCreateView(OwnerScopedQuerysetMixin, ListAPIView):  # type: ignore[type-arg]
    serializer_class = s.BudgetSerializer
    queryset = Budget.objects.all()

    def get_queryset(self) -> Any:
        return super().get_queryset().order_by("created_at", "id")

    @extend_schema(operation_id="finance_budgets_list", tags=[TAG])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="finance_budgets_create",
        tags=[TAG],
        request=s.BudgetCreateSerializer,
        responses={201: s.BudgetSerializer, 409: ErrorEnvelopeSerializer},
        description="A monthly limit for one category (and its sub-categories), or for all "
        "spending when `category` is null. One budget per category.",
    )
    def post(self, request: Request) -> Response:
        data = s.BudgetCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        budget = budget_service.create_budget(
            _user(request),
            category_id=v["category"],
            limit_minor=v["limit_minor"],
            currency=v.get("currency"),
        )
        return Response(s.BudgetSerializer(budget).data, status=status.HTTP_201_CREATED)


class BudgetDetailView(OwnerScopedQuerysetMixin, GenericAPIView):  # type: ignore[type-arg]
    serializer_class = s.BudgetSerializer
    queryset = Budget.objects.all()
    permission_classes = [IsAuthenticated, IsObjectOwner]
    pagination_class = None

    @extend_schema(
        operation_id="finance_budgets_update",
        tags=[TAG],
        request=s.BudgetUpdateSerializer,
        responses={200: s.BudgetSerializer, 404: ErrorEnvelopeSerializer},
    )
    def patch(self, request: Request, pk: uuid.UUID) -> Response:
        data = s.BudgetUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        budget = budget_service.update_budget(
            _user(request), self.get_object(), limit_minor=data.validated_data["limit_minor"]
        )
        return Response(s.BudgetSerializer(budget).data)

    @extend_schema(
        operation_id="finance_budgets_delete",
        tags=[TAG],
        responses={204: None, 404: ErrorEnvelopeSerializer},
    )
    def delete(self, request: Request, pk: uuid.UUID) -> Response:
        budget_service.delete_budget(_user(request), self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)


class BudgetStatusView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = serializers.Serializer
    pagination_class = None

    @extend_schema(
        operation_id="finance_budgets_status",
        tags=[TAG],
        parameters=[OpenApiParameter("month", OpenApiTypes.STR, description="YYYY-MM")],
        responses={200: OpenApiTypes.OBJECT, 400: ErrorEnvelopeSerializer},
        description="Spent, remaining, share used and (from day 7 of the current month) a "
        "labelled pace projection for every budget.",
    )
    def get(self, request: Request) -> Response:
        owner = _user(request)
        today = records.owner_today(owner, timezone.now())
        raw = request.query_params.get("month") or today.strftime("%Y-%m")
        try:
            report = budget_service.status(owner, month=raw, today=today)
        except InvalidMonthError as exc:
            raise serializers.ValidationError({"month": [str(exc)]}) from exc
        from apps.advisor.presenters import budget_report_dict

        return Response(budget_report_dict(report, budget_service.labels(owner)))
