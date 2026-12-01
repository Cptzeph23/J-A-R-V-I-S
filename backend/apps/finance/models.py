"""Finance data model (docs/05-database-schema.md, Phase 3 subset).

Money is always an integer number of minor units plus an ISO 4217 code. Signs are fixed by
`TransactionKind`: inflows are positive, outflows negative, enforced by a database CHECK so
no code path can store a sign that contradicts the kind.

Income and expense records are not separate tables: they are transactions filtered by
`kind`, which avoids duplicated data and double counting.
"""

from __future__ import annotations

from typing import Any, ClassVar, Self

from django.db import models
from django.utils import timezone

from apps.accounts.models import validate_currency
from apps.common.models import OwnedManager, OwnedModel, OwnedQuerySet
from apps.common.money import Money


class AccountType(models.TextChoices):
    MPESA = "mpesa", "M-Pesa"
    BANK = "bank", "Bank"
    CASH = "cash", "Cash"
    CARD = "card", "Card"
    OTHER = "other", "Other"


class TransactionKind(models.TextChoices):
    INCOME = "income", "Income"
    EXPENSE = "expense", "Expense"
    TRANSFER_IN = "transfer_in", "Transfer in"
    TRANSFER_OUT = "transfer_out", "Transfer out"
    FEE = "fee", "Fee"
    REFUND = "refund", "Refund"


INFLOW_KINDS = (
    TransactionKind.INCOME.value,
    TransactionKind.TRANSFER_IN.value,
    TransactionKind.REFUND.value,
)
OUTFLOW_KINDS = (
    TransactionKind.EXPENSE.value,
    TransactionKind.TRANSFER_OUT.value,
    TransactionKind.FEE.value,
)


class CategorySource(models.TextChoices):
    NONE = "none", "Uncategorized"
    RULE = "rule", "Rule"
    MANUAL = "manual", "Manual"
    LLM_SUGGESTED = "llm_suggested", "LLM suggestion (unconfirmed)"


class Verification(models.TextChoices):
    VERIFIED = "verified", "Verified"
    UNVERIFIED = "unverified", "Unverified"


class FinancialAccount(OwnedModel):
    name = models.CharField(max_length=100)
    type = models.CharField(max_length=16, choices=AccountType.choices, default=AccountType.OTHER)
    currency = models.CharField(max_length=3, validators=[validate_currency])
    # Balance as REPORTED by the institution at a point in time. Never an estimate: any
    # computed balance is a different value and must be labelled as such.
    reported_balance_minor = models.BigIntegerField(null=True, blank=True)
    reported_balance_at = models.DateTimeField(null=True, blank=True)
    include_in_spend = models.BooleanField(default=True)

    class Meta:
        db_table = "financial_accounts"
        constraints = [
            models.UniqueConstraint(fields=["owner", "name"], name="fin_account_owner_name_uniq"),
            models.CheckConstraint(
                condition=(
                    models.Q(reported_balance_minor__isnull=True, reported_balance_at__isnull=True)
                    | models.Q(
                        reported_balance_minor__isnull=False, reported_balance_at__isnull=False
                    )
                ),
                name="fin_account_balance_pair",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.currency})"


class Category(OwnedModel):
    name = models.CharField(max_length=100)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children"
    )
    essential = models.BooleanField(default=False)

    class Meta:
        db_table = "finance_categories"
        verbose_name_plural = "categories"
        constraints = [
            models.UniqueConstraint(fields=["owner", "name"], name="fin_category_owner_name_uniq")
        ]

    def __str__(self) -> str:
        return self.name


class Merchant(OwnedModel):
    name = models.CharField(max_length=200)
    normalized_name = models.CharField(max_length=200)
    default_category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        db_table = "finance_merchants"
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "normalized_name"], name="fin_merchant_owner_norm_uniq"
            )
        ]

    def __str__(self) -> str:
        return self.name


class RuleMatchType(models.TextChoices):
    CONTAINS = "contains", "Contains"
    EXACT = "exact", "Exact"
    STARTS_WITH = "starts_with", "Starts with"


class CategoryRule(OwnedModel):
    """Deterministic categorization rule. Lowest priority number wins; no regular
    expressions on purpose (user-supplied patterns must not be able to cause ReDoS)."""

    match_type = models.CharField(max_length=16, choices=RuleMatchType.choices)
    pattern = models.CharField(max_length=200, help_text="Stored normalized (casefolded).")
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name="rules")
    priority = models.PositiveIntegerField(default=100)

    class Meta:
        db_table = "finance_category_rules"
        indexes = [models.Index(fields=["owner", "priority"], name="fin_rule_owner_prio_idx")]
        constraints = [
            # Two rules with the same condition but different categories are ambiguous.
            models.UniqueConstraint(
                fields=["owner", "match_type", "pattern"], name="fin_rule_owner_match_uniq"
            )
        ]


class AccountingPolicy(OwnedModel):
    """Explicit accounting choices. One row per owner, created lazily with safe defaults."""

    treat_transfers_as_spend = models.BooleanField(default=False)

    class Meta:
        db_table = "accounting_policies"
        verbose_name_plural = "accounting policies"
        constraints = [models.UniqueConstraint(fields=["owner"], name="fin_policy_one_per_owner")]


class ImportSource(models.TextChoices):
    CSV = "csv", "CSV"
    MANUAL = "manual", "Manual"


class ImportPolicy(models.TextChoices):
    ATOMIC = "atomic", "Atomic (any rejected row fails the batch)"
    PARTIAL = "partial", "Partial (import valid rows, report the rest)"


class ImportStatus(models.TextChoices):
    COMPLETED = "completed", "Completed"
    COMPLETED_WITH_REJECTIONS = "completed_with_rejections", "Completed with rejections"
    FAILED = "failed", "Failed (nothing imported)"


