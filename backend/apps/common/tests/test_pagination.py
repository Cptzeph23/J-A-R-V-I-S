import pytest
from django.db import connection, models
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from apps.common.models import BaseModel
from apps.common.pagination import CursorPage


class Item(BaseModel):
    name = models.CharField(max_length=20)

    class Meta:
        app_label = "common"


class ItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = Item
        fields = ["id", "name"]


class ItemList(ListAPIView):
    queryset = Item.objects.all()  # type: ignore[attr-defined]
    serializer_class = ItemSerializer
    permission_classes = [AllowAny]


factory = APIRequestFactory()


@pytest.fixture
def items(db):
    # `Item` is a throwaway test model with no migration, so create its table explicitly.
    # PostgreSQL DDL is transactional: the table disappears when the test's transaction
    # rolls back, so nothing leaks into other tests.
    with connection.schema_editor() as editor:
        editor.create_model(Item)
    return [Item.objects.create(name=f"n{i}") for i in range(5)]  # type: ignore[attr-defined]


def fetch(**params):
    return ItemList.as_view()(factory.get("/items", params))


def test_basemodel_defaults(items):
    item = items[0]
    assert item.id is not None
    assert item.created_at is not None
    assert item.updated_at >= item.created_at


def test_pages_cover_all_rows_newest_first(items):
    names: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        response = fetch(**params)
        assert response.status_code == 200
        assert set(response.data) == {"results", "next_cursor"}
        names += [row["name"] for row in response.data["results"]]
        pages += 1
        cursor = response.data["next_cursor"]
        if cursor is None:
            break
    assert pages == 3
    assert names == ["n4", "n3", "n2", "n1", "n0"]


def test_invalid_cursor_is_validation_error(items):
    response = fetch(cursor="not-a-real-cursor")
    assert response.status_code == 400
    assert response.data["error"]["code"] == "validation_error"
    assert "cursor" in response.data["error"]["details"]


def test_limit_is_clamped_to_maximum():
    request = Request(factory.get("/items", {"limit": 1000}))
    assert CursorPage().get_page_size(request) == 100


def test_default_page_size():
    request = Request(factory.get("/items"))
    assert CursorPage().get_page_size(request) == 25


def test_schema_shape():
    schema = CursorPage().get_paginated_response_schema({"type": "array"})
    assert schema["required"] == ["results", "next_cursor"]
    assert schema["properties"]["next_cursor"]["nullable"] is True
