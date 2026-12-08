"""
Per-specimen summary used by the map and the specimen detail screen.

A specimen's "current bloom" comes from its latest observation (by ``observed_at``):
community submissions first; imported external sightings only when no approved
submission exists yet (the baseline/fallback). Everything is computed in SQL from the logs,
so hiding or removing a submission changes the map immediately.
"""
from django.db.models import Count, Exists, IntegerField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce

from core.choices import DataSource, PlantStatus, SubmissionStatus
from submissions.models import Submission

from .models import ExternalSighting, Specimen


def _approved_submissions():
    return Submission.objects.filter(specimen=OuterRef("pk"), status=SubmissionStatus.APPROVED)


def _external_sightings():
    return ExternalSighting.objects.filter(specimen=OuterRef("pk"))


def _count(queryset):
    return Coalesce(
        Subquery(queryset.order_by().values("specimen").annotate(n=Count("id")).values("n")[:1],
                 output_field=IntegerField()),
        Value(0),
    )


def with_summary(queryset):
    """Annotate specimens with their current bloom, latest observation, photo and counts."""
    subs = _approved_submissions().order_by("-observed_at", "-created_at")
    exts = _external_sightings().order_by("-observed_at", "-created_at")

    def latest(field):
        return Coalesce(Subquery(subs.values(field)[:1]), Subquery(exts.values(field)[:1]))

    return queryset.annotate(
        has_community=Exists(_approved_submissions()),
        has_external=Exists(_external_sightings()),
        bloom_start=latest("bloom_start"),
        bloom_end=latest("bloom_end"),
        last_observed_at=latest("observed_at"),
        latest_photo_key=latest("photo_key"),
        latest_external_id=Subquery(exts.values("id")[:1]),
        submission_count=_count(_approved_submissions()),
        external_count=_count(_external_sightings()),
    )


def visible_specimens():
    """Specimens shown publicly: an approved plant with at least one public observation."""
    specimens = Specimen.objects.filter(plant__status=PlantStatus.APPROVED)
    return with_summary(specimens).filter(Q(has_community=True) | Q(has_external=True))


def data_source(specimen):
    return DataSource.COMMUNITY if specimen.has_community else DataSource.EXTERNAL
