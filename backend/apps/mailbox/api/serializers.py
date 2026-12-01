from __future__ import annotations

from rest_framework import serializers

from apps.common import secretbox
from apps.mailbox.models import MailMessage


class MailMessageSerializer(serializers.ModelSerializer[MailMessage]):
    subject = serializers.SerializerMethodField()

    class Meta:
        model = MailMessage
        fields = [
            "id",
            "received_at",
            "subject",
            "labels",
            "is_unread",
            "is_important",
            "needs_reply",
            "category",
            "classification",
        ]
        read_only_fields = fields

    def get_subject(self, obj: MailMessage) -> str:
        try:
            return (
                secretbox.open_sealed(obj.subject_sealed, f"mail.subject:{obj.pk}")
                if obj.subject_sealed
                else ""
            )
        except secretbox.SecretBoxError:
            return ""
