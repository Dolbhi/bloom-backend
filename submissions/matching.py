"""Find an existing sighting that a newly uploaded photo should be grouped into.

Two photos belong to the same sighting when they name the same plant and both
coordinates are within ``BLOOM["PLANT_MATCH_DEGREES"]`` of each other. The oldest
matching sighting wins so later photos are always added to the first record.
"""
from django.conf import settings
from django.contrib.gis.geos import Polygon
from django.db.models import Q

from core.choices import PlantStatus, SubmissionStatus

from .models import Submission


def _within_tolerance(submission, lat, lng, tolerance):
    return abs(submission.lat - lat) <= tolerance and abs(submission.lng - lng) <= tolerance


def find_matching_submission(*, plant=None, plant_name=None, lat, lng):
    """Return the earliest approved sighting that matches, or ``None``."""
    tolerance = float(settings.BLOOM["PLANT_MATCH_DEGREES"])
    box = Polygon.from_bbox((
        max(-180.0, lng - tolerance),
        max(-90.0, lat - tolerance),
        min(180.0, lng + tolerance),
        min(90.0, lat + tolerance),
    ))
    box.srid = 4326

    candidates = Submission.objects.filter(
        status=SubmissionStatus.APPROVED,
        plant__status=PlantStatus.APPROVED,
        location__intersects=box,
    ).select_related("plant")

    if plant is not None:
        names = Q(plant_id=plant.pk) | Q(plant__common_name__iexact=plant.common_name)
        if plant.scientific_name:
            names |= Q(plant__scientific_name__iexact=plant.scientific_name)
        candidates = candidates.filter(names)
    else:
        name = (plant_name or "").strip()
        if not name:
            return None
        candidates = candidates.filter(
            Q(plant__common_name__iexact=name) | Q(plant__scientific_name__iexact=name)
        )

    for candidate in candidates.order_by("created_at", "id"):
        if _within_tolerance(candidate, lat, lng, tolerance):
            return candidate
    return None
