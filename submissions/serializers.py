from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from core.choices import PlantStatus, SubmissionStatus
from core.images import ImageValidationError, validate_and_scrub
from core.params import point
from core.permissions import is_moderator
from core.serializers import ContributorSerializer, PlantMiniSerializer, PlantMiniStatusSerializer, ReviewMiniSerializer
from core.storage import content_type_for_key, get_storage, key_belongs_to, photo_url
from moderation.models import ReputationEvent, Review
from moderation.services import add_reputation
from plants.models import Plant

from .matching import find_matching_submission
from .models import MAX_WINDOW_DAYS, Submission, SubmissionPhoto, SubmissionReport


def with_latest_review(queryset):
    """Prefetch reviews newest-first so `latest_review` doesn't cost one query per row."""
    return queryset.prefetch_related(
        "photos",
        Prefetch("reviews", queryset=Review.objects.order_by("-created_at"), to_attr="ordered_reviews"),
    )


def latest_review_of(submission):
    reviews = getattr(submission, "ordered_reviews", None)
    if reviews is None:
        reviews = list(submission.reviews.order_by("-created_at")[:1])
    return ReviewMiniSerializer(reviews[0]).data if reviews else None


# --- Read shapes ------------------------------------------------------------

class _SubmissionRead(serializers.ModelSerializer):
    photo_url = serializers.SerializerMethodField()
    thumbnail_url = serializers.SerializerMethodField()
    photos = serializers.SerializerMethodField()
    lat = serializers.FloatField(read_only=True)
    lng = serializers.FloatField(read_only=True)

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_photo_url(self, obj):
        return photo_url(obj.photo_key, self.context.get("request"), size="normal")

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_thumbnail_url(self, obj):
        return photo_url(obj.photo_key, self.context.get("request"), size="thumbnail")

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_photos(self, obj):
        """All photos grouped into this sighting; photo_url/thumbnail_url stay the first one."""
        request = self.context.get("request")
        keys = [photo.photo_key for photo in obj.photos.all()]
        if obj.photo_key and obj.photo_key not in keys:
            # Records created before photos were grouped, and test fixtures, only have photo_key.
            keys.insert(0, obj.photo_key)
        return [
            {"photo_url": photo_url(key, request, size="normal"),
             "thumbnail_url": photo_url(key, request, size="thumbnail")}
            for key in keys
        ]


class MySubmissionSerializer(_SubmissionRead):
    """Profile list: own submissions with status badge + latest reviewer comment."""

    plant = PlantMiniStatusSerializer()
    latest_review = serializers.SerializerMethodField()

    class Meta:
        model = Submission
        fields = ["id", "plant", "photo_url", "thumbnail_url", "photos", "status", "revision", "lat", "lng",
                  "bloom_start", "bloom_end", "description", "latest_review", "created_at", "updated_at"]

    @extend_schema_field(ReviewMiniSerializer(allow_null=True))
    def get_latest_review(self, obj):
        return latest_review_of(obj)


class GallerySubmissionSerializer(_SubmissionRead):
    """Public sighting card: plant gallery, contributor profile."""

    plant = PlantMiniSerializer()
    contributor = ContributorSerializer(source="user")

    class Meta:
        model = Submission
        fields = ["id", "plant", "photo_url", "thumbnail_url", "photos", "bloom_start", "bloom_end", "contributor",
                  "created_at"]


class SubmissionDetailSerializer(_SubmissionRead):
    plant = PlantMiniStatusSerializer()
    contributor = ContributorSerializer(source="user")
    latest_review = serializers.SerializerMethodField()

    class Meta:
        model = Submission
        fields = ["id", "status", "revision", "plant", "photo_url", "thumbnail_url", "photos", "lat", "lng",
                  "bloom_start", "bloom_end", "description", "contributor", "latest_review", "created_at",
                  "updated_at"]

    @extend_schema_field(ReviewMiniSerializer(allow_null=True))
    def get_latest_review(self, obj):
        user = self.context["request"].user
        # Reviewer comments are for the contributor (and moderators), not the public
        if user.is_authenticated and (obj.user_id == user.id or is_moderator(user)):
            return latest_review_of(obj)
        return None


# --- Write ------------------------------------------------------------------

