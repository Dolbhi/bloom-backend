"""Small nested serializers reused across apps (kept here to avoid circular imports)."""
from rest_framework import serializers

from .pagination import CursorPagination


class PlantMiniSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    common_name = serializers.CharField()


class PlantMiniStatusSerializer(PlantMiniSerializer):
    status = serializers.CharField()


class ContributorSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    display_name = serializers.CharField(source="public_name")


class ContributorRepSerializer(ContributorSerializer):
    reputation = serializers.IntegerField()


class PhotoCreditSerializer(serializers.Serializer):
    """Credit for an imported photo (AGENTS.md 5.4). Built from ExternalSighting.photo_credit."""

    attribution = serializers.CharField()
    license = serializers.CharField()
    source = serializers.CharField()
    source_url = serializers.URLField(allow_null=True)


class ReviewMiniSerializer(serializers.Serializer):
    decision = serializers.CharField()
    comment = serializers.CharField()
    created_at = serializers.DateTimeField()


def paginate_nested(request, queryset, serializer_class, context, ordering=None):
    """Paginated block inside a bigger response, e.g. the gallery inside plant details."""
    paginator = CursorPagination()
    if ordering:
        paginator.ordering = ordering
    page = paginator.paginate_queryset(queryset, request)
    data = serializer_class(page, many=True, context=context).data
    return {
        "next": paginator.get_next_link(),
        "previous": paginator.get_previous_link(),
        "results": data,
    }
