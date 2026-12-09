from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from core.choices import PlantStatus, SubmissionStatus
from core.images import ImageValidationError, validate_and_scrub
from core.params import point
from core.permissions import is_moderator
from core.serializers import (
    ContributorSerializer,
    PhotoCreditSerializer,
    PlantMiniSerializer,
    PlantMiniStatusSerializer,
    ReviewMiniSerializer,
)
from core.storage import content_type_for_key, get_storage, key_belongs_to, photo_url
from moderation.models import ReputationEvent, Review
from moderation.services import add_reputation
from plants.models import Plant

from .matching import find_group_submission
from .models import MAX_WINDOW_DAYS, Submission, SubmissionPhoto, SubmissionReport


def with_latest_review(queryset):
    """Prefetch reviews newest-first so `latest_review` doesn't cost one query per row."""
    return queryset.prefetch_related(
        Prefetch("reviews", queryset=Review.objects.order_by("-created_at"), to_attr="ordered_reviews"),
        Prefetch("photos", queryset=SubmissionPhoto.objects.order_by("position", "created_at"), to_attr="ordered_photos"),
    )


def latest_review_of(submission):
    reviews = getattr(submission, "ordered_reviews", None)
    if reviews is None:
        reviews = list(submission.reviews.order_by("-created_at")[:1])
    return ReviewMiniSerializer(reviews[0]).data if reviews else None


# --- Read shapes ------------------------------------------------------------

class SubmissionPhotoReadSerializer(serializers.Serializer):
    id = serializers.UUIDField(allow_null=True)
    photo_url = serializers.URLField(allow_null=True)
    thumbnail_url = serializers.URLField(allow_null=True)
    created_at = serializers.DateTimeField()


class SubmissionPhotosMixin:
    def _photos_for(self, obj):
        photos = getattr(obj, "ordered_photos", None)
        if photos is None:
            photos = list(obj.photos.all())
        return photos

    @extend_schema_field(serializers.IntegerField())
    def get_contributor_count(self, obj):
        """Distinct users who uploaded a photo to this sighting, including the submitter.

        For submissions predating SubmissionPhoto, the submitter is the implicit uploader
        of the legacy photo_key. This also keeps count semantics stable for partially
        migrated or test-created submissions that have no photo rows.
        """
        user_ids = {photo.user_id for photo in self._photos_for(obj) if photo.user_id}
        user_ids.add(obj.user_id)
        return len(user_ids)

    @extend_schema_field(SubmissionPhotoReadSerializer(many=True))
    def get_photos(self, obj):
        request = self.context.get("request")
        photos = self._photos_for(obj)
        if not photos:
            # Older rows (and test factories) predate SubmissionPhoto; fall back to the primary key.
            return [{
                "id": None,
                "photo_url": photo_url(obj.photo_key, request, size="normal"),
                "thumbnail_url": photo_url(obj.photo_key, request, size="thumbnail"),
                "created_at": obj.created_at,
            }]
        return [{
            "id": photo.id,
            "photo_url": photo_url(photo.photo_key, request, size="normal"),
            "thumbnail_url": photo_url(photo.photo_key, request, size="thumbnail"),
            "created_at": photo.created_at,
        } for photo in photos]


class _SubmissionRead(SubmissionPhotosMixin, serializers.ModelSerializer):
    photos = serializers.SerializerMethodField()
    contributor_count = serializers.SerializerMethodField()
    photo_url = serializers.SerializerMethodField()
    thumbnail_url = serializers.SerializerMethodField()
    lat = serializers.FloatField(read_only=True)
    lng = serializers.FloatField(read_only=True)

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_photo_url(self, obj):
        return photo_url(obj.photo_key, self.context.get("request"), size="normal")

    @extend_schema_field(serializers.URLField(allow_null=True))
    def get_thumbnail_url(self, obj):
        return photo_url(obj.photo_key, self.context.get("request"), size="thumbnail")


class MySubmissionSerializer(_SubmissionRead):
    """Profile list: own submissions with status badge + latest reviewer comment."""

    plant = PlantMiniStatusSerializer()
    latest_review = serializers.SerializerMethodField()

    class Meta:
        model = Submission
        fields = ["id", "plant", "photo_url", "thumbnail_url", "photos", "contributor_count", "status", "revision",
                  "lat", "lng", "bloom_start", "bloom_end", "description", "latest_review", "created_at",
                  "updated_at"]

    @extend_schema_field(ReviewMiniSerializer(allow_null=True))
    def get_latest_review(self, obj):
        return latest_review_of(obj)


class GallerySubmissionSerializer(_SubmissionRead):
    """Public sighting card: plant gallery, contributor profile."""

    plant = PlantMiniSerializer()
    contributor = ContributorSerializer(source="user")
    photo_credit = PhotoCreditSerializer(read_only=True, allow_null=True)

    class Meta:
        model = Submission
        fields = ["id", "plant", "photo_url", "thumbnail_url", "photos", "contributor_count", "bloom_start",
                  "bloom_end", "contributor", "photo_credit", "created_at"]


