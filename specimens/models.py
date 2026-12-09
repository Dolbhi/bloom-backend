"""
Where plants are on the map.

* ``Specimen``: one physical plant at one spot (e.g. "the Golden Wattle at the park gate").
  Its location is an anchor point that does not move. Everything observed within
  ``SPECIMEN_RADIUS_M`` of the anchor, for the same species, belongs to it.
* ``ExternalSighting``: a sighting copied from an open data source (iNaturalist). Kept in its
  own table, apart from users' submissions, and used as the baseline when we have no
  community data for a specimen yet.

User submissions stay in ``submissions.Submission`` (the log of everything users sent). Both
logs point at a specimen; ``specimens.grouping`` decides which one.
"""
import uuid

from django.contrib.gis.db import models as gis
from django.contrib.postgres.indexes import GistIndex
from django.db import models, transaction
from django.db.models import F, Q

from core.choices import ExternalSource


class Specimen(models.Model):
    """One physical plant at one spot. Groups submissions and external sightings of one species."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plant = models.ForeignKey("plants.Plant", on_delete=models.CASCADE, related_name="specimens")
    # ⚠️ Longitude first: Point(lng, lat). The anchor is where the specimen was first seen;
    # it is not averaged, so grouping can't drift (see 10-specimens-and-map.md, known edge cases).
    location = gis.PointField(geography=True, srid=4326, spatial_index=False)
    # Set by a moderator after splitting or merging by hand: regroup_specimens leaves the
    # specimen and its current members alone. New sightings nearby can still join it.
    locked = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            GistIndex(fields=["location"], name="specimen_location_idx"),
            models.Index(fields=["plant"], name="specimen_plant_idx"),
        ]

    def __str__(self):
        return f"{self.plant} at {self.lat:.5f},{self.lng:.5f}"

    @property
    def lat(self):
        return self.location.y

    @property
    def lng(self):
        return self.location.x


class ExternalSighting(models.Model):
    """A sighting imported from an open data source. Baseline data for the map and predictions."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plant = models.ForeignKey("plants.Plant", on_delete=models.CASCADE, related_name="external_sightings")
    specimen = models.ForeignKey(
        Specimen, null=True, blank=True, on_delete=models.SET_NULL, related_name="external_sightings"
    )
    location = gis.PointField(geography=True, srid=4326, spatial_index=False)
    # When the plant was seen. Sources usually give only a date; it is stored at midday local time.
    observed_at = models.DateTimeField()
    # Sources give one date, but bloom maths needs a window: one is centred on the observation.
    bloom_start = models.DateField()
    bloom_end = models.DateField()
    source = models.CharField(max_length=20, choices=ExternalSource.choices)
    source_id = models.CharField(max_length=64)
    source_url = models.URLField(max_length=255, blank=True, default="")
    # The photo is copied into our storage. Its licence usually requires showing the attribution.
    photo_key = models.CharField(max_length=255, blank=True, default="")
    photo_license = models.CharField(max_length=20, blank=True, default="")
    photo_attribution = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["source", "source_id"], name="external_sighting_source_id_uq"),
            models.CheckConstraint(condition=Q(source__in=ExternalSource.values), name="external_sighting_source_valid"),
            models.CheckConstraint(condition=Q(bloom_end__gte=F("bloom_start")), name="external_sighting_window_order"),
        ]
        indexes = [
            GistIndex(fields=["location"], name="external_sighting_location_idx"),
            models.Index(fields=["specimen", "-observed_at"], name="external_sighting_specimen_idx"),
            models.Index(fields=["plant"], name="external_sighting_plant_idx"),
        ]

    def __str__(self):
        return f"{self.source} {self.source_id}: {self.plant}"

    def save(self, *args, **kwargs):
        if self.specimen_id is None and self.location is not None and self.plant_id is not None:
            from .grouping import specimen_for

            # One transaction, so the plant's grouping lock is held until this row is saved.
            with transaction.atomic():
                self.specimen, _ = specimen_for(self.plant_id, self.location)
                super().save(*args, **kwargs)
            return
        super().save(*args, **kwargs)

    @property
    def lat(self):
        return self.location.y

    @property
    def lng(self):
        return self.location.x

    @property
    def photo_credit(self):
        """Credit to show with the photo (AGENTS.md 5.4)."""
        return {
            "attribution": self.photo_attribution,
            "license": self.photo_license,
            "source": self.source,
            "source_url": self.source_url or None,
        }
