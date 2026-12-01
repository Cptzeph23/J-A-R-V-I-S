"""HTTP contract tests for /api/v1/phone/."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from apps.audit.models import AuditEntry
from apps.finance.models import FinancialAccount, ImportBatch, Transaction
from apps.phonelog.models import (
    CallRecord,
    CollectionSettings,
    FinancialSmsRecord,
    MessageRecord,
)
from apps.phonelog.tests.test_mpesa_parser import (
    BUNDLES,
    FULIZA,
    PAID,
    PAYBILL,
    RECEIVED_PERSON,
    REPAY_FULL,
    SEND,
)
from tests.auth_fixtures import AuthedClient, authenticate
from tests.factories import CategoryFactory

BASE = "/api/v1/phone"
pytestmark = pytest.mark.django_db
NOW = datetime.now(UTC)
_COUNTER = iter(range(1, 100_000))


def _key() -> str:
    return f"phone-key-{next(_COUNTER):06d}"


def _post(client: AuthedClient, path: str, records: list[dict[str, Any]], key: str | None = None):
    return client.post(
        f"{BASE}/{path}", {"records": records}, format="json", HTTP_IDEMPOTENCY_KEY=key or _key()
    )


def _enable(client: AuthedClient, **extra: Any) -> None:
    response = client.put(f"{BASE}/collection-settings", {"enabled": True, **extra}, format="json")
    assert response.status_code == 200, response.json()


def _call(sid: str, **overrides: Any) -> dict[str, Any]:
    base = {
        "source_record_id": sid,
        "direction": "incoming",
        "started_at": (NOW - timedelta(hours=2)).isoformat(),
        "duration_seconds": 61,
    }
    return {**base, **overrides}


def _message(sid: str, **overrides: Any) -> dict[str, Any]:
    base = {
        "source_record_id": sid,
        "direction": "incoming",
        "occurred_at": (NOW - timedelta(hours=1)).isoformat(),
        "length_chars": 42,
    }
    return {**base, **overrides}


def _sms(sid: str, body: str, sender: str = "MPESA", **overrides: Any) -> dict[str, Any]:
    base = {
        "source_record_id": sid,
        "sender": sender,
        "received_at": (NOW - timedelta(minutes=5)).isoformat(),
        "body": body,
    }
    return {**base, **overrides}


# ------------------------------------------------------------------ settings and gating


class TestCollectionSettings:
    def test_requires_authentication(self, api_client):
        assert api_client.get(f"{BASE}/collection-settings").status_code == 401

    def test_collection_is_off_by_default(self, client_a: AuthedClient):
        body = client_a.get(f"{BASE}/collection-settings").json()
        assert body["enabled"] is False
        assert body["paused"] is False
        assert body["retention_days"] == 90
        assert body["device_supported"] is True

    def test_enable_pause_resume_and_audit(self, client_a: AuthedClient):
        _enable(client_a)
        paused = client_a.put(f"{BASE}/collection-settings", {"paused": True}, format="json").json()
        assert (paused["enabled"], paused["paused"]) == (True, True)
        resumed = client_a.put(
            f"{BASE}/collection-settings", {"paused": False}, format="json"
        ).json()
        assert resumed["paused"] is False
        assert AuditEntry.objects.filter(action="phone.collection_settings_changed").count() == 3

    def test_turning_collection_off_clears_the_pause(self, client_a: AuthedClient):
        _enable(client_a)
        client_a.put(f"{BASE}/collection-settings", {"paused": True}, format="json")
        off = client_a.put(f"{BASE}/collection-settings", {"enabled": False}, format="json").json()
        assert (off["enabled"], off["paused"]) == (False, False)

    def test_pausing_while_off_does_nothing(self, client_a: AuthedClient):
        body = client_a.put(f"{BASE}/collection-settings", {"paused": True}, format="json").json()
        assert body["paused"] is False

    def test_an_unchanged_put_is_not_audited_again(self, client_a: AuthedClient):
        _enable(client_a)
        before = AuditEntry.objects.filter(action="phone.collection_settings_changed").count()
        _enable(client_a)
        after = AuditEntry.objects.filter(action="phone.collection_settings_changed").count()
        assert before == after

    @pytest.mark.parametrize("days", [0, -1, 3651, "ninety"])
    def test_retention_bounds(self, client_a: AuthedClient, days: Any):
        response = client_a.put(
            f"{BASE}/collection-settings", {"retention_days": days}, format="json"
        )
        assert response.status_code == 400

    def test_settings_are_per_device(self, owner_a, client_a: AuthedClient):
        other_phone = authenticate(owner_a, name="Second phone")
        _enable(client_a)
        assert other_phone.get(f"{BASE}/collection-settings").json()["enabled"] is False

    def test_a_web_device_reports_it_cannot_collect(self, owner_a):
        web = authenticate(owner_a, name="Browser", platform="web")
        assert web.get(f"{BASE}/collection-settings").json()["device_supported"] is False


class TestUploadGate:
    def test_uploads_are_refused_until_collection_is_enabled(self, client_a: AuthedClient):
        response = _post(client_a, "calls/batch", [_call("c1")])
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "collection_disabled"
        assert CallRecord.objects.count() == 0

    def test_uploads_are_refused_while_paused(self, client_a: AuthedClient):
        _enable(client_a)
        client_a.put(f"{BASE}/collection-settings", {"paused": True}, format="json")
        for path, record in (
            ("calls/batch", _call("c1")),
            ("messages/batch", _message("m1")),
            ("sms/financial/batch", _sms("s1", SEND)),
        ):
            response = _post(client_a, path, [record])
            assert response.status_code == 409, path
            assert response.json()["error"]["code"] == "collection_paused"
        assert CallRecord.objects.count() == MessageRecord.objects.count() == 0
        assert FinancialSmsRecord.objects.count() == Transaction.objects.count() == 0

    def test_a_rejected_upload_does_not_burn_its_key(self, client_a: AuthedClient):
        key = _key()
        assert _post(client_a, "calls/batch", [_call("c1")], key).status_code == 409
        _enable(client_a)
        assert _post(client_a, "calls/batch", [_call("c1")], key).status_code == 200

    def test_a_non_android_device_cannot_upload_even_if_enabled(self, owner_a):
        web = authenticate(owner_a, name="Browser", platform="web")
        web.put(f"{BASE}/collection-settings", {"enabled": True}, format="json")
        response = _post(web, "calls/batch", [_call("c1")])
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "collection_unsupported"

    def test_requires_an_idempotency_key(self, client_a: AuthedClient):
        _enable(client_a)
        response = client_a.post(f"{BASE}/calls/batch", {"records": [_call("c1")]}, format="json")
        assert response.status_code == 400
        assert CallRecord.objects.count() == 0

    def test_requires_authentication(self, api_client):
        assert (
            api_client.post(f"{BASE}/calls/batch", {"records": []}, format="json").status_code
            == 401
        )


# ------------------------------------------------------------------------ calls/messages


class TestCallUpload:
    def test_stores_records_and_reports_counts(self, client_a: AuthedClient):
        _enable(client_a)
        response = _post(
            client_a,
            "calls/batch",
            [
                _call("c1"),
                _call("c2", direction="missed", duration_seconds=0),
                _call("c3", direction="outgoing", duration_seconds=300),
            ],
        )
        assert response.status_code == 200
        assert response.json() == {"received": 3, "created": 3, "duplicates": 0, "rejected": []}
        assert CallRecord.objects.count() == 3
        assert CollectionSettings.objects.get().last_upload_at is not None

    def test_resending_records_with_a_new_key_creates_nothing(self, client_a: AuthedClient):
        _enable(client_a)
        _post(client_a, "calls/batch", [_call("c1"), _call("c2")])
        again = _post(client_a, "calls/batch", [_call("c1"), _call("c2"), _call("c3")]).json()
        assert (again["created"], again["duplicates"]) == (1, 2)
        assert CallRecord.objects.count() == 3

    def test_duplicates_inside_one_batch_count_once(self, client_a: AuthedClient):
        _enable(client_a)
        body = _post(client_a, "calls/batch", [_call("c1"), _call("c1")]).json()
        assert (body["received"], body["created"], body["duplicates"]) == (2, 1, 1)

    def test_replay_with_the_same_key_returns_the_first_response(self, client_a: AuthedClient):
        _enable(client_a)
        key = _key()
        first = _post(client_a, "calls/batch", [_call("c1")], key)
        replay = _post(client_a, "calls/batch", [_call("c1")], key)
        assert replay["Idempotent-Replay"] == "true"
        assert replay.json() == first.json()
        assert CallRecord.objects.count() == 1

    def test_a_bad_record_is_reported_and_does_not_block_the_rest(self, client_a: AuthedClient):
        _enable(client_a)
        body = _post(
            client_a,
            "calls/batch",
            [
                _call("good"),
                _call("naive", started_at="2026-10-01T10:00:00"),
                _call("missed-with-time", direction="missed", duration_seconds=30),
                _call("future", started_at=(NOW + timedelta(days=30)).isoformat()),
                _call("ancient", started_at="1999-12-31T00:00:00Z"),
                _call("bad-direction", direction="teleport"),
                {"direction": "incoming"},
            ],
        ).json()
        assert (body["received"], body["created"]) == (7, 1)
        assert [r["index"] for r in body["rejected"]] == [1, 2, 3, 4, 5, 6]
        assert body["rejected"][0]["errors"]["started_at"]
        assert body["rejected"][2]["errors"]["started_at"]
        assert CallRecord.objects.get().source_record_id == "good"

    @pytest.mark.parametrize("records", [[], "nope", [1, 2]])
    def test_malformed_envelope_is_a_400(self, client_a: AuthedClient, records: Any):
        _enable(client_a)
        assert _post(client_a, "calls/batch", records).status_code == 400

    def test_batch_size_limit(self, client_a: AuthedClient, settings):
        settings.PHONE_MAX_BATCH = 3
        _enable(client_a)
        too_many = [_call(f"c{i}") for i in range(4)]
        assert _post(client_a, "calls/batch", too_many).status_code == 400
        assert CallRecord.objects.count() == 0

    def test_same_source_id_on_two_devices_is_two_records(self, owner_a, client_a: AuthedClient):
        second = authenticate(owner_a, name="Second phone")
        _enable(client_a)
        _enable(second)
        _post(client_a, "calls/batch", [_call("same")])
        _post(second, "calls/batch", [_call("same")])
        assert CallRecord.objects.count() == 2

    def test_numbers_are_hashed_and_never_stored(self, owner_a, owner_b, client_a: AuthedClient):
        _enable(client_a)
        _post(
            client_a,
            "calls/batch",
            [_call("c1", counterpart="0712345678"), _call("c2", counterpart="+254712345678")],
        )
        rows = list(CallRecord.objects.order_by("source_record_id"))
        assert rows[0].counterpart_hash == rows[1].counterpart_hash != ""
        dump = json.dumps(list(CallRecord.objects.values()), default=str)
        assert "712345678" not in dump
        client_b = authenticate(owner_b, name="B phone")
        _enable(client_b)
        _post(client_b, "calls/batch", [_call("c1", counterpart="0712345678")])
        b_hash = CallRecord.objects.get(owner=owner_b).counterpart_hash
        assert b_hash != rows[0].counterpart_hash

    def test_records_belong_to_the_uploading_owner_only(self, owner_a, owner_b, client_a):
        _enable(client_a)
        _post(client_a, "calls/batch", [_call("c1")])
        assert CallRecord.objects.filter(owner=owner_b).count() == 0
        assert CallRecord.objects.get().owner_id == owner_a.pk


class TestMessageUpload:
    def test_stores_metadata_only(self, client_a: AuthedClient):
        _enable(client_a)
        body = _post(
            client_a,
            "messages/batch",
            [_message("m1"), _message("m2", direction="outgoing", length_chars=0)],
        ).json()
        assert (body["created"], body["duplicates"]) == (2, 0)
        assert {f.name for f in MessageRecord._meta.get_fields()} >= {"length_chars"}
        assert not any(
            "body" in f.name or "text" in f.name for f in MessageRecord._meta.get_fields()
        )

    def test_dedup_and_rejections(self, client_a: AuthedClient):
        _enable(client_a)
        _post(client_a, "messages/batch", [_message("m1")])
        body = _post(
            client_a,
            "messages/batch",
            [_message("m1"), _message("m2", occurred_at="2026-10-01T10:00:00"), _message("m3")],
        ).json()
        assert (body["created"], body["duplicates"], len(body["rejected"])) == (1, 1, 1)


# --------------------------------------------------------------------- financial SMS


class TestFinancialSms:
    def test_send_money_becomes_an_unverified_expense_on_the_mpesa_account(
        self, owner_a, client_a: AuthedClient
    ):
        _enable(client_a)
        body = _post(client_a, "sms/financial/batch", [_sms("s1", SEND)]).json()
        assert (body["parsed"], body["transactions_created"], body["unparsed"]) == (1, 1, 0)
        assert body["results"][0] == {
            "source_record_id": "s1",
            "status": "parsed",
            "template": "mpesa_send",
            "reason": "",
        }
        account = FinancialAccount.objects.get(owner=owner_a)
        assert (account.type, account.currency, account.name) == ("mpesa", "KES", "M-Pesa")
        tx = Transaction.objects.get()
        assert (tx.amount_minor, tx.kind, tx.verification) == (-2000, "expense", "unverified")
        assert tx.provider_ref == "AAB1CD2EF3"
        assert tx.merchant is not None
        assert tx.merchant.name == "jane doe"
        assert tx.description == "Sent to jane doe"
        # 26/10/26 6:19 PM in Nairobi (UTC+3)
        assert tx.posted_at == datetime(2026, 10, 26, 15, 19, tzinfo=UTC)
        assert str(tx.posted_on) == "2026-10-26"
        assert tx.has_time is True
        assert account.reported_balance_minor == 0

    def test_paid_and_paybill_templates(self, client_a: AuthedClient):
        _enable(client_a)
        body = _post(
            client_a, "sms/financial/batch", [_sms("s1", PAID), _sms("s2", PAYBILL)]
        ).json()
        assert [r["template"] for r in body["results"]] == ["mpesa_paid", "mpesa_paybill"]
        descriptions = set(Transaction.objects.values_list("description", flat=True))
        assert descriptions == {
            "Paid to JOHN DOE",
            "Paid to EXAMPLE BANK KENYA PLC account 123456",
        }

    def test_transaction_cost_becomes_its_own_fee_row(self, client_a: AuthedClient):
        _enable(client_a)
        costly = SEND.replace("Transaction cost, Ksh0.00", "Transaction cost, Ksh13.00")
        body = _post(client_a, "sms/financial/batch", [_sms("s1", costly)]).json()
        assert body["transactions_created"] == 2
        kinds = dict(Transaction.objects.values_list("provider_ref", "kind"))
        assert kinds == {"AAB1CD2EF3": "expense", "AAB1CD2EF3:fee": "fee"}
        fee = Transaction.objects.get(kind="fee")
        assert fee.amount_minor == -1300

    def test_fuliza_records_only_the_access_fee(self, client_a: AuthedClient):
        _enable(client_a)
        body = _post(client_a, "sms/financial/batch", [_sms("s1", FULIZA)]).json()
        assert body["results"][0]["template"] == "fuliza"
        tx = Transaction.objects.get()
        assert (tx.kind, tx.amount_minor, tx.provider_ref) == (
            "fee",
            -50,
            "AAB1CD2EF7:fuliza_fee",
        )
        assert tx.description == "Fuliza access fee"

    def test_received_money_is_income_and_a_fuliza_repayment_is_not_spending(
        self, client_a: AuthedClient
    ):
        _enable(client_a)
        body = _post(
            client_a,
            "sms/financial/batch",
            [_sms("s1", RECEIVED_PERSON), _sms("s2", REPAY_FULL), _sms("s3", BUNDLES)],
        ).json()
        assert [r["template"] for r in body["results"]] == [
            "mpesa_received",
            "fuliza_repay",
            "mpesa_paybill",
        ]
        rows = {t.provider_ref: t for t in Transaction.objects.all()}
        assert (rows["AAB1CD2EG2"].kind, rows["AAB1CD2EG2"].amount_minor) == ("income", 100000)
        assert (rows["AAB1CD2EG5"].kind, rows["AAB1CD2EG5"].amount_minor) == (
            "transfer_out",
            -4273,
        )
        assert rows["AAB1CD2EG1"].kind == "expense"
        assert "0700" not in rows["AAB1CD2EG2"].description

    def test_fuliza_and_its_payment_share_a_code_without_colliding(self, client_a: AuthedClient):
        _enable(client_a)
        shared = FULIZA.replace("AAB1CD2EF7", "AAB1CD2EF3")
        _post(client_a, "sms/financial/batch", [_sms("s1", SEND), _sms("s2", shared)])
        assert sorted(Transaction.objects.values_list("provider_ref", flat=True)) == [
            "AAB1CD2EF3",
            "AAB1CD2EF3:fuliza_fee",
        ]

    def test_resending_the_same_sms_creates_nothing(self, client_a: AuthedClient):
        _enable(client_a)
        _post(client_a, "sms/financial/batch", [_sms("s1", SEND)])
        again = _post(client_a, "sms/financial/batch", [_sms("s1", SEND)]).json()
        assert (again["duplicates"], again["transactions_created"]) == (1, 0)
        assert Transaction.objects.count() == FinancialSmsRecord.objects.count() == 1

    def test_same_message_from_a_second_device_does_not_double_count(
        self, owner_a, client_a: AuthedClient
    ):
        second = authenticate(owner_a, name="Second phone")
        _enable(client_a)
        _enable(second)
        _post(client_a, "sms/financial/batch", [_sms("a-1", SEND)])
        body = _post(second, "sms/financial/batch", [_sms("b-9", SEND)]).json()
        assert (body["parsed"], body["transactions_created"]) == (1, 0)
        assert Transaction.objects.count() == 1
        assert FinancialSmsRecord.objects.count() == 2

    @pytest.mark.parametrize("sender", ["Safaricom", "MPESA-REFUND", "M PESA", "", "NCBA"])
    def test_other_senders_are_rejected_and_nothing_is_kept(
        self, client_a: AuthedClient, sender: str
    ):
        _enable(client_a)
        body = _post(client_a, "sms/financial/batch", [_sms("s1", SEND, sender=sender or " ")])
        data = body.json()
        if sender == "":
            assert body.status_code == 200
            assert data["invalid"] or data["rejected"]
        else:
            assert data["results"][0]["reason"] == "sender_not_allowed"
        assert Transaction.objects.count() == FinancialSmsRecord.objects.count() == 0

    def test_sender_match_ignores_case_and_surrounding_space(self, client_a: AuthedClient):
        _enable(client_a)
        body = _post(client_a, "sms/financial/batch", [_sms("s1", SEND, sender=" mpesa ")]).json()
        assert body["parsed"] == 1

    def test_unknown_templates_are_counted_not_guessed(self, client_a: AuthedClient):
        _enable(client_a)
        received = "AAB1CD2EF9 Confirmed. You have received Ksh500.00 from JANE DOE on 26/10/26"
        body = _post(client_a, "sms/financial/batch", [_sms("s1", received)]).json()
        assert (body["parsed"], body["unparsed"], body["transactions_created"]) == (0, 1, 0)
        assert body["results"][0]["reason"] == "no_template_matched"
        record = FinancialSmsRecord.objects.get()
        assert (record.parse_status, record.transaction_id) == ("unparsed", None)

    def test_impossible_values_are_marked_rejected(self, client_a: AuthedClient):
        _enable(client_a)
        bad = SEND.replace("26/10/26", "31/02/26")
        body = _post(client_a, "sms/financial/batch", [_sms("s1", bad)]).json()
        assert (body["rejected"], body["transactions_created"]) == (1, 0)
        assert FinancialSmsRecord.objects.get().parse_status == "rejected"

    def test_message_text_is_never_stored_anywhere(self, owner_a, client_a: AuthedClient):
        _enable(client_a)
        unknown = "AAB1CD2EF9 Confirmed. Secret words ZEBRA-QUARTZ-4471 about Ksh10.00"
        _post(
            client_a,
            "sms/financial/batch",
            [_sms("s1", SEND), _sms("s2", unknown), _sms("s3", FULIZA)],
        )
        dump = json.dumps(
            {
                "sms": list(FinancialSmsRecord.objects.values()),
                "tx": list(Transaction.objects.values()),
                "audit": list(AuditEntry.objects.values("detail", "action")),
            },
            default=str,
        )
        for fragment in ("ZEBRA-QUARTZ-4471", "Confirmed", "balance is", "499,800", "saf.cx"):
            assert fragment not in dump
        assert len(FinancialSmsRecord.objects.get(source_record_id="s2").body_sha256) == 64

    def test_category_rules_apply_to_sms_transactions(self, owner_a, client_a: AuthedClient):
        category = CategoryFactory(owner=owner_a, name="Eating out")
        client_a.post(
            "/api/v1/finance/category-rules",
            {"match_type": "contains", "pattern": "john doe", "category": str(category.pk)},
            format="json",
        )
        _enable(client_a)
        _post(client_a, "sms/financial/batch", [_sms("s1", PAID)])
        tx = Transaction.objects.get()
        assert (tx.category_id, tx.category_source) == (category.pk, "rule")

    def test_an_existing_mpesa_account_is_reused(self, owner_a, client_a: AuthedClient):
        client_a.post(
            "/api/v1/finance/accounts",
            {"name": "My wallet", "type": "mpesa", "currency": "KES"},
            format="json",
        )
        _enable(client_a)
        _post(client_a, "sms/financial/batch", [_sms("s1", SEND)])
        assert FinancialAccount.objects.count() == 1
        assert Transaction.objects.get().account.name == "My wallet"

    def test_name_clash_with_a_non_mpesa_account_creates_a_second_one(
        self, owner_a, client_a: AuthedClient
    ):
        client_a.post(
            "/api/v1/finance/accounts",
            {"name": "M-Pesa", "type": "bank", "currency": "KES"},
            format="json",
        )
        _enable(client_a)
        _post(client_a, "sms/financial/batch", [_sms("s1", SEND)])
        assert sorted(FinancialAccount.objects.values_list("name", flat=True)) == [
            "M-Pesa",
            "M-Pesa (SMS)",
        ]

    def test_reported_balance_only_moves_forward_in_time(self, owner_a, client_a):
        _enable(client_a)
        newer = SEND.replace("balance is Ksh0.00", "balance is Ksh700.00")
        older = PAID.replace("26/10/26 at 7:06 PM", "20/10/26 at 7:06 PM").replace(
            "balance is Ksh0.00", "balance is Ksh9,999.00"
        )
        _post(client_a, "sms/financial/batch", [_sms("s1", newer), _sms("s2", older)])
        assert FinancialAccount.objects.get().reported_balance_minor == 70000

    def test_batch_reports_invalid_records_without_blocking_good_ones(self, client_a):
        _enable(client_a)
        body = _post(
            client_a,
            "sms/financial/batch",
            [_sms("good", SEND), {"source_record_id": "bad", "sender": "MPESA"}],
        ).json()
        assert (body["parsed"], len(body["invalid"]), body["received"]) == (1, 1, 2)

    def test_a_statement_import_verifies_matching_sms_rows(self, owner_a, client_a):
        """Reconciliation (threat T14): the same M-PESA code in a statement confirms the SMS."""
        _enable(client_a)
        _post(client_a, "sms/financial/batch", [_sms("s1", SEND), _sms("s2", PAID)])
        account = FinancialAccount.objects.get()
        csv = (
            "date,description,amount,reference\n"
            "2026-10-26,Sent to jane doe,-20.00,AAB1CD2EF3\n"
            "2026-10-25,Something else,-5.00,ZZZ9ZZZ9ZZ\n"
        )
        from django.core.files.uploadedfile import SimpleUploadedFile

        response = client_a.post(
            "/api/v1/finance/imports",
            data={"account": str(account.pk), "file": SimpleUploadedFile("s.csv", csv.encode())},
            format="multipart",
            HTTP_IDEMPOTENCY_KEY=_key(),
        )
        assert response.status_code == 201, response.json()
        body = response.json()
        assert (body["rows_imported"], body["rows_duplicate"]) == (1, 1)
        assert body["report"]["verified_existing"] == 1
        by_ref = dict(Transaction.objects.values_list("provider_ref", "verification"))
        assert by_ref["AAB1CD2EF3"] == "verified"
        assert by_ref["AAB1CD2EF4"] == "unverified"
        assert ImportBatch.objects.count() == 1

    def test_unverified_sms_rows_are_flagged_in_the_monthly_report(self, client_a):
        _enable(client_a)
        _post(client_a, "sms/financial/batch", [_sms("s1", SEND)])
        report = client_a.get("/api/v1/finance/reports/monthly", {"month": "2026-10"}).json()
        assert report["reconciliation"]["status"] == "contains_unverified"
        assert "UNVERIFIED_RECORDS" in {w["code"] for w in report["warnings"]}


# ----------------------------------------------------------------- purge and retention


def _seed(owner, device, *, days_ago: int, tag: str) -> None:
    when = NOW - timedelta(days=days_ago)
    CallRecord.objects.create(
        owner=owner,
        device=device,
        source_record_id=f"c-{tag}",
        direction="incoming",
        started_at=when,
    )
    MessageRecord.objects.create(
        owner=owner,
        device=device,
        source_record_id=f"m-{tag}",
        direction="incoming",
        occurred_at=when,
    )
    FinancialSmsRecord.objects.create(
        owner=owner,
        device=device,
        source_record_id=f"s-{tag}",
        sender="MPESA",
        received_at=when,
        parse_status="unparsed",
        body_sha256="0" * 64,
    )


class TestPurge:
    def test_purge_everything_leaves_finance_data_alone(self, owner_a, client_a):
        _enable(client_a)
        _post(client_a, "sms/financial/batch", [_sms("s1", SEND)])
        _seed(owner_a, client_a.device, days_ago=1, tag="x")
        response = client_a.delete(f"{BASE}/records?all=true")
        assert response.status_code == 200
        assert response.json()["deleted"] == {"calls": 1, "messages": 1, "sms": 2}
        assert Transaction.objects.count() == 1
        assert AuditEntry.objects.filter(action="phone.records_purged").count() == 1

    def test_purge_before_a_date_and_by_kind(self, owner_a, client_a):
        _seed(owner_a, client_a.device, days_ago=40, tag="old")
        _seed(owner_a, client_a.device, days_ago=1, tag="new")
        cutoff = (NOW - timedelta(days=10)).isoformat()
        response = client_a.delete(
            f"{BASE}/records", QUERY_STRING=f"before={cutoff}&kinds=calls".replace("+", "%2B")
        )
        assert response.status_code == 200, response.json()
        assert list(CallRecord.objects.values_list("source_record_id", flat=True)) == ["c-new"]
        assert MessageRecord.objects.count() == 2
        assert FinancialSmsRecord.objects.count() == 2

    def test_purge_only_touches_the_callers_records(self, owner_a, owner_b, client_a):
        client_b = authenticate(owner_b, name="B phone")
        _seed(owner_a, client_a.device, days_ago=1, tag="a")
        _seed(owner_b, client_b.device, days_ago=1, tag="b")
        client_a.delete(f"{BASE}/records?all=true")
        assert CallRecord.objects.get().owner_id == owner_b.pk

    @pytest.mark.parametrize(
        "query",
        [
            "",  # no intent stated
            "kinds=calls",  # a filter alone is not intent to delete
            "all=false",
            "all=true&before=2026-10-01T00:00:00Z",  # contradictory
            "all=true&kinds=calls,emails",
            "all=true&kinds=",
            "before=2026-10-01T00:00:00",  # no UTC offset
        ],
    )
    def test_a_purge_must_state_its_intent_and_nothing_is_deleted_otherwise(
        self, owner_a, client_a, query
    ):
        _seed(owner_a, client_a.device, days_ago=1, tag="keep")
        response = client_a.delete(f"{BASE}/records", QUERY_STRING=query)
        assert response.status_code == 400, response.json()
        assert CallRecord.objects.count() == MessageRecord.objects.count() == 1
        assert not AuditEntry.objects.filter(action="phone.records_purged").exists()

    def test_requires_authentication(self, api_client):
        assert api_client.delete(f"{BASE}/records").status_code == 401


class TestRetention:
    def test_each_device_keeps_only_its_retention_window(self, owner_a, client_a):
        from apps.phonelog import retention

        _enable(client_a, retention_days=30)
        _seed(owner_a, client_a.device, days_ago=45, tag="old")
        _seed(owner_a, client_a.device, days_ago=5, tag="new")
        totals = retention.purge_expired()
        assert totals == {"calls": 1, "messages": 1, "sms": 1}
        assert CallRecord.objects.get().source_record_id == "c-new"
        entry = AuditEntry.objects.get(action="phone.retention_applied")
        assert entry.actor == "system"
        assert retention.purge_expired() == {"calls": 0, "messages": 0, "sms": 0}

    def test_the_scheduled_task_runs(self, owner_a, client_a):
        from apps.phonelog.tasks import purge_expired_phone_records

        _enable(client_a, retention_days=1)
        _seed(owner_a, client_a.device, days_ago=3, tag="old")
        assert purge_expired_phone_records.apply().get()["calls"] == 1

    def test_beat_schedule_includes_both_purge_jobs(self, settings):
        tasks = {v["task"] for v in settings.CELERY_BEAT_SCHEDULE.values()}
        assert {"phonelog.purge_expired", "common.purge_idempotency_keys"} <= tasks


def test_a_second_owner_never_sees_the_first_owners_settings(owner_a, owner_b, client_a):
    _enable(client_a)
    client_b = authenticate(owner_b, name="B phone")
    assert client_b.get(f"{BASE}/collection-settings").json()["enabled"] is False
