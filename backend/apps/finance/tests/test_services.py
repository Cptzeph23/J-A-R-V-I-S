"""Service-level tests: behaviour that is awkward or impossible to reach through HTTP."""

from __future__ import annotations

import threading
from datetime import date

import pytest
from django.db import connection
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User
from apps.finance.errors import ImportFileError
from apps.finance.importers.csv_importer import ColumnMapping
from apps.finance.models import CategoryRule, ImportBatch, Merchant, Transaction
from apps.finance.services import imports as import_service
from apps.finance.services import reporting, taxonomy
from apps.finance.services import transactions as tx_service
from tests.factories import (
    CategoryFactory,
    FinancialAccountFactory,
    TransactionFactory,
    UserFactory,
)

TODAY = date(2026, 10, 27)
CSV = (
    "date,description,amount,reference\n"
    "2026-10-01,Salary,150000,R1\n"
    "2026-10-02,Groceries,-2500.50,R2\n"
    "2026-10-03,Fuel,-4000,R3\n"
)


def _request(account, content: str = CSV, **kwargs) -> import_service.ImportRequest:
    defaults = {
        "account": account,
        "content": content.encode(),
        "file_name": "s.csv",
        "date_format": "%Y-%m-%d",
        "amount_mode": "signed",
        "policy": "partial",
        "mapping": ColumnMapping(),
    }
    defaults.update(kwargs)
    return import_service.ImportRequest(**defaults)


@pytest.mark.django_db
class TestImportService:
    def test_reimport_after_soft_delete_restores_the_row_once(self, owner_a: User):
        account = FinancialAccountFactory(owner=owner_a)
        import_service.run_csv_import(owner_a, _request(account), today=TODAY)
        victim = Transaction.objects.get(provider_ref="R2")
        tx_service.delete_transaction(owner_a, victim)
        assert Transaction.objects.live_for_owner(owner_a).count() == 2

        batch = import_service.run_csv_import(owner_a, _request(account), today=TODAY)
        assert (batch.rows_imported, batch.rows_duplicate) == (1, 2)
        assert Transaction.objects.live_for_owner(owner_a).count() == 3

    def test_rows_without_a_reference_that_are_identical_collapse(self, owner_a: User):
        """Documented limitation (docs/schema notes): with no provider reference two truly
        identical rows in one file cannot be told apart from a re-sent row, so they count
        as one. Users who need both enter the second manually."""
        text = "date,description,amount\n2026-10-01,Coffee,-300\n2026-10-01,Coffee,-300\n"
        account = FinancialAccountFactory(owner=owner_a)
        batch = import_service.run_csv_import(owner_a, _request(account, text), today=TODAY)
        assert (batch.rows_imported, batch.rows_duplicate) == (1, 1)

    def test_same_row_in_two_accounts_is_not_a_duplicate(self, owner_a: User):
        one = FinancialAccountFactory(owner=owner_a, name="One")
        two = FinancialAccountFactory(owner=owner_a, name="Two")
        import_service.run_csv_import(owner_a, _request(one), today=TODAY)
        batch = import_service.run_csv_import(owner_a, _request(two), today=TODAY)
        assert batch.rows_imported == 3

    def test_same_row_for_two_owners_is_not_a_duplicate(self, owner_a: User, owner_b: User):
        import_service.run_csv_import(
            owner_a, _request(FinancialAccountFactory(owner=owner_a)), today=TODAY
        )
        batch = import_service.run_csv_import(
            owner_b, _request(FinancialAccountFactory(owner=owner_b)), today=TODAY
        )
        assert batch.rows_imported == 3

    def test_atomic_failure_leaves_no_merchants_behind(self, owner_a: User):
        text = "date,description,amount,merchant\n2026-10-01,A,-5,Acme\n2026-10-02,B,oops,Beta\n"
        account = FinancialAccountFactory(owner=owner_a)
        batch = import_service.run_csv_import(
            owner_a, _request(account, text, policy="atomic"), today=TODAY
        )
        assert batch.status == "failed"
        assert Merchant.objects.count() == 0
        assert Transaction.objects.count() == 0

    def test_unusable_file_records_no_batch(self, owner_a: User):
        account = FinancialAccountFactory(owner=owner_a)
        with pytest.raises(ImportFileError):
            import_service.run_csv_import(owner_a, _request(account, ""), today=TODAY)
        assert ImportBatch.objects.count() == 0

    def test_unlisted_date_format_is_refused(self, owner_a: User):
        account = FinancialAccountFactory(owner=owner_a)
        with pytest.raises(ImportFileError):
            import_service.run_csv_import(
                owner_a, _request(account, date_format="%A %d"), today=TODAY
            )

    def test_rejections_are_capped_but_counted(self, owner_a: User):
        rows = "".join(f"2026-10-01,Row {i},bad\n" for i in range(250))
        account = FinancialAccountFactory(owner=owner_a)
        batch = import_service.run_csv_import(
            owner_a, _request(account, "date,description,amount\n" + rows), today=TODAY
        )
        assert batch.rows_rejected == 250
        assert len(batch.report["rejections"]) == import_service.MAX_REPORTED_REJECTIONS
        assert batch.report["rejections_truncated"] is True
        assert batch.report["rejection_reasons"] == {"invalid_amount": 250}

    def test_rule_priority_decides_the_category(self, owner_a: User):
        broad = CategoryFactory(owner=owner_a, name="Transport")
        narrow = CategoryFactory(owner=owner_a, name="Fuel")
        taxonomy.create_rule(
            owner_a, match_type="contains", pattern="shell", category_id=broad.pk, priority=200
        )
        taxonomy.create_rule(
            owner_a, match_type="starts_with", pattern="shell", category_id=narrow.pk, priority=10
        )
        text = "date,description,amount\n2026-10-01,SHELL Westlands,-100\n"
        account = FinancialAccountFactory(owner=owner_a)
        import_service.run_csv_import(owner_a, _request(account, text), today=TODAY)
        assert Transaction.objects.get().category_id == narrow.pk


