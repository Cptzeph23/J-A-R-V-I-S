from __future__ import annotations

from rest_framework import serializers


class CalendarEventSerializer(serializers.Serializer[dict[str, object]]):
    id = serializers.UUIDField()
    title = serializers.CharField()
    location = serializers.CharField()
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    all_day = serializers.BooleanField()
    timezone = serializers.CharField()
    status = serializers.CharField()
    blocks_time = serializers.BooleanField()
    self_response = serializers.CharField()
    is_organizer = serializers.BooleanField()
    attendee_count = serializers.IntegerField()
    repeating = serializers.BooleanField()
    version = serializers.CharField()


class EventRangeSerializer(serializers.Serializer[dict[str, object]]):
    available = serializers.BooleanField()
    reason = serializers.CharField(allow_null=True)
    timezone = serializers.CharField()
    data_as_of = serializers.DateTimeField(allow_null=True)
    events = CalendarEventSerializer(many=True)
