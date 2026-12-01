"""HTTP contract tests for /api/v1/finance/."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts.models import User
from apps.audit.models import AuditEntry
from apps.finance.models import ImportBatch, Transaction
from tests.auth_fixtures import AuthedClient
from tests.factories import (
    CategoryFactory,
    FinancialAccountFactory,
    TransactionFactory,
)

BASE = "/api/v1/finance"
pytestmark = pytest.mark.django_db

CSV_OK = (
    "date,description,amount,reference\n"
    "2026-10-01,Salary October,150000.00,REF-1\n"
    "2026-10-02,Naivas groceries,-2500.50,REF-2\n"
    "2026-10-03,Shell fuel,-4000,REF-3\n"
)


def _csv(text: str, name: str = "statement.csv") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, text.encode(), content_type="text/csv")


def _import(
    client: AuthedClient,
    account_id: Any,
    text: str,
    *,
    key: str = "import-key-0001",
    **fields: Any,
):
    return client.post(
        f"{BASE}/imports",
        data={"account": str(account_id), "file": _csv(text), **fields},
        format="multipart",
        HTTP_IDEMPOTENCY_KEY=key,
    )


_KEYS = iter(range(1, 10_000))


def _create_tx(client: AuthedClient, payload: dict[str, Any], key: str | None = None):
    """POST a manual transaction with a fresh Idempotency-Key unless one is given."""
    return client.post(
        f"{BASE}/transactions",
        payload,
        format="json",
        HTTP_IDEMPOTENCY_KEY=key or f"auto-key-{next(_KEYS):06d}",
    )


def _account(owner: User, **kwargs: Any):
    return FinancialAccountFactory(owner=owner, **kwargs)


# --------------------------------------------------------------------------- accounts


class TestAccounts:
    def test_requires_authentication(self, api_client):
        assert api_client.get(f"{BASE}/accounts").status_code == 401

    def test_create_and_list(self, client_a: AuthedClient):
        response = client_a.post(
            f"{BASE}/accounts",
            {"name": "KCB Current", "type": "bank", "currency": "kes"},
            format="json",
        )
        assert response.status_code == 201
        body = response.json()
        assert body["currency"] == "KES"
        assert body["reported_balance"] is None
        listing = client_a.get(f"{BASE}/accounts").json()
        assert [a["name"] for a in listing["results"]] == ["KCB Current"]
        assert AuditEntry.objects.filter(action="finance.account_created").count() == 1

    def test_duplicate_name_conflicts(self, client_a: AuthedClient):
        payload = {"name": "Wallet", "type": "cash", "currency": "KES"}
        assert client_a.post(f"{BASE}/accounts", payload, format="json").status_code == 201
        response = client_a.post(f"{BASE}/accounts", payload, format="json")
        assert response.status_code == 409

    def test_same_name_is_allowed_for_different_owners(
        self, client_a: AuthedClient, client_b: AuthedClient
    ):
        payload = {"name": "Wallet", "type": "cash", "currency": "KES"}
        assert client_a.post(f"{BASE}/accounts", payload, format="json").status_code == 201
        assert client_b.post(f"{BASE}/accounts", payload, format="json").status_code == 201

    def test_unsupported_currency_rejected(self, client_a: AuthedClient):
        response = client_a.post(
            f"{BASE}/accounts", {"name": "X", "currency": "ZZZ"}, format="json"
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "validation_error"

    def test_list_only_shows_own_accounts(
        self, client_a: AuthedClient, client_b: AuthedClient, owner_b: User
    ):
        _account(owner_b, name="B only")
        assert client_a.get(f"{BASE}/accounts").json()["results"] == []

    def test_reported_balance_must_match_currency_and_come_with_a_date(
        self, client_a: AuthedClient
    ):
        base = {"name": "Sacco", "type": "savings", "currency": "KES"}
        wrong_currency = client_a.post(
            f"{BASE}/accounts",
            {
                **base,
                "reported_balance": {"amount_minor": 100, "currency": "USD"},
                "reported_balance_at": "2026-10-01T00:00:00Z",
            },
            format="json",
        )
        assert wrong_currency.status_code == 400
        no_date = client_a.post(
            f"{BASE}/accounts",
            {**base, "reported_balance": {"amount_minor": 100, "currency": "KES"}},
            format="json",
        )
        assert no_date.status_code == 400

    def test_patch_changes_name_but_never_currency(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a, name="Old", currency="KES")
        response = client_a.patch(
            f"{BASE}/accounts/{account.pk}", {"name": "New", "currency": "USD"}, format="json"
        )
        assert response.status_code == 200
        body = response.json()
        assert body["name"] == "New"
        assert body["currency"] == "KES"

    def test_patch_balance_roundtrip(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        response = client_a.patch(
            f"{BASE}/accounts/{account.pk}",
            {
                "reported_balance": {"amount_minor": 123456, "currency": "KES"},
                "reported_balance_at": "2026-10-20T08:00:00Z",
            },
            format="json",
        )
        assert response.status_code == 200
        assert response.json()["reported_balance"] == {"amount_minor": 123456, "currency": "KES"}
        cleared = client_a.patch(
            f"{BASE}/accounts/{account.pk}",
            {"reported_balance": None, "reported_balance_at": None},
            format="json",
        )
        assert cleared.json()["reported_balance"] is None


# ------------------------------------------------------------------ categories & rules


class TestCategoriesAndRules:
    def test_create_with_parent(self, client_a: AuthedClient):
        parent = client_a.post(f"{BASE}/categories", {"name": "Food"}, format="json").json()
        child = client_a.post(
            f"{BASE}/categories", {"name": "Groceries", "parent": parent["id"]}, format="json"
        )
        assert child.status_code == 201
        assert child.json()["parent"] == parent["id"]

    def test_foreign_parent_is_rejected_without_leaking_existence(
        self, client_a: AuthedClient, owner_b: User
    ):
        foreign = CategoryFactory(owner=owner_b)
        response = client_a.post(
            f"{BASE}/categories", {"name": "X", "parent": str(foreign.pk)}, format="json"
        )
        assert response.status_code == 400
        assert response.json()["error"]["details"] == {"parent": ["Unknown id."]}

    def test_a_category_cannot_become_its_own_ancestor(self, client_a: AuthedClient):
        a = client_a.post(f"{BASE}/categories", {"name": "A"}, format="json").json()
        b = client_a.post(
            f"{BASE}/categories", {"name": "B", "parent": a["id"]}, format="json"
        ).json()
        response = client_a.patch(
            f"{BASE}/categories/{a['id']}", {"parent": b["id"]}, format="json"
        )
        assert response.status_code == 400
        itself = client_a.patch(f"{BASE}/categories/{a['id']}", {"parent": a["id"]}, format="json")
        assert itself.status_code == 400

    def test_parent_can_be_cleared(self, client_a: AuthedClient):
        a = client_a.post(f"{BASE}/categories", {"name": "A"}, format="json").json()
        b = client_a.post(
            f"{BASE}/categories", {"name": "B", "parent": a["id"]}, format="json"
        ).json()
        response = client_a.patch(f"{BASE}/categories/{b['id']}", {"parent": None}, format="json")
        assert response.status_code == 200
        assert response.json()["parent"] is None

    def test_duplicate_category_name_conflicts(self, client_a: AuthedClient):
        assert (
            client_a.post(f"{BASE}/categories", {"name": "Fun"}, format="json").status_code == 201
        )
        assert (
            client_a.post(f"{BASE}/categories", {"name": "Fun"}, format="json").status_code == 409
        )

    def test_rule_lifecycle_and_normalization(self, client_a: AuthedClient, owner_a: User):
        category = CategoryFactory(owner=owner_a)
        created = client_a.post(
            f"{BASE}/category-rules",
            {"match_type": "contains", "pattern": "  SHELL   Fuel ", "category": str(category.pk)},
            format="json",
        )
        assert created.status_code == 201
        assert created.json()["pattern"] == "shell fuel"
        again = client_a.post(
            f"{BASE}/category-rules",
            {"match_type": "contains", "pattern": "shell fuel", "category": str(category.pk)},
            format="json",
        )
        assert again.status_code == 409
        rule_id = created.json()["id"]
        assert client_a.delete(f"{BASE}/category-rules/{rule_id}").status_code == 204
        assert client_a.get(f"{BASE}/category-rules").json()["results"] == []

    def test_rule_with_foreign_category_is_rejected(self, client_a: AuthedClient, owner_b: User):
        foreign = CategoryFactory(owner=owner_b)
        response = client_a.post(
            f"{BASE}/category-rules",
            {"match_type": "exact", "pattern": "x", "category": str(foreign.pk)},
            format="json",
        )
        assert response.status_code == 400

    def test_blank_pattern_rejected(self, client_a: AuthedClient, owner_a: User):
        category = CategoryFactory(owner=owner_a)
        response = client_a.post(
            f"{BASE}/category-rules",
            {"match_type": "contains", "pattern": "   ", "category": str(category.pk)},
            format="json",
        )
        assert response.status_code == 400


# ------------------------------------------------------------------------ transactions


def _tx_payload(account: Any, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "account": str(account.pk),
        "amount": {"amount_minor": -250050, "currency": "KES"},
        "posted_on": "2026-10-10",
        "description": "Naivas groceries",
        "merchant": "Naivas",
    }
    payload.update(overrides)
    return payload


class TestTransactions:
    def test_manual_expense_is_created_with_signed_amount_and_kind(
        self, client_a: AuthedClient, owner_a: User
    ):
        account = _account(owner_a)
        response = _create_tx(client_a, _tx_payload(account))
        assert response.status_code == 201
        body = response.json()
        assert body["amount"] == {"amount_minor": -250050, "currency": "KES"}
        assert body["kind"] == "expense"
        assert body["merchant"] == "Naivas"
        assert body["has_time"] is False
        assert body["posted_on"] == "2026-10-10"
        assert body["verification"] == "verified"

    def test_posted_at_uses_the_owner_timezone_for_the_calendar_date(
        self, client_a: AuthedClient, owner_a: User
    ):
        # Owner timezone is Africa/Nairobi (UTC+3): 22:30Z on the 9th is 01:30 on the 10th.
        account = _account(owner_a)
        payload = _tx_payload(account, posted_at="2026-10-09T22:30:00Z")
        del payload["posted_on"]
        body = _create_tx(client_a, payload).json()
        assert body["posted_on"] == "2026-10-10"
        assert body["has_time"] is True

    @pytest.mark.parametrize(
        "overrides",
        [
            {"posted_at": "2026-10-09T22:30:00Z"},  # both supplied
            {"posted_on": None},  # neither
            {"posted_on": "2999-01-01"},  # far future
            {"amount": {"amount_minor": 0, "currency": "KES"}},
            {"amount": {"amount_minor": -100, "currency": "USD"}},  # not the account currency
            {"amount": {"amount_minor": 100, "currency": "KES"}, "kind": "expense"},
            {"amount": {"amount_minor": -100, "currency": "KES"}, "kind": "income"},
            {"kind": "bogus"},
            {"amount": {"amount_minor": "12.5", "currency": "KES"}},
            {"description": "x" * 501},
        ],
        ids=[
            "both_dates",
            "no_date",
            "future",
            "zero",
            "currency",
            "sign_expense_positive",
            "sign_income_negative",
            "bad_kind",
            "non_integer",
            "long_description",
        ],
    )
    def test_invalid_payloads_are_rejected(
        self, client_a: AuthedClient, owner_a: User, overrides: dict[str, Any]
    ):
        account = _account(owner_a)
        payload = _tx_payload(account, **overrides)
        if payload.get("posted_on") is None:
            payload.pop("posted_on")
        response = _create_tx(client_a, payload)
        assert response.status_code == 400, response.json()
        assert Transaction.objects.count() == 0

    def test_naive_posted_at_is_rejected(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        payload = _tx_payload(account, posted_at="2026-10-09T22:30:00")
        del payload["posted_on"]
        response = _create_tx(client_a, payload)
        assert response.status_code == 400

    def test_foreign_account_is_rejected(self, client_a: AuthedClient, owner_b: User):
        foreign = _account(owner_b)
        response = _create_tx(client_a, _tx_payload(foreign))
        assert response.status_code == 400
        assert response.json()["error"]["details"] == {"account": ["Unknown id."]}

    def test_foreign_category_is_rejected(
        self, client_a: AuthedClient, owner_a: User, owner_b: User
    ):
        account = _account(owner_a)
        foreign = CategoryFactory(owner=owner_b)
        response = _create_tx(client_a, _tx_payload(account, category=str(foreign.pk)))
        assert response.status_code == 400

    def test_identical_manual_entries_are_both_kept(self, client_a: AuthedClient, owner_a: User):
        """Two real identical purchases (two coffees) must not be collapsed."""
        account = _account(owner_a)
        payload = _tx_payload(account)
        assert _create_tx(client_a, payload).status_code == 201
        assert _create_tx(client_a, payload).status_code == 201
        assert Transaction.objects.count() == 2

    def test_manual_create_requires_an_idempotency_key(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        response = client_a.post(f"{BASE}/transactions", _tx_payload(account), format="json")
        assert response.status_code == 400
        assert Transaction.objects.count() == 0

    def test_retry_with_the_same_key_creates_one_row(self, client_a: AuthedClient, owner_a: User):
        """A client that lost the response and retries must not record the purchase twice."""
        account = _account(owner_a)
        payload = _tx_payload(account)
        first = _create_tx(client_a, payload, key="retry-key-00001")
        again = _create_tx(client_a, payload, key="retry-key-00001")
        assert first.status_code == again.status_code == 201
        assert again["Idempotent-Replay"] == "true"
        assert again.json() == first.json()
        assert Transaction.objects.count() == 1

    def test_reusing_a_key_for_a_different_body_conflicts(
        self, client_a: AuthedClient, owner_a: User
    ):
        account = _account(owner_a)
        _create_tx(client_a, _tx_payload(account), key="reuse-key-00002")
        other = _create_tx(
            client_a,
            _tx_payload(account, amount={"amount_minor": -1, "currency": "KES"}),
            key="reuse-key-00002",
        )
        assert other.status_code == 409
        assert other.json()["error"]["code"] == "idempotency_conflict"
        assert Transaction.objects.count() == 1

    def test_a_failed_create_does_not_burn_the_key(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        bad = _tx_payload(account, amount={"amount_minor": 0, "currency": "KES"})
        assert _create_tx(client_a, bad, key="fix-and-retry-01").status_code == 400
        good = _create_tx(client_a, _tx_payload(account), key="fix-and-retry-01")
        assert good.status_code == 201

    def test_same_provider_reference_conflicts(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        payload = _tx_payload(account, provider_ref="MPESA-ABC123")
        assert _create_tx(client_a, payload).status_code == 201
        response = _create_tx(client_a, payload)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "duplicate_transaction"

    def test_patch_changes_only_descriptive_fields(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        category = CategoryFactory(owner=owner_a)
        tx = TransactionFactory(owner=owner_a, account=account)
        response = client_a.patch(
            f"{BASE}/transactions/{tx.pk}",
            {
                "description": "Corrected",
                "category": str(category.pk),
                "amount": {"amount_minor": -1, "currency": "KES"},
                "posted_on": "2020-01-01",
            },
            format="json",
        )
        assert response.status_code == 200
        body = response.json()
        assert body["description"] == "Corrected"
        assert body["category"] == str(category.pk)
        assert body["category_source"] == "manual"
        assert body["amount"]["amount_minor"] == -10000
        assert body["posted_on"] == "2026-10-15"

    def test_patch_can_clear_the_category(self, client_a: AuthedClient, owner_a: User):
        category = CategoryFactory(owner=owner_a)
        tx = TransactionFactory(owner=owner_a, category=category, category_source="manual")
        response = client_a.patch(f"{BASE}/transactions/{tx.pk}", {"category": None}, format="json")
        assert response.json()["category"] is None
        assert response.json()["category_source"] == "none"

    def test_soft_delete_hides_the_row_and_frees_its_reference(
        self, client_a: AuthedClient, owner_a: User
    ):
        account = _account(owner_a)
        payload = _tx_payload(account, provider_ref="REF-DEL-1")
        created = _create_tx(client_a, payload).json()
        assert client_a.delete(f"{BASE}/transactions/{created['id']}").status_code == 204
        assert client_a.get(f"{BASE}/transactions/{created['id']}").status_code == 404
        assert client_a.get(f"{BASE}/transactions").json()["results"] == []
        # The row still exists for audit, and the reference can be recorded again.
        assert Transaction.objects.filter(pk=created["id"]).exists()
        assert _create_tx(client_a, payload).status_code == 201
        # Deleting twice is a 404, not an error that changes anything.
        assert client_a.delete(f"{BASE}/transactions/{created['id']}").status_code == 404

    def test_list_filters_and_ordering(self, client_a: AuthedClient, owner_a: User):
        bank = _account(owner_a, name="Bank")
        cash = _account(owner_a, name="Cash")
        food = CategoryFactory(owner=owner_a, name="Food")
        from datetime import UTC, datetime

        older = TransactionFactory(
            owner=owner_a,
            account=bank,
            posted_on="2026-10-01",
            posted_at=datetime(2026, 10, 1, 9, tzinfo=UTC),
            category=food,
        )
        newer = TransactionFactory(
            owner=owner_a,
            account=cash,
            posted_on="2026-10-20",
            posted_at=datetime(2026, 10, 20, 9, tzinfo=UTC),
        )
        ids = [t["id"] for t in client_a.get(f"{BASE}/transactions").json()["results"]]
        assert ids == [str(newer.pk), str(older.pk)]

        def listed(**params: str) -> list[str]:
            return [t["id"] for t in client_a.get(f"{BASE}/transactions", params).json()["results"]]

        assert listed(account=str(bank.pk)) == [str(older.pk)]
        assert listed(category=str(food.pk)) == [str(older.pk)]
        assert listed(uncategorized="true") == [str(newer.pk)]
        assert listed(date_from="2026-10-10") == [str(newer.pk)]
        assert listed(date_to="2026-10-10") == [str(older.pk)]
        assert listed(kind="income") == []

    def test_list_rejects_malformed_filters(self, client_a: AuthedClient):
        assert client_a.get(f"{BASE}/transactions", {"account": "nope"}).status_code == 400
        assert client_a.get(f"{BASE}/transactions", {"date_from": "10/10/2026"}).status_code == 400

    def test_cursor_pagination_walks_every_row_once(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        from datetime import UTC, datetime, timedelta

        start = datetime(2026, 10, 1, 9, tzinfo=UTC)
        rows = [
            TransactionFactory(
                owner=owner_a,
                account=account,
                posted_at=start + timedelta(hours=i),
                posted_on="2026-10-01",
            )
            for i in range(7)
        ]
        seen: list[str] = []
        cursor: str | None = None
        for _ in range(10):
            params: dict[str, Any] = {"limit": 3}
            if cursor:
                params["cursor"] = cursor
            page = client_a.get(f"{BASE}/transactions", params).json()
            seen += [t["id"] for t in page["results"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert len(seen) == 7
        assert len(set(seen)) == 7
        assert set(seen) == {str(r.pk) for r in rows}

    def test_another_owners_transactions_never_appear(self, client_a: AuthedClient, owner_b: User):
        TransactionFactory(owner=owner_b)
        assert client_a.get(f"{BASE}/transactions").json()["results"] == []


# ---------------------------------------------------------------------------- imports


class TestImports:
    def test_requires_an_idempotency_key(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        response = client_a.post(
            f"{BASE}/imports",
            data={"account": str(account.pk), "file": _csv(CSV_OK)},
            format="multipart",
        )
        assert response.status_code == 400

    def test_successful_import_stores_rows_and_reports_counts(
        self, client_a: AuthedClient, owner_a: User
    ):
        account = _account(owner_a)
        response = _import(client_a, account.pk, CSV_OK)
        assert response.status_code == 201, response.json()
        body = response.json()
        assert body["status"] == "completed"
        assert (body["rows_total"], body["rows_imported"]) == (3, 3)
        assert (body["rows_duplicate"], body["rows_rejected"]) == (0, 0)
        amounts = sorted(Transaction.objects.values_list("amount_minor", flat=True))
        assert amounts == [-400000, -250050, 15000000]
        kinds = dict(Transaction.objects.values_list("provider_ref", "kind"))
        assert kinds == {"REF-1": "income", "REF-2": "expense", "REF-3": "expense"}

    def test_scenario_8_reimporting_the_same_file_adds_nothing(
        self, client_a: AuthedClient, owner_a: User
    ):
        """Acceptance scenario 8: a duplicate CSV import never double counts."""
        account = _account(owner_a)
        assert _import(client_a, account.pk, CSV_OK, key="first-import-001").status_code == 201
        second = _import(client_a, account.pk, CSV_OK, key="second-import-02")
        assert second.status_code == 201
        body = second.json()
        assert (body["rows_imported"], body["rows_duplicate"]) == (0, 3)
        assert Transaction.objects.count() == 3

    def test_duplicates_inside_one_file_are_counted_once(
        self, client_a: AuthedClient, owner_a: User
    ):
        text = CSV_OK + "2026-10-02,Naivas groceries,-2500.50,REF-2\n"
        account = _account(owner_a)
        body = _import(client_a, account.pk, text).json()
        assert (body["rows_total"], body["rows_imported"], body["rows_duplicate"]) == (4, 3, 1)

    def test_overlapping_statements_only_add_the_new_rows(
        self, client_a: AuthedClient, owner_a: User
    ):
        account = _account(owner_a)
        _import(client_a, account.pk, CSV_OK, key="overlap-first-1")
        extended = CSV_OK + "2026-10-04,Java House,-1200,REF-4\n"
        body = _import(client_a, account.pk, extended, key="overlap-second").json()
        assert (body["rows_imported"], body["rows_duplicate"]) == (1, 3)
        assert Transaction.objects.count() == 4

    def test_scenario_9_invalid_amounts_are_rejected_per_row_under_partial(
        self, client_a: AuthedClient, owner_a: User
    ):
        """Acceptance scenario 9: bad amounts are rejected with reasons, good rows land."""
        text = (
            "date,description,amount,reference\n"
            "2026-10-01,Good row,-100,G-1\n"
            "2026-10-02,Letters,abc,G-2\n"
            "2026-10-03,Empty,,G-3\n"
            "2026-10-04,Zero,0,G-4\n"
            "2026-10-05,Another good row,250.75,G-5\n"
        )
        account = _account(owner_a)
        body = _import(client_a, account.pk, text, policy="partial").json()
        assert body["status"] == "completed_with_rejections"
        assert (body["rows_imported"], body["rows_rejected"]) == (2, 3)
        reasons = {r["row"]: r["reason"] for r in body["report"]["rejections"]}
        assert reasons == {3: "invalid_amount", 4: "missing_amount", 5: "zero_amount"}
        assert body["report"]["rejection_reasons"] == {
            "invalid_amount": 1,
            "missing_amount": 1,
            "zero_amount": 1,
        }
        assert Transaction.objects.count() == 2

    def test_atomic_policy_stores_nothing_when_any_row_is_bad(
        self, client_a: AuthedClient, owner_a: User
    ):
        text = CSV_OK + "2026-10-05,Broken,not-money,REF-9\n"
        account = _account(owner_a)
        response = _import(client_a, account.pk, text, policy="atomic")
        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "failed"
        assert (body["rows_imported"], body["rows_rejected"]) == (0, 1)
        assert Transaction.objects.count() == 0
        assert AuditEntry.objects.filter(action="finance.import_failed").count() == 1

    def test_rules_categorize_on_import_and_merchants_are_created(
        self, client_a: AuthedClient, owner_a: User
    ):
        fuel = CategoryFactory(owner=owner_a, name="Fuel")
        client_a.post(
            f"{BASE}/category-rules",
            {"match_type": "contains", "pattern": "shell", "category": str(fuel.pk)},
            format="json",
        )
        text = (
            "date,description,amount,merchant,reference\n"
            "2026-10-03,Card purchase,-4000,Shell  Westlands,R-1\n"
            "2026-10-04,Card purchase,-300,Kiosk,R-2\n"
        )
        account = _account(owner_a)
        _import(client_a, account.pk, text)
        shell = Transaction.objects.get(provider_ref="R-1")
        kiosk = Transaction.objects.get(provider_ref="R-2")
        assert shell.category_id == fuel.pk
        assert shell.category_source == "rule"
        assert shell.merchant is not None
        assert shell.merchant.name == "Shell Westlands"
        assert kiosk.category_id is None
        assert kiosk.category_source == "none"
        merchants = client_a.get(f"{BASE}/merchants").json()["results"]
        assert sorted(m["name"] for m in merchants) == ["Kiosk", "Shell Westlands"]

    def test_scenario_17_missing_data_is_flagged_in_the_report(
        self, client_a: AuthedClient, owner_a: User
    ):
        """Acceptance scenario 17: a month with expenses but no income says so."""
        account = _account(owner_a)
        _create_tx(client_a, _tx_payload(account, posted_on="2026-10-10"))
        report = client_a.get(f"{BASE}/reports/monthly", {"month": "2026-10"}).json()
        codes = {w["code"] for w in report["warnings"]}
        assert "NO_INCOME_RECORDED" in codes
        assert report["totals"]["savings_rate"] is None
        empty = client_a.get(f"{BASE}/reports/monthly", {"month": "2026-09"}).json()
        assert "NO_TRANSACTIONS" in {w["code"] for w in empty["warnings"]}

    def test_idempotent_replay_returns_the_first_response_without_reimporting(
        self, client_a: AuthedClient, owner_a: User
    ):
        account = _account(owner_a)
        first = _import(client_a, account.pk, CSV_OK, key="replay-key-0001")
        again = _import(client_a, account.pk, CSV_OK, key="replay-key-0001")
        assert again.status_code == 201
        assert again["Idempotent-Replay"] == "true"
        assert again.json() == first.json()
        assert ImportBatch.objects.count() == 1
        assert Transaction.objects.count() == 3

    def test_same_key_with_a_different_file_conflicts(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        _import(client_a, account.pk, CSV_OK, key="reuse-key-00001")
        other = _import(client_a, account.pk, CSV_OK + "2026-10-09,X,-1,Z\n", key="reuse-key-00001")
        assert other.status_code == 409
        assert other.json()["error"]["code"] == "idempotency_conflict"

    @pytest.mark.parametrize(
        ("content", "reason"),
        [
            ("", "empty_file"),
            ("date,description\n2026-10-01,x\n", "missing_columns"),
            ("date,date,amount\n2026-10-01,2026-10-01,5\n", "duplicate_columns"),
        ],
    )
    def test_unusable_files_are_a_400_with_a_reason(
        self, client_a: AuthedClient, owner_a: User, content: str, reason: str
    ):
        account = _account(owner_a)
        response = client_a.post(
            f"{BASE}/imports",
            data={"account": str(account.pk), "file": _csv(content or " ")},
            format="multipart",
            HTTP_IDEMPOTENCY_KEY="bad-file-key-01",
        )
        assert response.status_code == 400, response.json()
        assert ImportBatch.objects.count() == 0
        if content:
            assert response.json()["error"]["details"]["reason"] == reason

    def test_binary_upload_is_rejected(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        response = client_a.post(
            f"{BASE}/imports",
            data={
                "account": str(account.pk),
                "file": SimpleUploadedFile("x.csv", b"date,amount\n\x00\x01", "text/csv"),
            },
            format="multipart",
            HTTP_IDEMPOTENCY_KEY="binary-key-0001",
        )
        assert response.status_code == 400
        assert response.json()["error"]["details"]["reason"] == "invalid_file"

    def test_file_over_the_import_limit_is_rejected_with_a_reason(
        self, client_a: AuthedClient, owner_a: User
    ):
        account = _account(owner_a)
        row = "2026-10-01,x,-1\n"
        big = "date,description,amount\n" + row * ((2 * 1024 * 1024) // len(row) + 100)
        response = _import(client_a, account.pk, big, key="big-file-key-01")
        assert response.status_code == 400
        assert response.json()["error"]["details"]["reason"] == "file_too_large"
        assert Transaction.objects.count() == 0

    def test_body_over_the_hard_limit_is_413_not_a_server_error(
        self, client_a: AuthedClient, owner_a: User
    ):
        account = _account(owner_a)
        huge = "date,description,amount\n" + "2026-10-01,x,-1\n" * 400_000
        response = _import(client_a, account.pk, huge, key="huge-file-key-1")
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "payload_too_large"

    def test_unknown_or_foreign_account_is_a_validation_error(
        self, client_a: AuthedClient, owner_b: User
    ):
        foreign = _account(owner_b)
        response = _import(client_a, foreign.pk, CSV_OK)
        assert response.status_code == 400
        assert response.json()["error"]["details"] == {"account": ["Unknown id."]}

    def test_unlisted_date_format_is_rejected(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        response = _import(client_a, account.pk, CSV_OK, date_format="%d %B %Y")
        assert response.status_code == 400

    def test_day_first_dates_and_custom_columns(self, client_a: AuthedClient, owner_a: User):
        text = "Booked,Narration,Value\n05/10/2026,Rent,-30000\n"
        account = _account(owner_a)
        response = _import(
            client_a,
            account.pk,
            text,
            date_format="%d/%m/%Y",
            column_map=json.dumps(
                {
                    "date_column": "Booked",
                    "description_column": "Narration",
                    "amount_column": "Value",
                }
            ),
        )
        assert response.status_code == 201, response.json()
        assert response.json()["rows_imported"] == 1
        assert str(Transaction.objects.get().posted_on) == "2026-10-05"

    @pytest.mark.parametrize(
        "column_map",
        ['{"evil_column": "x"}', "[]", "not json", '{"date_column": ""}'],
    )
    def test_bad_column_map_is_rejected(
        self, client_a: AuthedClient, owner_a: User, column_map: str
    ):
        account = _account(owner_a)
        assert _import(client_a, account.pk, CSV_OK, column_map=column_map).status_code == 400

    def test_audit_entry_never_contains_row_data(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        _import(client_a, account.pk, CSV_OK)
        entry = AuditEntry.objects.get(action="finance.import_completed")
        text = json.dumps(entry.detail)
        for secret in ("Salary", "Naivas", "Shell", "REF-1", "150000"):
            assert secret not in text
        assert set(entry.detail) >= {"rows_total", "rows_imported", "file_sha256"}

    def test_batch_listing_and_detail_are_owner_scoped(
        self, client_a: AuthedClient, client_b: AuthedClient, owner_a: User
    ):
        account = _account(owner_a)
        batch_id = _import(client_a, account.pk, CSV_OK).json()["id"]
        assert client_a.get(f"{BASE}/imports/{batch_id}").status_code == 200
        assert len(client_a.get(f"{BASE}/imports").json()["results"]) == 1
        assert client_b.get(f"{BASE}/imports").json()["results"] == []

    def test_upload_buffer_is_not_required_to_be_seekable(
        self, client_a: AuthedClient, owner_a: User
    ):
        account = _account(owner_a)
        buffer = io.BytesIO(CSV_OK.encode())
        buffer.name = "stream.csv"
        response = client_a.post(
            f"{BASE}/imports",
            data={"account": str(account.pk), "file": buffer},
            format="multipart",
            HTTP_IDEMPOTENCY_KEY="stream-key-0001",
        )
        assert response.status_code == 201


# ------------------------------------------------------------------- policy & reports


class TestPolicyAndReports:
    def test_policy_defaults_and_update(self, client_a: AuthedClient):
        assert client_a.get(f"{BASE}/accounting-policy").json() == {
            "treat_transfers_as_spend": False
        }
        response = client_a.put(f"{BASE}/accounting-policy", {"treat_transfers_as_spend": True})
        assert response.json() == {"treat_transfers_as_spend": True}
        assert AuditEntry.objects.filter(action="finance.policy_changed").count() == 1
        # Setting the same value again is not a change and is not audited again.
        client_a.put(f"{BASE}/accounting-policy", {"treat_transfers_as_spend": True}, format="json")
        assert AuditEntry.objects.filter(action="finance.policy_changed").count() == 1

    def test_policy_is_per_owner(self, client_a: AuthedClient, client_b: AuthedClient):
        client_a.put(f"{BASE}/accounting-policy", {"treat_transfers_as_spend": True}, format="json")
        assert client_b.get(f"{BASE}/accounting-policy").json()["treat_transfers_as_spend"] is False

    @pytest.mark.parametrize("month", ["", "2026-13", "2026-1", "1999-12", "October"])
    def test_invalid_month_is_rejected(self, client_a: AuthedClient, month: str):
        response = client_a.get(f"{BASE}/reports/monthly", {"month": month})
        assert response.status_code == 400
        assert response.json()["error"]["details"].get("month")

    def test_monthly_report_totals_exclude_transfers_and_other_owners(
        self, client_a: AuthedClient, owner_a: User, owner_b: User
    ):
        account = _account(owner_a)
        for amount, kind in [
            (10_000_00, "income"),
            (-2_500_00, "expense"),
            (-500_00, "fee"),
            (-4_000_00, "transfer_out"),
        ]:
            TransactionFactory(
                owner=owner_a,
                account=account,
                amount_minor=amount,
                kind=kind,
                posted_on="2026-10-12",
            )
        TransactionFactory(owner=owner_b, amount_minor=-9_999_00, posted_on="2026-10-12")
        report = client_a.get(f"{BASE}/reports/monthly", {"month": "2026-10"}).json()
        totals = report["totals"]
        assert totals["income"]["amount_minor"] == 10_000_00
        assert totals["expenses"]["amount_minor"] == 3_000_00
        assert totals["net"]["amount_minor"] == 7_000_00
        assert report["excluded"]["by_reason"].get("transfer_excluded_by_policy") == 1
        assert report["definition_version"] == "cashflow-v1"
        assert report["period"] == {"start": "2026-10-01", "end": "2026-10-31"}

    def test_transfer_policy_changes_the_report(self, client_a: AuthedClient, owner_a: User):
        account = _account(owner_a)
        TransactionFactory(
            owner=owner_a,
            account=account,
            amount_minor=-4_000_00,
            kind="transfer_out",
            posted_on="2026-10-12",
        )
        before = client_a.get(f"{BASE}/reports/monthly", {"month": "2026-10"}).json()
        client_a.put(f"{BASE}/accounting-policy", {"treat_transfers_as_spend": True}, format="json")
        after = client_a.get(f"{BASE}/reports/monthly", {"month": "2026-10"}).json()
        assert before["totals"]["expenses"]["amount_minor"] == 0
        assert after["totals"]["expenses"]["amount_minor"] == 4_000_00

    def test_report_requires_authentication(self, api_client):
        assert api_client.get(f"{BASE}/reports/monthly", {"month": "2026-10"}).status_code == 401