@pytest.mark.django_db(transaction=True)
def test_concurrent_imports_of_one_file_store_each_row_once(owner_a: User):
    """Two workers importing the same statement at the same moment must not double count:
    the partial unique index is the final arbiter."""
    account = FinancialAccountFactory(owner=owner_a)
    barrier = threading.Barrier(2)
    results: list[ImportBatch] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            results.append(import_service.run_csv_import(owner_a, _request(account), today=TODAY))
        except BaseException as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, errors
    assert Transaction.objects.live_for_owner(owner_a).count() == 3
    assert sum(b.rows_imported for b in results) == 3
    assert sum(b.rows_duplicate for b in results) == 3


@pytest.mark.django_db
class TestTransactionService:
    def test_merchant_names_match_across_spacing_and_case(self, owner_a: User):
        account = FinancialAccountFactory(owner=owner_a)
        from apps.common.money import Money

        for name in ("Quick  Mart", "quick mart", "QUICK MART"):
            tx_service.create_transaction(
                owner_a,
                account_id=account.pk,
                amount=Money(-100, "KES"),
                posted_on=date(2026, 10, 1),
                merchant_name=name,
            )
        assert Merchant.objects.count() == 1
        assert {t.merchant_id for t in Transaction.objects.all()} == {Merchant.objects.get().pk}

    def test_update_merchant_reuses_the_normalized_record(self, owner_a: User):
        tx = TransactionFactory(owner=owner_a)
        tx_service.update_transaction(owner_a, tx, merchant_name="Java  House")
        tx_service.update_transaction(owner_a, tx, merchant_name="java house")
        assert Merchant.objects.count() == 1
        tx_service.update_transaction(owner_a, tx, merchant_name="")
        tx.refresh_from_db()
        assert tx.merchant is None

    def test_update_with_no_changes_writes_no_audit_entry(self, owner_a: User):
        from apps.audit.models import AuditEntry

        tx = TransactionFactory(owner=owner_a)
        tx_service.update_transaction(owner_a, tx)
        assert not AuditEntry.objects.filter(action="finance.transaction_updated").exists()

    def test_invalid_verification_is_rejected(self, owner_a: User):
        tx = TransactionFactory(owner=owner_a)
        with pytest.raises(ValidationError):
            tx_service.update_transaction(owner_a, tx, verification="bogus")

    def test_delete_is_idempotent_and_audited_once(self, owner_a: User):
        from apps.audit.models import AuditEntry

        tx = TransactionFactory(owner=owner_a)
        tx_service.delete_transaction(owner_a, tx)
        tx_service.delete_transaction(owner_a, tx)
        assert AuditEntry.objects.filter(action="finance.transaction_deleted").count() == 1

    def test_posted_on_uses_local_midnight_in_the_owner_timezone(self):
        owner = UserFactory(timezone="America/New_York")
        instant, local, has_time = tx_service.resolve_moment(
            owner, posted_at=None, posted_on=date(2026, 3, 8)
        )
        assert (local, has_time) == (date(2026, 3, 8), False)
        assert instant.isoformat() == "2026-03-08T05:00:00+00:00"


