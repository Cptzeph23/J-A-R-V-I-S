"""Conversations and their messages. Messages carry text only; tool traffic lives in workflows."""

from __future__ import annotations

from django.db import models

from apps.common.models import OwnedModel


class MessageRole(models.TextChoices):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM_NOTE = "system_note"


class MessageSource(models.TextChoices):
    TEXT = "text"
    VOICE = "voice"


class MessageStatus(models.TextChoices):
    COMPLETE = "complete"
    FAILED = "failed"


class Conversation(OwnedModel):
    title = models.CharField(max_length=200, blank=True, default="")
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "conversations"
        indexes = [models.Index(fields=["owner", "-updated_at"], name="conv_owner_updated_idx")]

    def __str__(self) -> str:
        return self.title or str(self.pk)


class Message(OwnedModel):
    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="messages"
    )
    role = models.CharField(max_length=16, choices=MessageRole.choices)
    content = models.TextField()
    source = models.CharField(
        max_length=8, choices=MessageSource.choices, default=MessageSource.TEXT
    )
    status = models.CharField(
        max_length=16, choices=MessageStatus.choices, default=MessageStatus.COMPLETE
    )
    token_usage = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "conversation_messages"
        indexes = [models.Index(fields=["conversation", "created_at"], name="msg_conv_created_idx")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(role__in=MessageRole.values), name="msg_role_valid"
            ),
        ]