class SubmissionWriteSerializer(serializers.Serializer):
    """POST /submissions (create) and PATCH /submissions/{id} (edit + resubmit, partial)."""

    plant_id = serializers.UUIDField(required=False)
    new_plant_name = serializers.CharField(required=False, max_length=80)
    photo_key = serializers.CharField(max_length=255)
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lng = serializers.FloatField(min_value=-180, max_value=180)
    bloom_start = serializers.DateField()
    bloom_end = serializers.DateField()
    description = serializers.CharField(required=False, allow_blank=True, max_length=2000)

    def validate_new_plant_name(self, value):
        value = " ".join(value.split())
        if len(value) < 2:
            raise serializers.ValidationError("Plant name must be at least 2 characters.")
        return value

    def validate(self, attrs):
        user = self.context["request"].user
        instance = self.instance

        # Plant: exactly one of plant_id / new_plant_name (on edit: at most one)
        has_id, has_name = "plant_id" in attrs, "new_plant_name" in attrs
        if has_id and has_name:
            raise serializers.ValidationError({"plant_id": ["Send plant_id or new_plant_name, not both."]})
        if instance is None and not (has_id or has_name):
            raise serializers.ValidationError({"plant_id": ["Pick a plant (plant_id) or type a new name (new_plant_name)."]})
        if has_id:
            plant = Plant.objects.filter(pk=attrs["plant_id"]).first()
            if plant is None or not plant.visible_to(user):
                raise serializers.ValidationError({"plant_id": ["Plant not found."]})
            attrs["plant"] = plant

        # Location: both or neither when editing
        if instance is not None and (("lat" in attrs) != ("lng" in attrs)):
            raise serializers.ValidationError({"lat": ["Send both lat and lng."]})

        # Bloom window
        start = attrs.get("bloom_start", getattr(instance, "bloom_start", None))
        end = attrs.get("bloom_end", getattr(instance, "bloom_end", None))
        if start and end:
            if end < start:
                raise serializers.ValidationError({"bloom_end": ["Bloom end must be on or after bloom start."]})
            if (end - start).days > MAX_WINDOW_DAYS:
                raise serializers.ValidationError({"bloom_end": [f"Bloom window can be at most {MAX_WINDOW_DAYS} days."]})

        # Photo: issued to this user and actually uploaded
        key = attrs.get("photo_key")
        if key is not None and not (instance is not None and key == instance.photo_key):
            if not key_belongs_to(key, user.id):
                raise serializers.ValidationError({"photo_key": ["This photo key was not issued to you."]})
            storage = get_storage()
            if not storage.exists(key):
                raise serializers.ValidationError({"photo_key": ["Photo not found in storage. Upload it first."]})
            if storage.size(key) > settings.PHOTO_MAX_BYTES:
                raise serializers.ValidationError({"photo_key": ["Photo is larger than the size limit."]})
            try:
                cleaned = validate_and_scrub(storage.read(key), key)
            except ImageValidationError as exc:
                raise serializers.ValidationError({"photo_key": [str(exc)]}) from exc
            if len(cleaned) > settings.PHOTO_MAX_BYTES:
                raise serializers.ValidationError({"photo_key": ["Photo is larger than the size limit."]})
            storage.write(key, cleaned, content_type=content_type_for_key(key))
        return attrs

    def _plant_for(self, attrs, user):
        if "plant" in attrs:
            return attrs["plant"]
        name = attrs["new_plant_name"]
        # Reuse the user's own pending plant with the same name instead of creating duplicates
        existing = Plant.objects.filter(
            common_name__iexact=name, status=PlantStatus.PENDING, created_by=user
        ).first()
        return existing or Plant.objects.create(common_name=name, status=PlantStatus.PENDING, created_by=user)

    def _publish_plant_for_submission(self, plant, submission):
        plant = Plant.objects.select_for_update().get(pk=plant.pk)
        fields = []
        if plant.status == PlantStatus.PENDING:
            plant.status = PlantStatus.APPROVED
            fields.append("status")
        if plant.hero_submission_id is None:
            plant.hero_submission = submission
            fields.append("hero_submission")
        if fields:
            plant.save(update_fields=fields + ["updated_at"])
        submission.plant = plant

    @transaction.atomic
    def create(self, validated_data):
        user = self.context["request"].user
        lat, lng = validated_data["lat"], validated_data["lng"]

        # If this is another photo of the same plant at the same place, add it to
        # the oldest matching sighting instead of creating a new record.
        match = find_matching_submission(
            plant=validated_data.get("plant"),
            plant_name=validated_data.get("new_plant_name"),
            lat=lat,
            lng=lng,
        )
        if match is not None:
            if not match.photos.exists():
                SubmissionPhoto.objects.create(submission=match, photo_key=match.photo_key, position=0)
            _, created = SubmissionPhoto.objects.get_or_create(
                submission=match,
                photo_key=validated_data["photo_key"],
                defaults={"position": match.photos.count()},
            )
            match.grouped = True
            match.grouped_into = match.pk
            if created:
                match.grouping_message = (
                    f"This photo was added to the existing sighting of {match.plant.common_name} nearby."
                )
            else:
                match.grouping_message = (
                    f"This photo is already part of the existing sighting of {match.plant.common_name} nearby."
                )
            return match

        plant = self._plant_for(validated_data, user)
        submission = Submission.objects.create(
            user=user,
            plant=plant,
            location=point(lat, lng),
            bloom_start=validated_data["bloom_start"],
            bloom_end=validated_data["bloom_end"],
            description=validated_data.get("description", ""),
            photo_key=validated_data["photo_key"],
            status=SubmissionStatus.APPROVED,
        )
        SubmissionPhoto.objects.create(submission=submission, photo_key=submission.photo_key, position=0)
        self._publish_plant_for_submission(plant, submission)
        add_reputation(
            user.id,
            settings.BLOOM["REP_SUBMISSION_APPROVED"],
            ReputationEvent.Reason.SUBMISSION_APPROVED,
            submission=submission,
        )
        submission.grouped = False
        submission.grouped_into = None
        submission.grouping_message = None
        return submission

    @transaction.atomic
    def update(self, instance, validated_data):
        """Apply edits and publish them as a new revision."""
        user = self.context["request"].user
        if "plant" in validated_data or "new_plant_name" in validated_data:
            instance.plant = self._plant_for(validated_data, user)
        if "lat" in validated_data:
            instance.location = point(validated_data["lat"], validated_data["lng"])
        for field in ("bloom_start", "bloom_end", "description", "photo_key"):
            if field in validated_data:
                setattr(instance, field, validated_data[field])
        instance.status = SubmissionStatus.APPROVED
        instance.revision += 1
        instance.save()
        if "photo_key" in validated_data:
            primary = instance.photos.order_by("position", "created_at").first()
            if primary is None:
                SubmissionPhoto.objects.create(submission=instance, photo_key=instance.photo_key, position=0)
            elif primary.photo_key != instance.photo_key:
                primary.photo_key = instance.photo_key
                primary.save(update_fields=["photo_key"])
        self._publish_plant_for_submission(instance.plant, instance)
        add_reputation(
            user.id,
            settings.BLOOM["REP_SUBMISSION_APPROVED"],
            ReputationEvent.Reason.SUBMISSION_APPROVED,
            submission=instance,
        )
        return instance


