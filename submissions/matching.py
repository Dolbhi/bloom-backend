"""Find the earliest sighting a new photo should be grouped into.

Two records are considered the same sighting when their plant names match and both
coordinates are within ``PLANT_MATCH_DEGREES`` of each other. The first such record
(by ``created_at``) owns the sighting; later photos are attached to it.
"""
from django.conf import settings
from django.contrib.gis.geos import Polygon
from django.db.models import Q

from core.choices import PlantStatus, SubmissionStatus

from .models import Submission


def _plant_name_q(plant):
    query = Q(plant__common_name__iexact=plant.common_name)
    if plant.scientific_name:
        # When both records know the botanical name it must agree; an unknown name is not a conflict.
        query &= (
            Q(plant__scientific_name__isnull=True)
            | Q(plant__scientific_name="")
            | Q(plant__scientific_name__iexact=plant.scientific_name)
        )
    return query


def find_group_submission(lat, lng, plant=None, name=None):
    """Return the earliest public submission matching this plant/location, or None."""
    tolerance = settings.BLOOM["PLANT_MATCH_DEGREES"]
    box = Polygon.from_bbox((lng - tolerance, lat - tolerance, lng + tolerance, lat + tolerance))
    box.srid = 4326

    submissions = Submission.objects.filter(
        status=SubmissionStatus.APPROVED,
        plant__status=PlantStatus.APPROVED,
        location__intersects=box,
    ).select_related("plant")

    if plant is not None:
        submissions = submissions.filter(_plant_name_q(plant))
    else:
        submissions = submissions.filter(
            Q(plant__common_name__iexact=name) | Q(plant__scientific_name__iexact=name)
        )

    return submissions.order_by("created_at", "id").first()
