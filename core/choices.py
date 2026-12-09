from django.db import models


class ModerationStatus(models.TextChoices):
    """Status used by plant edits, which still require moderator approval."""

    PENDING = "pending"
    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"
    REJECTED = "rejected"


class SubmissionStatus(models.TextChoices):
    """Sightings are public by default; reports can hide them until a moderator reviews them."""

    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"
    REJECTED = "rejected"
    REMOVED = "removed"
    HIDDEN = "hidden"


class PlantStatus(models.TextChoices):
    PENDING = "pending"
    APPROVED = "approved"


class GrowthHabit(models.TextChoices):
    """Simplified plant type. Imported from AusTraits `plant_growth_form` (see plants/sources/austraits.py)."""

    TREE = "tree"
    SHRUB = "shrub"
    HERB = "herb"
    GRASS = "grass"        # grasses, sedges, rushes (AusTraits "graminoid")
    CLIMBER = "climber"
    FERN = "fern"
    PALM = "palm"


class AllergenLevel(models.TextChoices):
    """How likely a species is to trigger hay fever, curated in Django admin.

    This drives the hay-fever alert engine (notifications). ``none`` means the
    species is not a known allergen; unknown/blank values simply never alert.
    """

    NONE = "none"
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"


class SubmissionSource(models.TextChoices):
    """Where a sighting came from. Users' own uploads are "user"; the rest are imported."""

    USER = "user"
    INATURALIST = "inaturalist"


class ExternalSource(models.TextChoices):
    """Open data sources that external sightings (specimens.ExternalSighting) are imported from."""

    INATURALIST = "inaturalist"


class DataSource(models.TextChoices):
    """Where a specimen's current bloom comes from: our users, or only imported data."""

    COMMUNITY = "community"
    EXTERNAL = "external"


class Decision(models.TextChoices):
    APPROVE = "approve"
    REQUEST_CHANGES = "request_changes"
    REJECT = "reject"
    REMOVE = "remove"


# What each moderator decision does to the item's status
DECISION_TO_STATUS = {
    Decision.APPROVE: SubmissionStatus.APPROVED,
    Decision.REQUEST_CHANGES: SubmissionStatus.CHANGES_REQUESTED,
    Decision.REJECT: SubmissionStatus.REJECTED,
    Decision.REMOVE: SubmissionStatus.REMOVED,
}
