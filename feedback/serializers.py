from rest_framework import serializers

from .models import MESSAGE_MAX, RATING_MAX, RATING_MIN, Feedback


class FeedbackCreateSerializer(serializers.ModelSerializer):
    rating = serializers.IntegerField(
        min_value=RATING_MIN, max_value=RATING_MAX, required=False, allow_null=True
    )
    message = serializers.CharField(max_length=MESSAGE_MAX, required=False, allow_blank=True, default="")

    class Meta:
        model = Feedback
        fields = ["kind", "rating", "area", "message", "device_id", "platform", "app_version"]
        extra_kwargs = {
            "area": {"required": False},
            "device_id": {"required": False, "allow_null": True},
            "platform": {"required": False, "allow_blank": True},
            "app_version": {"required": False, "allow_blank": True},
        }

    def validate(self, attrs):
        if not attrs.get("message") and attrs.get("rating") is None:
            raise serializers.ValidationError({"message": ["Write a comment or give a rating."]})
        return attrs


class FeedbackCreatedSerializer(serializers.ModelSerializer):
    class Meta:
        model = Feedback
        fields = ["id", "created_at"]


class FeedbackSummaryEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = Feedback
        fields = ["id", "kind", "rating", "area", "message", "created_at"]


class FeedbackSummarySerializer(serializers.Serializer):
    """Documents the response of GET /feedback/summary (built by hand in the view)."""

    event = serializers.CharField(allow_null=True)
    total = serializers.IntegerField()
    rating_count = serializers.IntegerField()
    average_rating = serializers.FloatField(allow_null=True)
    by_kind = serializers.DictField(child=serializers.IntegerField())
    by_area = serializers.DictField(child=serializers.IntegerField())
    latest = FeedbackSummaryEntrySerializer(many=True)
