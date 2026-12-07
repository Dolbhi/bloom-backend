from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import EDITABLE_PLANT_FIELDS, Plant, PlantEdit

FIELD_LIMITS = {"common_name": 80, "scientific_name": 120, "description": 5000}


def months_out(months):
    """[8, 9] -> ["08", "09"]: the zero-padded month strings the API uses everywhere."""
    return [f"{m:02d}" for m in sorted(months or [])]


class PlantSearchSerializer(serializers.ModelSerializer):
    class Meta:
        model = Plant
        fields = ["id", "common_name", "scientific_name", "status"]


class PlantListSerializer(serializers.ModelSerializer):
    flowering_months = serializers.SerializerMethodField()

    class Meta:
        model = Plant
        fields = ["id", "common_name", "scientific_name", "description", "family", "growth_habit",
                  "flowering_months"]

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_flowering_months(self, obj):
        return months_out(obj.flowering_months)


class PlantEditCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = PlantEdit
        fields = ["id", "proposed_changes", "reason", "status", "created_at"]
        read_only_fields = ["id", "status", "created_at"]

    def validate_proposed_changes(self, value):
        if not isinstance(value, dict) or not value:
            raise serializers.ValidationError("Must be a non-empty object.")
        unknown = set(value) - set(EDITABLE_PLANT_FIELDS)
        if unknown:
            raise serializers.ValidationError(
                f"Unknown field(s): {', '.join(sorted(unknown))}. Allowed: {', '.join(EDITABLE_PLANT_FIELDS)}."
            )
        cleaned = {}
        for key, val in value.items():
            if not isinstance(val, str):
                raise serializers.ValidationError(f"{key} must be text.")
            val = val.strip()
            if key == "common_name" and len(val) < 2:
                raise serializers.ValidationError("common_name must be at least 2 characters.")
            if len(val) > FIELD_LIMITS[key]:
                raise serializers.ValidationError(f"{key} must be at most {FIELD_LIMITS[key]} characters.")
            cleaned[key] = val
        return cleaned
