"""Owner-scoping primitives for DRF views."""

from __future__ import annotations

from typing import Any

from django.http import Http404
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView


class IsObjectOwner(BasePermission):
    """Object-level defence in depth behind queryset scoping.

    A mismatch raises 404 rather than 403 so the existence of another owner's object is
    never confirmed. Objects without an `owner_id` are denied (fail closed).
    """

    def has_object_permission(self, request: Request, view: APIView, obj: Any) -> bool:
        user = request.user
        owner_id = getattr(obj, "owner_id", None)
        if user is None or owner_id is None or owner_id != user.pk:
            raise Http404
        return True


class OwnerScopedQuerysetMixin:
    """Mixin for GenericAPIView subclasses: only the caller's rows are ever visible.

    Put it before the DRF view class: `class V(OwnerScopedQuerysetMixin, ListAPIView)`.
    """

    def get_queryset(self) -> Any:
        queryset = super().get_queryset()  # type: ignore[misc]
        return queryset.for_owner(self.request.user)  # type: ignore[attr-defined]
