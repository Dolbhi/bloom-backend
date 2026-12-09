from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from core.choices import PlantStatus, SubmissionStatus
from core.images import ImageValidationError, validate_and_scrub
from core.params import point
from core.permissions import is_moderator
from core.serializers import (
    ContributorSerializer,
    PlantMiniSerializer,
    PlantMiniStatusSerializer,
    ReviewMiniSerializer,
)
from core.storage import content_type_for_key, get_storage, key_belongs_to, photo_url
from moderation.models import ReputationEvent, Review
from moderation.services import add_reputation
from plants.models import Plant
from specimens.grouping import find_named_specimen, prune_if_empty, specimen_for
from specimens.models import Specimen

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
    specimen_id = serializers.UUIDField(read_only=True, allow_null=True)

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
        fields = ["id", "plant", "specimen_id", "photo_url", "thumbnail_url", "photos", "contributor_count", "status",
                  "revision", "lat", "lng", "observed_at", "bloom_start", "bloom_end", "description", "latest_review",
                  "created_at", "updated_at"]

    @extend_schema_field(ReviewMiniSerializer(allow_null=True))
    def get_latest_review(self, obj):
        return latest_review_of(obj)


class GallerySubmissionSerializer(_SubmissionRead):
    """Public sighting card: plant gallery, contributor profile."""

    plant = PlantMiniSerializer()
    contributor = ContributorSerializer(source="user")

    class Meta:
        model = Submission
        fields = ["id", "plant", "specimen_id", "photo_url", "thumbnail_url", "photos", "contributor_count",
                  "observed_at", "bloom_start", "bloom_end", "contributor", "created_at"]


class SubmissionDetailSerializer(_SubmissionRead):
    plant = PlantMiniStatusSerializer()
    contributor = ContributorSerializer(source="user")
    latest_review = serializers.SerializerMethodField()

    class Meta:
        model = Submission
        fields = ["id", "status", "revision", "plant", "specimen_id", "photo_url", "thumbnail_url", "photos",
                  "contributor_count", "lat", "lng", "observed_at", "bloom_start", "bloom_end", "description",
                  "contributor", "latest_review", "created_at", "updated_at"]

    @extend_schema_field(ReviewMiniSerializer(allow_null=True))
    def get_latest_review(self, obj):
        user = self.context["request"].user
        # Reviewer comments are for the contributor (and moderators), not the public
        if user.is_authenticated and (obj.user_id == user.id or is_moderator(user)):
            return latest_review_of(obj)
        return None


# --- Write ------------------------------------------------------------------

OBSERVED_AT_LEEWAY_MINUTES = 10