class ImportBatch(OwnedModel):
    account = models.ForeignKey(
        FinancialAccount, on_delete=models.CASCADE, related_name="import_batches"
    )
    source = models.CharField(max_length=16, choices=ImportSource.choices)
    policy = models.CharField(max_length=16, choices=ImportPolicy.choices)
    status = models.CharField(max_length=32, choices=ImportStatus.choices)
    file_name = models.CharField(max_length=255, blank=True, default="")
    file_sha256 = models.CharField(max_length=64, blank=True, default="")
    rows_total = models.PositiveIntegerField(default=0)
    rows_imported = models.PositiveIntegerField(default=0)
    rows_duplicate = models.PositiveIntegerField(default=0)
    rows_rejected = models.PositiveIntegerField(default=0)
    # {"rejections": [{"row": 3, "reason": "invalid_amount", "detail": "..."}],
    #  "rejections_truncated": bool, "rejection_reasons": {"invalid_amount": 2}}
    # Row contents are never stored; only row numbers, reason codes and short details.
    report = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "import_batches"
        indexes = [models.Index(fields=["owner", "-created_at"], name="fin_batch_owner_time_idx")]


class TransactionQuerySet(OwnedQuerySet["Transaction"]):
    def live(self) -> Self:
        return self.filter(deleted_at__isnull=True)


class TransactionManager(OwnedManager["Transaction"]):
    def get_queryset(self) -> TransactionQuerySet:
        return TransactionQuerySet(self.model, using=self._db)

    def live_for_owner(self, owner: Any) -> TransactionQuerySet:
        return self.get_queryset().for_owner(owner).live()


class Transaction(OwnedModel):
    account = models.ForeignKey(
        FinancialAccount, on_delete=models.CASCADE, related_name="transactions"
    )
    batch = models.ForeignKey(
        ImportBatch, null=True, blank=True, on_delete=models.SET_NULL, related_name="transactions"
    )
    # UTC instant. `posted_on` is the local calendar date in the owner's timezone at write
    # time, so monthly and daily totals never shift if the owner later changes timezone.
    posted_at = models.DateTimeField()
    posted_on = models.DateField()
    # False when the source only gave a date (posted_at is then local midnight): such rows
    # are excluded from any by-hour analysis instead of pretending to know the time.
    has_time = models.BooleanField(default=True)
    amount_minor = models.BigIntegerField()
    currency = models.CharField(max_length=3, validators=[validate_currency])
    kind = models.CharField(max_length=16, choices=TransactionKind.choices)
    description = models.CharField(max_length=500, blank=True, default="")
    merchant = models.ForeignKey(
        Merchant, null=True, blank=True, on_delete=models.SET_NULL, related_name="transactions"
    )
    category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.SET_NULL, related_name="transactions"
    )
    category_source = models.CharField(
        max_length=16, choices=CategorySource.choices, default=CategorySource.NONE
    )
    provider_ref = models.CharField(max_length=64, blank=True, default="")
    fingerprint = models.CharField(max_length=64)
    verification = models.CharField(
        max_length=16, choices=Verification.choices, default=Verification.VERIFIED
    )
    counterparty_account = models.ForeignKey(
        FinancialAccount, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    deleted_at = models.DateTimeField(null=True, blank=True)

    objects: ClassVar[TransactionManager] = TransactionManager()

    class Meta:
        db_table = "transactions"
        indexes = [
            models.Index(fields=["owner", "-posted_at"], name="tx_owner_posted_idx"),
            models.Index(fields=["owner", "posted_on"], name="tx_owner_on_idx"),
            models.Index(fields=["owner", "merchant", "posted_on"], name="tx_owner_merch_idx"),
            models.Index(fields=["owner", "category", "posted_on"], name="tx_owner_cat_idx"),
            models.Index(fields=["owner", "kind", "posted_on"], name="tx_owner_kind_idx"),
        ]
        constraints = [
            # Re-importing a file can never double count: one LIVE row per fingerprint.
            models.UniqueConstraint(
                fields=["owner", "account", "fingerprint"],
                condition=models.Q(deleted_at__isnull=True),
                name="tx_unique_live_fingerprint",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(kind__in=INFLOW_KINDS, amount_minor__gt=0)
                    | models.Q(kind__in=OUTFLOW_KINDS, amount_minor__lt=0)
                ),
                name="tx_sign_matches_kind",
            ),
        ]

    @property
    def money(self) -> Money:
        return Money(self.amount_minor, self.currency)

    def soft_delete(self) -> None:
        self.deleted_at = timezone.now()
        self.save(update_fields=["deleted_at", "updated_at"])

    def __str__(self) -> str:
        return f"{self.posted_on} {self.money.format()} {self.description[:30]}"


class Budget(OwnedModel):
    """A monthly spending limit: for one category (and its sub-categories), or overall.

    `category` is null for the overall budget. At most one active budget per category, and
    one overall, per owner. Deleting a category removes its budget with it.
    """

    category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.CASCADE, related_name="budgets"
    )
    limit_minor = models.BigIntegerField()
    currency = models.CharField(max_length=3, validators=[validate_currency])

    class Meta:
        db_table = "budgets"
        constraints = [
            models.CheckConstraint(condition=models.Q(limit_minor__gt=0), name="budget_limit_pos"),
            models.UniqueConstraint(
                fields=["owner", "category"],
                condition=models.Q(category__isnull=False),
                name="budget_one_per_category",
            ),
            models.UniqueConstraint(
                fields=["owner"],
                condition=models.Q(category__isnull=True),
                name="budget_one_overall",
            ),
        ]

    @property
    def limit(self) -> Money:
        return Money(self.limit_minor, self.currency)
