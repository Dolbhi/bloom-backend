"""Response shapes for the map and specimen screens (used for the OpenAPI schema)."""
from rest_framework import serializers

from core.choices import DataSource, GrowthHabit, PlantStatus
from core.serializers import PhotoCreditSerializer
from submissions.serializers import GallerySubmissionSerializer

BLOOM_STATUSES = ["blooming_now", "blooming_soon", "not_blooming"]


class PinPlantSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    common_name = serializers.CharField()
    growth_habit = serializers.ChoiceField(choices=GrowthHabit.choices, allow_null=True)


class SpecimenPlantSerializer(PinPlantSerializer):
    scientific_name = serializers.CharField(allow_null=True)
    status = serializers.ChoiceField(choices=PlantStatus.choices)


class _SpecimenBase(serializers.Serializer):
    id = serializers.UUIDField()
    lat = serializers.FloatField()
    lng = serializers.FloatField()
    data_source = serializers.ChoiceField(choices=DataSource.choices)
    bloom_start = serializers.DateField()
    bloom_end = serializers.DateField()
    bloom_status = serializers.ChoiceField(choices=BLOOM_STATUSES)
    last_observed_at = serializers.DateTimeField()
    submission_count = serializers.IntegerField()
    external_count = serializers.IntegerField()
    thumbnail_url = serializers.URLField(allow_null=True)


class MapPinSerializer(_SpecimenBase):
    plant = PinPlantSerializer()


class MapPinsResponseSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    truncated = serializers.BooleanField()
    results = MapPinSerializer(many=True)


class ExternalSightingSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    lat = serializers.FloatField()
    lng = serializers.FloatField()
    observed_at = serializers.DateTimeField()
    bloom_start = serializers.DateField()
    bloom_end = serializers.DateField()
    photo_url = serializers.URLField(allow_null=True)
    thumbnail_url = serializers.URLField(allow_null=True)
    photo_credit = PhotoCreditSerializer()


class SubmissionPageSerializer(serializers.Serializer):
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = GallerySubmissionSerializer(many=True)


class SpecimenDetailSerializer(_SpecimenBase):
    plant = SpecimenPlantSerializer()
    photo_url = serializers.URLField(allow_null=True)
    photo_credit = PhotoCreditSerializer(allow_null=True)
    submissions = SubmissionPageSerializer()
    external_sightings = ExternalSightingSerializer(many=True)