class SubmissionWriteSerializer(serializers.Serializer):
    """POST /submissions (create) and PATCH /submissions/{id} (edit + resubmit, partial).

    Every create adds a new row to the submission log. The backend links it to a specimen
    (physical plant): the one the user picked with `specimen_id`, or else the nearest
    specimen of the same species within SPECIMEN_RADIUS_M, or else a new one.
    """

    plant_id = serializers.UUIDField(required=False)
    new_plant_name = serializers.CharField(required=False, max_length=80)
    specimen_id = serializers.UUIDField(required=False)
    photo_key = serializers.CharField(max_length=255)
    lat = serializers.FloatField(min_value=-90, max_value=90, required=False)
    lng = serializers.FloatField(min_value=-180, max_value=180, required=False)
    observed_at = serializers.DateTimeField(required=False)
    bloom_start = serializers.DateField()
    bloom_end = serializers.DateField()
    description = serializers.CharField(required=False, allow_blank=True, max_length=2000)

    def validate_new_plant_name(self, value):
        value = " ".join(value.split())
        if len(value) < 2:
            raise serializers.ValidationError("Plant name must be at least 2 characters.")
        return value

    def validate_observed_at(self, value):
        # A little leeway for phone clocks that run fast.
        if value > timezone.now() + timedelta(minutes=OBSERVED_AT_LEEWAY_MINUTES):
            raise serializers.ValidationError("Observation time can't be in the future.")
        return value

    def validate(self, attrs):
        user = self.context["request"].user
        instance = self.instance

        # Plant: exactly one of plant_id / new_plant_name / specimen_id's plant (on edit: at most one)
        has_id, has_name, has_specimen = "plant_id" in attrs, "new_plant_name" in attrs, "specimen_id" in attrs
        if has_id and has_name:
            raise serializers.ValidationError({"plant_id": ["Send plant_id or new_plant_name, not both."]})
        if has_specimen and has_name:
            raise serializers.ValidationError({"specimen_id": ["Send specimen_id or new_plant_name, not both."]})
        if instance is None and not (has_id or has_name or has_specimen):
            raise serializers.ValidationError(
                {"plant_id": ["Pick a plant (plant_id), a plant on the map (specimen_id) or type a new name "
                              "(new_plant_name)."]}
            )
        if has_id:
            plant = Plant.objects.filter(pk=attrs["plant_id"]).first()
            if plant is None or not plant.visible_to(user):
                raise serializers.ValidationError({"plant_id": ["Plant not found."]})
            attrs["plant"] = plant
        if has_specimen:
            specimen = Specimen.objects.select_related("plant").filter(pk=attrs["specimen_id"]).first()
            if specimen is None or not specimen.plant.visible_to(user):
                raise serializers.ValidationError({"specimen_id": ["Specimen not found."]})
            if has_id and specimen.plant_id != attrs["plant"].id:
                raise serializers.ValidationError({"specimen_id": ["This specimen is a different plant."]})
            attrs["specimen"] = specimen
            attrs["plant"] = specimen.plant

        # Location: both or neither. Required unless a specimen was picked (its anchor is used).
        if ("lat" in attrs) != ("lng" in attrs):
            raise serializers.ValidationError({"lat": ["Send both lat and lng."]})
        if instance is None and "lat" not in attrs and not has_specimen:
            raise serializers.ValidationError({"lat": ["Send lat and lng, or pick a plant on the map (specimen_id)."]})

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
            if Submission.objects.filter(photo_key=key).exists():
                raise serializers.ValidationError({"photo_key": ["This photo was already submitted."]})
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
        specimen = validated_data.get("specimen")
        if "lat" in validated_data:
            location = point(validated_data["lat"], validated_data["lng"])
        else:
            location = specimen.location   # picked from the map: use the specimen's coordinates

        if specimen is not None:
            plant, created = specimen.plant, False
        else:
            plant = validated_data.get("plant")
            if plant is None:
                # A typed name next to an existing plant of that name joins it (no duplicate plant).
                specimen = find_named_specimen(validated_data["new_plant_name"], location)
                plant = specimen.plant if specimen is not None else self._plant_for(validated_data, user)
            if specimen is None:
                specimen, created = specimen_for(plant.id, location)
            else:
                created = False

        already_contributed = Submission.objects.filter(
            specimen=specimen, user=user, status=SubmissionStatus.APPROVED
        ).exists()
        submission = Submission.objects.create(
            user=user,
            plant=plant,
            location=location,
            specimen=specimen,
            specimen_pinned="specimen" in validated_data,
            observed_at=validated_data.get("observed_at") or timezone.now(),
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
        # Reputation once per user per specimen, so re-submitting the same plant can't farm it.
        if not already_contributed:
            add_reputation(
                user.id,
                settings.BLOOM["REP_SUBMISSION_APPROVED"],
                ReputationEvent.Reason.SUBMISSION_APPROVED,
                submission=submission,
            )
        submission._grouped = not created
        return submission

    @transaction.atomic
    def update(self, instance, validated_data):
        """Apply edits and publish them as a new revision."""
        user = self.context["request"].user
        old_photo_key = instance.photo_key
        old_specimen_id = instance.specimen_id
        if "lat" in validated_data:
            instance.location = point(validated_data["lat"], validated_data["lng"])
        if "specimen" in validated_data:
            specimen = validated_data["specimen"]
            instance.specimen, instance.specimen_pinned, instance.plant = specimen, True, specimen.plant
            if "lat" not in validated_data:
                instance.location = specimen.location
        else:
            if "plant" in validated_data or "new_plant_name" in validated_data:
                instance.plant = self._plant_for(validated_data, user)
            if "lat" in validated_data or "plant" in validated_data or "new_plant_name" in validated_data:
                # New place or plant: regroup on save (a user-picked specimen no longer applies).
                instance.specimen, instance.specimen_pinned = None, False
        for field in ("observed_at", "bloom_start", "bloom_end", "description", "photo_key"):
            if field in validated_data:
                setattr(instance, field, validated_data[field])
        instance.status = SubmissionStatus.APPROVED
        instance.revision += 1
        instance.save()
        if instance.specimen_id != old_specimen_id:
            prune_if_empty(old_specimen_id)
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
        # Same rule as create: once per user per specimen, and never twice for one submission.
        already_rewarded = (
            ReputationEvent.objects.filter(
                submission=instance, reason=ReputationEvent.Reason.SUBMISSION_APPROVED
            ).exists()
            or Submission.objects.filter(
                specimen_id=instance.specimen_id, user=user, status=SubmissionStatus.APPROVED
            ).exclude(pk=instance.pk).exists()
        )
        if not already_rewarded:
            add_reputation(
                user.id,
                settings.BLOOM["REP_SUBMISSION_APPROVED"],
                ReputationEvent.Reason.SUBMISSION_APPROVED,
                submission=instance,
            )
        return instance


class SubmissionCreatedSerializer(SubmissionPhotosMixin, serializers.ModelSerializer):
    plant = PlantMiniStatusSerializer()
    specimen_id = serializers.UUIDField(read_only=True)
    photos = serializers.SerializerMethodField()
    grouped = serializers.SerializerMethodField()
    message = serializers.SerializerMethodField()

    class Meta:
        model = Submission
        fields = ["id", "status", "revision", "plant", "specimen_id", "observed_at", "photos", "grouped", "message",
                  "created_at"]

    @extend_schema_field(serializers.BooleanField())
    def get_grouped(self, obj):
        """True when the submission joined a plant already on the map."""
        return bool(getattr(obj, "_grouped", False))

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_message(self, obj):
        if not getattr(obj, "_grouped", False):
            return None
        return f"Your sighting was added to a {obj.plant.common_name} already on the map."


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
