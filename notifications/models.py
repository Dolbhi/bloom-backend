import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class Device(models.Model):
    """An Expo push token registered by a signed-in user."""

    class Platform(models.TextChoices):
        IOS = "ios"
        ANDROID = "android"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="devices")
    token = models.CharField(max_length=255, unique=True)
    platform = models.CharField(max_length=10, choices=Platform.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        constraints = [
            models.CheckConstraint(condition=Q(platform__in=["ios", "android"]), name="device_platform_valid"),
        ]
        indexes = [
            models.Index(fields=["user", "-updated_at"], name="device_user_idx"),
        ]

    def __str__(self):
        return f"{self.platform} device for {self.user_id}"


class Notification(models.Model):
    """A short-lived message attached to a user's account.

    Push delivery is not implemented yet, but the stored notification is what the
    app polls, and it carries the data a future push worker would send.
    """

    class Kind(models.TextChoices):
        BLOOM_ALERT = "bloom_alert"
        HAY_FEVER_ALERT = "hay_fever_alert"
        SYSTEM = "system"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.SYSTEM)
    title = models.CharField(max_length=120)
    body = models.TextField(blank=True, default="")
    data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    read_at = models.DateTimeField(null=True, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(kind__in=["bloom_alert", "hay_fever_alert", "system"]),
                name="notification_kind_valid",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="notification_user_idx"),
            models.Index(fields=["user", "read_at"], name="notification_unread_idx"),
        ]

    def __str__(self):
        return f"{self.kind}: {self.title}"

    @property
    def is_read(self):
        return self.read_at is not None
