"""Find the existing plant a new sighting belongs to (issue #34)."""
from django.conf import settings
from django.contrib.gis.geos import Polygon
from django.db.models import Q

from core.choices import PlantStatus, SubmissionStatus
from submissions.models import Submission


def _scientific_name_filter(scientific_name):
    """Match the scientific name only when the caller supplied one."""
    scientific_name = (scientific_name or "").strip()
    if not scientific_name:
        return Q()
    return Q(plant__scientific_name__iexact=scientific_name)


def find_existing_plant(common_name, lat, lng, scientific_name=None, user=None):
    """Return the plant of the earliest nearby sighting with the same name, or None.

    A match needs the same common name (case-insensitive) and a sighting whose
    latitude and longitude are both within PLANT_MATCH_DEGREES of the new point.
    Only approved plants, plus the caller's own pending plants, are considered.
    """
    delta = settings.BLOOM["PLANT_MATCH_DEGREES"]
    box = Polygon.from_bbox((
        max(-180, lng - delta),
        max(-90, lat - delta),
        min(180, lng + delta),
        min(90, lat + delta),
    ))
    box.srid = 4326

    visible = Q(plant__status=PlantStatus.APPROVED)
    if user is not None and user.is_authenticated:
        visible |= Q(plant__created_by=user)

    submission = (
        Submission.objects.filter(
            visible,
            plant__common_name__iexact=" ".join(common_name.split()),
            location__intersects=box,
        )
        .filter(_scientific_name_filter(scientific_name))
        .exclude(status__in=(SubmissionStatus.REJECTED, SubmissionStatus.REMOVED))
        .select_related("plant")
        .order_by("created_at", "id")
        .first()
    )
    return submission.plant if submission else None