class SubmissionDetailSerializer(_SubmissionRead):
    plant = PlantMiniStatusSerializer()
    contributor = ContributorSerializer(source="user")
    photo_credit = PhotoCreditSerializer(read_only=True, allow_null=True)
    latest_review = serializers.SerializerMethodField()

    class Meta:
        model = Submission
        fields = ["id", "status", "revision", "plant", "photo_url", "thumbnail_url", "photos", "contributor_count",
                  "lat", "lng", "bloom_start", "bloom_end", "description", "contributor", "photo_credit",
                  "latest_review", "created_at", "updated_at"]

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
        # Reuse the user's own pending plant with the same name instead of creating duplicates.
        existing = Plant.objects.filter(
            common_name__iexact=name, status=PlantStatus.PENDING, created_by=user
        ).first()
        return existing or Plant.objects.create(common_name=name, status=PlantStatus.PENDING, created_by=user)

    def _ensure_primary_photo(self, submission):
        if not submission.photos.filter(photo_key=submission.photo_key).exists():
            SubmissionPhoto.objects.create(
                submission=submission,
                user=submission.user,
                photo_key=submission.photo_key,
                position=0,
            )

    def _add_photo(self, submission, photo_key, user):
        self._ensure_primary_photo(submission)
        next_position = (
            submission.photos.order_by("-position").values_list("position", flat=True).first() or 0
        ) + 1
        SubmissionPhoto.objects.get_or_create(
            submission=submission,
            photo_key=photo_key,
            defaults={"user": user, "position": next_position},
        )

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
        plant = validated_data.get("plant")
        name = validated_data.get("new_plant_name")

        # A matching sighting already exists: attach this photo to the earliest one instead
        # of creating another submission (and tell the client via `grouped`/`message`).
        grouped = (
            find_group_submission(lat, lng, plant=plant)
            if plant is not None
            else find_group_submission(lat, lng, name=name)
        )
        if grouped is not None:
            grouped = Submission.objects.select_for_update().select_related("plant").get(pk=grouped.pk)
            self._add_photo(grouped, validated_data["photo_key"], user)
            grouped.save(update_fields=["updated_at"])
            self._publish_plant_for_submission(grouped.plant, grouped)
            grouped._grouped = True
            return grouped

        if plant is None:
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
        SubmissionPhoto.objects.create(
            submission=submission,
            user=user,
            photo_key=validated_data["photo_key"],
            position=0,
        )
        self._publish_plant_for_submission(plant, submission)
        add_reputation(
            user.id,
            settings.BLOOM["REP_SUBMISSION_APPROVED"],
            ReputationEvent.Reason.SUBMISSION_APPROVED,
            submission=submission,
        )
        return submission

    @transaction.atomic
    def update(self, instance, validated_data):
        """Apply edits and publish them as a new revision."""
        user = self.context["request"].user
        old_photo_key = instance.photo_key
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
        if instance.photo_key != old_photo_key:
            primary = instance.photos.order_by("position", "created_at").first()
            if primary is None:
                SubmissionPhoto.objects.create(
                    submission=instance,
                    user=instance.user,
                    photo_key=instance.photo_key,
                    position=0,
                )
            else:
                primary.photo_key = instance.photo_key
                primary.save(update_fields=["photo_key"])
        self._publish_plant_for_submission(instance.plant, instance)
        # Award the approval reputation at most once per submission. A submission can be
        # edited and republished after changes are requested; re-awarding on every save
        # would let the contributor inflate their score by repeatedly resubmitting.
        already_awarded = ReputationEvent.objects.filter(
            user=instance.user,
            submission=instance,
            reason=ReputationEvent.Reason.SUBMISSION_APPROVED,
        ).exists()
        if not already_awarded:
            add_reputation(
                user.id,
                settings.BLOOM["REP_SUBMISSION_APPROVED"],
                ReputationEvent.Reason.SUBMISSION_APPROVED,
                submission=instance,
            )
        return instance


class SubmissionCreatedSerializer(SubmissionPhotosMixin, serializers.ModelSerializer):
    plant = PlantMiniStatusSerializer()
    photos = serializers.SerializerMethodField()
    grouped = serializers.SerializerMethodField()
    message = serializers.SerializerMethodField()

    class Meta:
        model = Submission
        fields = ["id", "status", "revision", "plant", "photos", "grouped", "message", "created_at"]

    @extend_schema_field(serializers.BooleanField())
    def get_grouped(self, obj):
        return bool(getattr(obj, "_grouped", False))

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_message(self, obj):
        if not getattr(obj, "_grouped", False):
            return None
        return f"Your photo was added to an existing sighting of {obj.plant.common_name}."


class SubmissionReportCreateSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=1000, trim_whitespace=True)


class SubmissionReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubmissionReport
        fields = ["id", "status", "weight", "created_at"]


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
