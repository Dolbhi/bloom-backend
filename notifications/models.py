import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


def default_expires_at():
    return timezone.now() + timedelta(days=settings.NOTIFICATION_TTL_DAYS)


class Device(models.Model):
    """An Expo push token registered by a signed-in user's phone."""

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
        indexes = [
            models.Index(fields=["user", "-updated_at"], name="device_user_updated_idx"),
        ]

    def __str__(self):
        return f"{self.platform} device for {self.user}"


class NotificationQuerySet(models.QuerySet):
    def active(self):
        """Notifications the user can still see: not dismissed and not expired."""
        return self.filter(dismissed_at__isnull=True, expires_at__gt=timezone.now())


class Notification(models.Model):
    """A short-lived in-app/push message.

    ``expires_at`` keeps the table bounded: a cleanup command removes expired and
    dismissed rows, so notifications never persist forever.
    """

    class Kind(models.TextChoices):
        BLOOM_ALERT = "bloom_alert"
        HAY_FEVER_ALERT = "hay_fever_alert"
        SYSTEM = "system"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=30, choices=Kind.choices, default=Kind.SYSTEM)
    title = models.CharField(max_length=120)
    body = models.TextField(blank=True, default="")
    data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(default=default_expires_at)
    read_at = models.DateTimeField(null=True, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)

    objects = NotificationQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"], name="notif_user_created_idx"),
            models.Index(fields=["expires_at"], name="notif_expires_idx"),
        ]

    def __str__(self):
        return f"{self.kind}: {self.title}"

    @property
    def is_read(self):
        return self.read_at is not None

    @property
    def is_expired(self):
        return self.expires_at <= timezone.now()
