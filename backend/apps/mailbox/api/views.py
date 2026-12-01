from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotAuthenticated, ValidationError
from rest_framework.generics import GenericAPIView
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.models import User
from apps.common.pagination import CursorPage
from apps.mailbox.models import MailMessage

from .serializers import MailMessageSerializer

_FILTERS = {"unread": "is_unread", "needs_reply": "needs_reply", "important": "is_important"}
_BOOL = {"true": True, "false": False}


class MailMessageListView(GenericAPIView):  # type: ignore[type-arg]
    serializer_class = MailMessageSerializer
    pagination_class = CursorPage

    @extend_schema(
        operation_id="mail_messages_list",
        tags=["mail"],
        parameters=[
            OpenApiParameter("unread", OpenApiTypes.BOOL),
            OpenApiParameter("needs_reply", OpenApiTypes.BOOL),
            OpenApiParameter("important", OpenApiTypes.BOOL),
            OpenApiParameter("category", OpenApiTypes.STR),
        ],
        responses={200: MailMessageSerializer(many=True)},
        description="Synced mail metadata, newest first. Bodies are never stored; subjects are "
        "decrypted for the owner only.",
    )
    def get(self, request: Request) -> Response:
        user = request.user
        if not isinstance(user, User):
            raise NotAuthenticated()
        queryset = MailMessage.objects.for_owner(user)
        for param, field in _FILTERS.items():
            raw = request.query_params.get(param)
            if raw is not None:
                if raw.lower() not in _BOOL:
                    raise ValidationError({param: ["Use true or false."]})
                queryset = queryset.filter(**{field: _BOOL[raw.lower()]})
        if category := request.query_params.get("category"):
            queryset = queryset.filter(category=category)
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(MailMessageSerializer(page, many=True).data)