class SubmissionCreatedSerializer(serializers.ModelSerializer):
    plant = PlantMiniStatusSerializer()
    grouped = serializers.SerializerMethodField()
    grouped_into = serializers.SerializerMethodField()
    message = serializers.SerializerMethodField()

    class Meta:
        model = Submission
        fields = ["id", "status", "revision", "plant", "created_at", "grouped", "grouped_into", "message"]

    @extend_schema_field(serializers.BooleanField())
    def get_grouped(self, obj):
        return bool(getattr(obj, "grouped", False))

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_grouped_into(self, obj):
        return getattr(obj, "grouped_into", None)

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_message(self, obj):
        return getattr(obj, "grouping_message", None)


class SubmissionReportCreateSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=1000, trim_whitespace=True)


class SubmissionReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubmissionReport
        fields = ["id", "status", "created_at"]


# --- Uploads ----------------------------------------------------------------

class PresignRequestSerializer(serializers.Serializer):
    content_type = serializers.ChoiceField(choices=list(settings.PHOTO_ALLOWED_TYPES))
    size_bytes = serializers.IntegerField(min_value=1)

    def validate_size_bytes(self, value):
        if value > settings.PHOTO_MAX_BYTES:
            raise serializers.ValidationError(f"Photo must be at most {settings.PHOTO_MAX_BYTES // (1024 * 1024)} MB.")
        return value


class PresignResponseSerializer(serializers.Serializer):
    upload_url = serializers.URLField()
    photo_key = serializers.CharField()
    expires_in = serializers.IntegerField()
    method = serializers.CharField()
    headers = serializers.DictField(child=serializers.CharField())
