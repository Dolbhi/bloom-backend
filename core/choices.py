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
