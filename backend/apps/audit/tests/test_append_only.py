import pytest
from django.db import DatabaseError, connection, transaction

from apps.audit.models import AppendOnlyError, AuditEntry
from apps.audit.recorder import record

pytestmark = pytest.mark.django_db


def make_entry() -> AuditEntry:
    return record("test.event", actor="system", detail={"k": "v"})


def test_python_layer_blocks_modification():
    entry = make_entry()
    entry.action = "test.changed"
    with pytest.raises(AppendOnlyError):
        entry.save()


def test_python_layer_blocks_instance_delete():
    entry = make_entry()
    with pytest.raises(AppendOnlyError):
        entry.delete()


def test_python_layer_blocks_queryset_update_and_delete():
    make_entry()
    with pytest.raises(AppendOnlyError):
        AuditEntry.objects.all().update(action="test.changed")
    with pytest.raises(AppendOnlyError):
        AuditEntry.objects.all().delete()


def test_database_trigger_blocks_raw_update():
    entry = make_entry()
    with (
        pytest.raises(DatabaseError, match="append-only"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute("UPDATE audit_log SET action = 'x.y' WHERE id = %s", [entry.id])
    assert AuditEntry.objects.get(id=entry.id).action == "test.event"


def test_database_trigger_blocks_raw_delete():
    entry = make_entry()
    with (
        pytest.raises(DatabaseError, match="append-only"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute("DELETE FROM audit_log WHERE id = %s", [entry.id])
    assert AuditEntry.objects.filter(id=entry.id).exists()


def test_inserts_still_work():
    make_entry()
    make_entry()
    assert AuditEntry.objects.count() == 2