@pytest.mark.django_db
class TestMonthlyReportService:
    def test_deleted_rows_are_not_counted(self, owner_a: User):
        account = FinancialAccountFactory(owner=owner_a)
        keep = TransactionFactory(owner=owner_a, account=account, posted_on=date(2026, 10, 5))
        gone = TransactionFactory(owner=owner_a, account=account, posted_on=date(2026, 10, 6))
        tx_service.delete_transaction(owner_a, gone)
        report = reporting.monthly_report(owner_a, month="2026-10")
        assert report["included_count"] == 1
        assert report["totals"]["expenses"]["amount_minor"] == -keep.amount_minor

    def test_month_boundaries_are_inclusive_and_exact(self, owner_a: User):
        account = FinancialAccountFactory(owner=owner_a)
        for day in (date(2026, 9, 30), date(2026, 10, 1), date(2026, 10, 31), date(2026, 11, 1)):
            TransactionFactory(owner=owner_a, account=account, posted_on=day)
        assert reporting.monthly_report(owner_a, month="2026-10")["included_count"] == 2

    def test_other_currency_is_excluded_with_a_warning(self, owner_a: User):
        kes = FinancialAccountFactory(owner=owner_a, name="KES", currency="KES")
        usd = FinancialAccountFactory(owner=owner_a, name="USD", currency="USD")
        TransactionFactory(owner=owner_a, account=kes, posted_on=date(2026, 10, 5))
        TransactionFactory(owner=owner_a, account=usd, currency="USD", posted_on=date(2026, 10, 5))
        report = reporting.monthly_report(owner_a, month="2026-10")
        assert report["included_count"] == 1
        assert "CURRENCY_EXCLUDED" in {w["code"] for w in report["warnings"]}

    def test_rules_deleted_after_import_do_not_change_stored_categories(self, owner_a: User):
        """Categorization is applied at import time and stored; deleting the rule later
        does not silently re-categorize history."""
        category = CategoryFactory(owner=owner_a)
        rule = taxonomy.create_rule(
            owner_a, match_type="contains", pattern="fuel", category_id=category.pk
        )
        account = FinancialAccountFactory(owner=owner_a)
        import_service.run_csv_import(owner_a, _request(account), today=TODAY)
        assert Transaction.objects.get(provider_ref="R3").category_id == category.pk
        taxonomy.delete_rule(rule)
        assert not CategoryRule.objects.exists()
        assert Transaction.objects.get(provider_ref="R3").category_id == category.pk


@pytest.mark.django_db
class TestAccountService:
    def _with_balance(self, owner: User):
        from datetime import UTC, datetime

        from apps.common.money import Money
        from apps.finance.services import accounts

        account = accounts.create_account(
            owner,
            name="Main",
            account_type="bank",
            currency="KES",
            reported_balance=Money(5000, "KES"),
            reported_balance_at=datetime(2026, 10, 1, tzinfo=UTC),
        )
        return account, accounts

    def test_updating_only_the_amount_keeps_the_existing_date(self, owner_a: User):
        from apps.common.money import Money

        account, accounts = self._with_balance(owner_a)
        accounts.update_account(account, reported_balance=Money(9000, "KES"))
        account.refresh_from_db()
        assert account.reported_balance_minor == 9000
        assert account.reported_balance_at is not None

    def test_updating_only_the_date_keeps_the_existing_amount(self, owner_a: User):
        from datetime import UTC, datetime

        account, accounts = self._with_balance(owner_a)
        accounts.update_account(account, reported_balance_at=datetime(2026, 10, 20, tzinfo=UTC))
        account.refresh_from_db()
        assert account.reported_balance_minor == 5000
        assert account.reported_balance_at.day == 20

    def test_clearing_only_the_amount_is_rejected(self, owner_a: User):
        account, accounts = self._with_balance(owner_a)
        with pytest.raises(ValidationError):
            accounts.update_account(account, reported_balance=None)
        account.refresh_from_db()
        assert account.reported_balance_minor == 5000

    def test_a_noop_update_writes_no_audit_entry(self, owner_a: User):
        from apps.audit.models import AuditEntry

        account, accounts = self._with_balance(owner_a)
        before = AuditEntry.objects.filter(action="finance.account_updated").count()
        accounts.update_account(account)
        assert AuditEntry.objects.filter(action="finance.account_updated").count() == before

    def test_renaming_onto_an_existing_name_conflicts(self, owner_a: User):
        from apps.common.errors import ConflictError

        account, accounts = self._with_balance(owner_a)
        other = FinancialAccountFactory(owner=owner_a, name="Other")
        with pytest.raises(ConflictError):
            accounts.update_account(other, name=account.name)
