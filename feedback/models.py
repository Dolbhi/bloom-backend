import uuid

from django.conf import settings
from django.db import models

MESSAGE_MAX = 2000
RATING_MIN = 1
RATING_MAX = 5


class Feedback(models.Model):
    """One piece of app feedback: a like, dislike, bug, idea or comment, with an optional 1-5 rating.

    `user` is empty when sent without logging in, which is only possible while
    FEEDBACK_ALLOW_ANONYMOUS is on (presentations). No IP address is stored.
    """

    class Kind(models.TextChoices):
        LIKE = "like"
        DISLIKE = "dislike"
        BUG = "bug"
        IDEA = "idea"
        OTHER = "other"

    class Area(models.TextChoices):
        GENERAL = "general"
        MAP = "map"
        SEARCH = "search"
        PLANT_DETAILS = "plant_details"
        SUBMIT = "submit"
        SEASONS = "seasons"
        ALERTS = "alerts"
        PROFILE = "profile"
        ACCOUNT = "account"
        REVIEW = "review"
        OTHER = "other"

    class Platform(models.TextChoices):
        IOS = "ios", "iOS"
        ANDROID = "android", "Android"
        WEB = "web", "Web"

    class Status(models.TextChoices):
        NEW = "new"
        REVIEWED = "reviewed"
        ACTIONED = "actioned"
        SPAM = "spam"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,   # deleting an account keeps the feedback, unlinked
        related_name="feedback",
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    area = models.CharField(max_length=20, choices=Area.choices, default=Area.GENERAL)
    message = models.TextField(blank=True)
    # Made up by the app and kept on the phone; groups and rate-limits people who aren't logged in.
    device_id = models.UUIDField(null=True, blank=True, db_index=True)
    platform = models.CharField(max_length=10, choices=Platform.choices, blank=True)
    app_version = models.CharField(max_length=40, blank=True)
    # Set by the server from FEEDBACK_EVENT_TAG, e.g. "demo-2026-12".
    event = models.CharField(max_length=50, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.NEW)
    staff_note = models.TextField(blank=True, help_text="Private note for the team. Never shown in the app.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "feedback"
        indexes = [
            models.Index(fields=["event", "-created_at"], name="feedback_event_created_idx"),
            models.Index(fields=["status", "-created_at"], name="feedback_status_created_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rating__isnull=True)
                | (models.Q(rating__gte=RATING_MIN) & models.Q(rating__lte=RATING_MAX)),
                name="feedback_rating_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=["like", "dislike", "bug", "idea", "other"]),
                name="feedback_kind_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["new", "reviewed", "actioned", "spam"]),
                name="feedback_status_valid",
            ),
        ]

    def __str__(self):
        preview = (self.message[:50] + "…") if len(self.message) > 50 else self.message
        return f"{self.get_kind_display()}: {preview or f'rating {self.rating}'}"
