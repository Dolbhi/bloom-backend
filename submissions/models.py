import uuid

from django.conf import settings
from django.contrib.gis.db import models as gis
from django.contrib.postgres.indexes import GistIndex
from django.db import models
from django.db.models import F, Q

from core.choices import PlantStatus, SubmissionSource, SubmissionStatus
from core.permissions import is_moderator

MAX_WINDOW_DAYS = 366


class Submission(models.Model):
    """One sighting: photo + place + bloom window. Public unless taken down."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="submissions")
    plant = models.ForeignKey("plants.Plant", on_delete=models.RESTRICT, related_name="submissions")
    # ⚠️ Longitude first: Point(lng, lat). geography=True -> distances in metres.
    # The GiST spatial index is declared explicitly in Meta.indexes below.
    location = gis.PointField(geography=True, srid=4326, spatial_index=False)
    bloom_start = models.DateField()
    bloom_end = models.DateField()
    description = models.TextField(blank=True, default="")
    photo_key = models.CharField(max_length=255)
    status = models.CharField(max_length=20, choices=SubmissionStatus.choices, default=SubmissionStatus.APPROVED)
    revision = models.PositiveIntegerField(default=1)
    # Imported sightings (e.g. from iNaturalist) keep their origin, ID and photo credit.
    # The photo licence usually requires showing photo_attribution wherever the photo appears.
    source = models.CharField(max_length=20, choices=SubmissionSource.choices, default=SubmissionSource.USER)
    source_id = models.CharField(max_length=64, null=True, blank=True)
    source_url = models.URLField(max_length=255, blank=True, default="")
    photo_license = models.CharField(max_length=20, blank=True, default="")
    photo_attribution = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "source_id"], condition=Q(source_id__isnull=False), name="submission_source_id_uq"
            ),
            models.CheckConstraint(condition=Q(source__in=SubmissionSource.values), name="submission_source_valid"),
            models.CheckConstraint(condition=Q(bloom_end__gte=F("bloom_start")), name="bloom_window_order"),
            models.CheckConstraint(condition=Q(status__in=SubmissionStatus.values), name="submission_status_valid"),
            models.CheckConstraint(condition=Q(revision__gte=1), name="submission_revision_positive"),
        ]
        indexes = [
            models.Index(fields=["plant"], condition=Q(status="approved"), name="submission_plant_approved_idx"),
            models.Index(fields=["user", "-created_at"], name="submission_user_idx"),
            models.Index(fields=["bloom_start", "bloom_end"], name="submission_bloom_window_idx"),
            models.Index(fields=["status"], name="submission_status_idx"),
            GistIndex(fields=["location"], name="submission_location_idx"),
        ]

    def __str__(self):
        return f"#{self.pk} {self.plant} ({self.status})"

    @property
    def lat(self):
        return self.location.y

    @property
    def lng(self):
        return self.location.x

    @property
    def photo_credit(self):
        """Credit for an imported photo, or None for a user's own upload."""
        if self.source == SubmissionSource.USER:
            return None
        return {
            "attribution": self.photo_attribution,
            "license": self.photo_license,
            "source": self.source,
            "source_url": self.source_url or None,
        }

    def visible_to(self, user):
        """Approved sightings on public plants are public; other records are restricted."""
        if self.status == SubmissionStatus.APPROVED and self.plant.status == PlantStatus.APPROVED:
            return True
        return bool(user and user.is_authenticated and (self.user_id == user.id or is_moderator(user)))


class SubmissionPhoto(models.Model):
    """Every photo attached to a sighting. The first one is also Submission.photo_key."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="photos")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="submission_photos",
    )
    photo_key = models.CharField(max_length=255)
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["submission", "photo_key"],
                name="submission_photo_unique_key",
            ),
        ]
        indexes = [
            models.Index(fields=["submission", "position"], name="submission_photo_order_idx"),
            models.Index(fields=["photo_key"], name="submission_photo_key_idx"),
        ]

    def __str__(self):
        return f"Photo #{self.pk} on submission #{self.submission_id}"


class SubmissionReport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Status(models.TextChoices):
        OPEN = "open"
        DISMISSED = "dismissed"
        REMOVED = "removed"

    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="reports")
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="submission_reports",
    )
    reason = models.CharField(max_length=1000)
    # Reputation snapshot used to prioritize the moderation queue, not to hide submissions.
    weight = models.IntegerField(default=1)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="resolved_submission_reports",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=("open", "dismissed", "removed")),
                name="submission_report_status_valid",
            ),
            models.UniqueConstraint(
                fields=["submission", "reporter"],
                condition=Q(reporter__isnull=False, status="open"),
                name="submission_report_one_open_per_user",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "created_at"], name="submission_report_queue_idx"),
        ]

    def __str__(self):
        return f"Report #{self.pk} on submission #{self.submission_id} ({self.status})"
