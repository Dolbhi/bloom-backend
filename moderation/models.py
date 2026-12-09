import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from core.choices import Decision


class Review(models.Model):
    """One moderator decision. History: never edited, so no updated_at."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.RESTRICT, related_name="reviews_written")
    submission = models.ForeignKey(
        "submissions.Submission", null=True, blank=True, on_delete=models.CASCADE, related_name="reviews"
    )
    submission_revision = models.PositiveIntegerField(null=True, blank=True)
    plant_edit = models.ForeignKey(
        "plants.PlantEdit", null=True, blank=True, on_delete=models.CASCADE, related_name="reviews"
    )
    decision = models.CharField(max_length=20, choices=Decision.choices)
    comment = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # Exactly one target: a submission OR a plant edit
            models.CheckConstraint(
                condition=(Q(submission__isnull=False) & Q(plant_edit__isnull=True))
                | (Q(submission__isnull=True) & Q(plant_edit__isnull=False)),
                name="review_exactly_one_target",
            ),
            models.CheckConstraint(
                condition=Q(submission__isnull=True) | Q(submission_revision__isnull=False),
                name="review_revision_with_submission",
            ),
            models.CheckConstraint(condition=Q(decision__in=Decision.values), name="review_decision_valid"),
            models.CheckConstraint(
                condition=~Q(decision="request_changes") | ~Q(comment=""),
                name="review_comment_for_changes",
            ),
            # One decision per version of a submission
            models.UniqueConstraint(
                fields=["submission", "submission_revision", "decision"],
                condition=Q(submission__isnull=False),
                name="review_one_decision_per_revision",
            ),
        ]

    def __str__(self):
        target = f"submission #{self.submission_id}" if self.submission_id else f"plant edit #{self.plant_edit_id}"
        return f"{self.decision} on {target}"


class ReputationReason(models.TextChoices):
    SUBMISSION_APPROVED = "submission_approved"
    SUBMISSION_REJECTED = "submission_rejected"
    SUBMISSION_REMOVED = "submission_removed"
    EDIT_APPROVED = "edit_approved"
    EDIT_REJECTED = "edit_rejected"
    REVIEW_COMPLETED = "review_completed"
    ADMIN_ADJUSTMENT = "admin_adjustment"


class ReputationEvent(models.Model):
    """Every change to a user's score. user.reputation is the cached SUM(delta) of these rows."""

    Reason = ReputationReason

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reputation_events")
    delta = models.IntegerField()
    reason = models.CharField(max_length=30, choices=Reason.choices)
    review = models.ForeignKey(Review, null=True, blank=True, on_delete=models.SET_NULL, related_name="reputation_events")
    submission = models.ForeignKey(
        "submissions.Submission",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reputation_events",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=~Q(delta=0), name="reputation_delta_not_zero"),
            models.CheckConstraint(condition=Q(reason__in=ReputationReason.values), name="reputation_reason_valid"),
        ]

    def __str__(self):
        return f"{self.delta:+d} {self.reason} for {self.user}"


class ModerationAction(models.TextChoices):
    SUBMISSION_REMOVED = "submission_removed"
    SUBMISSION_RESTORED = "submission_restored"
    PLANT_EDIT_APPROVED = "plant_edit_approved"
    PLANT_EDIT_CHANGES_REQUESTED = "plant_edit_changes_requested"
    PLANT_EDIT_REJECTED = "plant_edit_rejected"
    REPORT_DISMISSED = "report_dismissed"
    REVIEWER_DISABLED = "reviewer_disabled"
    REVIEWER_ENABLED = "reviewer_enabled"


class ModerationTargetType(models.TextChoices):
    SUBMISSION = "submission"
    PLANT_EDIT = "plant_edit"
    SUBMISSION_REPORT = "submission_report"
    USER = "user"
    REVIEW = "review"


class ModerationLog(models.Model):
    """Append-only history of every moderation action.

    The generic ``target_type``/``target_id`` pair identifies the item being moderated,
    while the optional foreign keys make the related rows easy to query. ``details``
    keeps the action-specific values (decision, previous status, proposed changes, ...)
    without needing a new column for each kind of action.
    """

    Action = ModerationAction
    TargetType = ModerationTargetType

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="moderation_actions",
    )
    action = models.CharField(max_length=40, choices=Action.choices)
    target_type = models.CharField(max_length=30, choices=TargetType.choices)
    target_id = models.UUIDField()
    # The user affected by the action (submission author, edit author, reporter, ...).
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="moderation_actions_about",
    )
    submission = models.ForeignKey(
        "submissions.Submission", null=True, blank=True, on_delete=models.SET_NULL, related_name="moderation_logs"
    )
    plant_edit = models.ForeignKey(
        "plants.PlantEdit", null=True, blank=True, on_delete=models.SET_NULL, related_name="moderation_logs"
    )
    report = models.ForeignKey(
        "submissions.SubmissionReport", null=True, blank=True, on_delete=models.SET_NULL, related_name="moderation_logs"
    )
    review = models.ForeignKey(Review, null=True, blank=True, on_delete=models.SET_NULL, related_name="moderation_logs")
    decision = models.CharField(max_length=20, blank=True, default="")
    comment = models.TextField(blank=True, default="")
    reason = models.TextField(blank=True, default="")
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(action__in=ModerationAction.values), name="moderation_log_action_valid"),
            models.CheckConstraint(
                condition=Q(target_type__in=ModerationTargetType.values), name="moderation_log_target_type_valid"
            ),
        ]
        indexes = [
            models.Index(fields=["target_type", "target_id"], name="moderation_log_target_idx"),
            models.Index(fields=["actor", "-created_at"], name="moderation_log_actor_idx"),
            models.Index(fields=["action", "-created_at"], name="moderation_log_action_idx"),
        ]

    def __str__(self):
        return f"{self.action} on {self.target_type} #{self.target_id}"

    # Readable aliases for callers that use different terminology.
    @property
    def moderator(self):
        return self.actor

    @property
    def subject(self):
        return self.target_user

    @property
    def metadata(self):
        return self.details

    @property
    def object_type(self):
        return self.target_type

    @property
    def object_id(self):
        return self.target_id

    @property
    def timestamp(self):
        return self.created_at
