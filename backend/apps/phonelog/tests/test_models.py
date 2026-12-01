"""Database-level guarantees for phone activity records."""

from datetime import UTC, datetime

import pytest
from django.db import IntegrityError, transaction

from apps.phonelog.models import (
    CallRecord,
    CollectionSettings,
    FinancialSmsRecord,
    MessageRecord,
)
from tests.factories import DeviceFactory

pytestmark = pytest.mark.django_db
WHEN = datetime(2026, 10, 1, 9, tzinfo=UTC)


def _call(device, sid="c1", direction="incoming"):
    return CallRecord.objects.create(
        owner=device.owner,
        device=device,
        source_record_id=sid,
        direction=direction,
        started_at=WHEN,
    )


def test_source_record_id_is_unique_per_device_not_globally():
    one, two = DeviceFactory(), DeviceFactory()
    _call(one)
    _call(two)
    with pytest.raises(IntegrityError), transaction.atomic():
        _call(one)


@pytest.mark.parametrize("direction", ["sideways", "", "INCOMING"])
def test_call_direction_is_constrained_by_the_database(direction):
    with pytest.raises(IntegrityError), transaction.atomic():
        _call(DeviceFactory(), direction=direction)


def test_message_direction_has_no_missed_or_rejected():
    device = DeviceFactory()
    with pytest.raises(IntegrityError), transaction.atomic():
        MessageRecord.objects.create(
            owner=device.owner,
            device=device,
            source_record_id="m1",
            direction="missed",
            occurred_at=WHEN,
        )


def test_sms_status_is_constrained_and_unique_per_device():
    device = DeviceFactory()
    kwargs = {
        "owner": device.owner,
        "device": device,
        "sender": "MPESA",
        "received_at": WHEN,
        "body_sha256": "0" * 64,
    }
    FinancialSmsRecord.objects.create(source_record_id="s1", parse_status="parsed", **kwargs)
    with pytest.raises(IntegrityError), transaction.atomic():
        FinancialSmsRecord.objects.create(source_record_id="s1", parse_status="parsed", **kwargs)
    with pytest.raises(IntegrityError), transaction.atomic():
        FinancialSmsRecord.objects.create(source_record_id="s2", parse_status="maybe", **kwargs)


@pytest.mark.parametrize("days", [0, 3651])
def test_retention_range_is_enforced_by_the_database(days):
    device = DeviceFactory()
    with pytest.raises(IntegrityError), transaction.atomic():
        CollectionSettings.objects.create(owner=device.owner, device=device, retention_days=days)


def test_collection_defaults_to_off_and_states_are_reported():
    device = DeviceFactory()
    row = CollectionSettings.objects.create(owner=device.owner, device=device)
    assert (row.enabled, row.collecting, str(row)) == (False, False, f"{device.pk}: off")
    row.enabled = True
    assert (row.collecting, str(row).endswith("collecting")) == (True, True)
    row.paused_at = WHEN
    assert (row.collecting, str(row).endswith("paused")) == (False, True)


def test_deleting_a_device_removes_its_phone_records():
    device = DeviceFactory()
    _call(device)
    device.delete()
    assert CallRecord.objects.count() == 0
