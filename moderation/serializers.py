from django.conf import settings
from rest_framework import serializers

from core.choices import Decision

from .models import ModerationLog, Review


class DecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=Decision.choices)
    comment = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)

    def validate(self, attrs):
        if attrs["decision"] == Decision.REQUEST_CHANGES and not attrs.get("comment", "").strip():
            raise serializers.ValidationError({"comment": ["A comment is required when requesting changes."]})
        return attrs


class SubmissionDecisionSerializer(DecisionSerializer):
    decision = serializers.ChoiceField(choices=[Decision.APPROVE, Decision.REMOVE])


class PlantEditDecisionSerializer(DecisionSerializer):
    decision = serializers.ChoiceField(
        choices=[Decision.APPROVE, Decision.REQUEST_CHANGES, Decision.REJECT]
    )


def contributor_block(user):
    return {
        "id": user.id,
        "display_name": user.public_name,
        "reputation": user.reputation,
        # Low reputation -> the app can show a warning so the moderator looks more carefully (F8)
        "low_reputation": user.reputation < settings.BLOOM["LOW_REPUTATION"],
    }


class ReviewHistorySerializer(serializers.ModelSerializer):
    reviewer = serializers.SerializerMethodField()

    class Meta:
        model = Review
        fields = ["id", "decision", "comment", "submission_revision", "reviewer", "created_at"]

    def get_reviewer(self, obj) -> dict:
        return {"id": obj.reviewer_id, "display_name": obj.reviewer.public_name}


class ModerationLogSerializer(serializers.ModelSerializer):
    actor = serializers.SerializerMethodField()
    target_user = serializers.SerializerMethodField()
    submission_id = serializers.UUIDField(read_only=True, allow_null=True)
    plant_edit_id = serializers.UUIDField(read_only=True, allow_null=True)
    report_id = serializers.UUIDField(read_only=True, allow_null=True)
    review_id = serializers.UUIDField(read_only=True, allow_null=True)

    class Meta:
        model = ModerationLog
        fields = [
            "id",
            "actor",
            "action",
            "target_type",
            "target_id",
            "target_user",
            "submission_id",
            "plant_edit_id",
            "report_id",
            "review_id",
            "decision",
            "comment",
            "reason",
            "details",
            "created_at",
        ]

    def get_actor(self, obj) -> dict | None:
        if obj.actor_id is None:
            return None
        return {"id": obj.actor_id, "display_name": obj.actor.public_name}

    def get_target_user(self, obj) -> dict | None:
        if obj.target_user_id is None:
            return None
        return {"id": obj.target_user_id, "display_name": obj.target_user.public_name}
