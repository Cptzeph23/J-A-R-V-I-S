from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.agent.tools.base import ALL_PERMISSIONS
from apps.approvals.models import Approval
from apps.conversations.models import Conversation, Message
from apps.workflows.models import Workflow, WorkflowStep


class ConversationSerializer(serializers.ModelSerializer[Conversation]):
    class Meta:
        model = Conversation
        fields = ["id", "title", "archived_at", "created_at", "updated_at"]
        read_only_fields = fields


class ConversationCreateSerializer(serializers.Serializer[Any]):
    title = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


class MessageSerializer(serializers.ModelSerializer[Message]):
    class Meta:
        model = Message
        fields = ["id", "conversation", "role", "content", "source", "status", "created_at"]
        read_only_fields = fields


class MessageCreateSerializer(serializers.Serializer[Any]):
    content = serializers.CharField(trim_whitespace=True, allow_blank=False)
    source = serializers.ChoiceField(choices=["text", "voice"], default="text")  # type: ignore[assignment]


class StepSerializer(serializers.ModelSerializer[WorkflowStep]):
    class Meta:
        model = WorkflowStep
        fields = ["seq", "tool_name", "args", "state", "error_code", "started_at", "finished_at"]
        read_only_fields = fields


class WorkflowSerializer(serializers.ModelSerializer[Workflow]):
    tokens = serializers.IntegerField(read_only=True)
    answer_message_id = serializers.UUIDField(read_only=True)

    class Meta:
        model = Workflow
        fields = [
            "id",
            "conversation",
            "state",
            "origin",
            "tainted",
            "goal",
            "llm_turns",
            "tokens",
            "error_code",
            "error_message",
            "answer_message_id",
            "cancel_requested_at",
            "created_at",
            "started_at",
            "finished_at",
        ]
        read_only_fields = fields


class WorkflowDetailSerializer(WorkflowSerializer):
    steps = StepSerializer(many=True, read_only=True)

    class Meta(WorkflowSerializer.Meta):
        fields = [*WorkflowSerializer.Meta.fields, "steps"]
        read_only_fields = fields


class ApprovalSerializer(serializers.ModelSerializer[Approval]):
    class Meta:
        model = Approval
        fields = [
            "id",
            "workflow",
            "tool_name",
            "action_payload",
            "payload_sha256",
            "destination_summary",
            "tainted",
            "state",
            "expires_at",
            "decided_at",
            "created_at",
        ]
        read_only_fields = fields


class ApprovalDecisionSerializer(serializers.Serializer[Any]):
    decision = serializers.ChoiceField(choices=["approve", "reject"])
    payload_sha256 = serializers.RegexField(r"^[0-9a-fA-F]{64}$", required=False, default="")
    confirmation = serializers.ChoiceField(choices=["tap", "voice"], default="tap")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["decision"] == "approve" and not attrs["payload_sha256"]:
            raise serializers.ValidationError(
                {"payload_sha256": ["Required to approve: echo the hash shown on the approval."]}
            )
        return attrs


class AgentSettingsSerializer(serializers.Serializer[Any]):
    granted_permissions = serializers.ListField(
        child=serializers.ChoiceField(choices=sorted(ALL_PERMISSIONS)), allow_empty=True
    )
