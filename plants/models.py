import uuid

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

from core.choices import AllergenLevel, GrowthHabit, ModerationStatus, PlantStatus, SubmissionStatus

# Fields a plant edit (F12) is allowed to change
EDITABLE_PLANT_FIELDS = ("common_name", "scientific_name", "description")


class Plant(models.Model):
    """One species page. Groups many submissions (sightings)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    common_name = models.CharField(max_length=80)           # not unique: several plants share common names
    scientific_name = models.CharField(max_length=120, null=True, blank=True)
    description = models.TextField(blank=True, default="")
    # Filled by the import commands (import_plants, import_austraits); users can't edit these
    family = models.CharField(max_length=80, blank=True, default="")
    growth_habit = models.CharField(max_length=10, choices=GrowthHabit.choices, null=True, blank=True)
    # Curated hay-fever risk (Django admin). Used to decide which nearby plants trigger a
    # hay-fever alert; existing imported plants default to "none" until reviewed.
    allergen_level = models.CharField(max_length=10, choices=AllergenLevel.choices, default=AllergenLevel.NONE)
    # Months the species usually flowers, 1-12, in calendar order. Australian sources already use local months.
    flowering_months = ArrayField(models.PositiveSmallIntegerField(), default=list, blank=True)
    # External IDs, so re-running an import updates the same row instead of adding a duplicate
    ala_guid = models.CharField(max_length=255, null=True, blank=True, unique=True)   # ALA taxonConceptID (APC)
    inat_taxon_id = models.PositiveIntegerField(null=True, blank=True, unique=True)
    status = models.CharField(max_length=10, choices=PlantStatus.choices, default=PlantStatus.APPROVED)
    # Thermal-time (GDD) and Utah chill parameters. All optional until species data is
    # uploaded; a plant without a base temperature and GDD threshold falls back to the
    # historical-sighting prediction in plants.prediction.
    gdd_base_temp_c = models.FloatField(null=True, blank=True)
    gdd_threshold = models.FloatField(null=True, blank=True)
    bloom_duration_days = models.PositiveSmallIntegerField(null=True, blank=True)
    chill_units_required = models.FloatField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="plants_created"
    )
    hero_submission = models.ForeignKey(
        "submissions.Submission", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["common_name"]
        constraints = [
            models.UniqueConstraint(
                Lower("scientific_name"),
                condition=Q(scientific_name__isnull=False) & ~Q(scientific_name=""),
                name="plant_scientific_name_lower_uq",
            ),
            models.CheckConstraint(condition=Q(status__in=PlantStatus.values), name="plant_status_valid"),
            models.CheckConstraint(
                condition=Q(growth_habit__isnull=True) | Q(growth_habit__in=GrowthHabit.values),
                name="plant_growth_habit_valid",
            ),
            models.CheckConstraint(
                condition=Q(allergen_level__in=AllergenLevel.values),
                name="plant_allergen_level_valid",
            ),
            models.CheckConstraint(
                condition=Q(flowering_months__contained_by=list(range(1, 13))),
                name="plant_flowering_months_valid",
            ),
        ]
        indexes = [
            # Trigram indexes for fuzzy autocomplete (needs the pg_trgm extension, added in migration 0001)
            GinIndex(fields=["common_name"], opclasses=["gin_trgm_ops"], name="plant_common_trgm"),
            GinIndex(fields=["scientific_name"], opclasses=["gin_trgm_ops"], name="plant_scientific_trgm"),
        ]

    def __str__(self):
        return self.common_name

    def clean(self):
        if self.scientific_name == "":
            self.scientific_name = None
        hero = self.hero_submission
        if hero is not None and (hero.plant_id != self.pk or hero.status != SubmissionStatus.APPROVED):
            raise ValidationError({"hero_submission": "Hero photo must be an approved sighting of this plant."})

    def save(self, *args, **kwargs):
        if self.scientific_name is not None:
            self.scientific_name = self.scientific_name.strip() or None
        super().save(*args, **kwargs)

    def visible_to(self, user):
        if self.status == PlantStatus.APPROVED:
            return True
        return bool(user and user.is_authenticated and (user.can_moderate or self.created_by_id == user.id))


class TrackedPlant(models.Model):
    """A plant saved to a user's personal "Tracked" list."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tracked_plants")
    plant = models.ForeignKey(Plant, on_delete=models.CASCADE, related_name="tracked_by")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["user", "plant"], name="tracked_plant_user_plant_uq"),
        ]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="tracked_plant_user_idx"),
        ]

    def __str__(self):
        return f"{self.user} tracks {self.plant}"


class PlantEdit(models.Model):
    """A "Suggest edit" request on a plant (F12). Goes through moderation like a submission."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plant = models.ForeignKey(Plant, on_delete=models.CASCADE, related_name="edits")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="plant_edits")
    proposed_changes = models.JSONField()
    reason = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, choices=ModerationStatus.choices, default=ModerationStatus.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(status__in=ModerationStatus.values), name="plant_edit_status_valid"),
            models.CheckConstraint(condition=~Q(proposed_changes={}), name="plant_edit_changes_not_empty"),
        ]
        indexes = [
            models.Index(fields=["created_at"], condition=Q(status="pending"), name="plant_edit_pending_idx"),
        ]

    def __str__(self):
        return f"Edit #{self.pk} on {self.plant}"
