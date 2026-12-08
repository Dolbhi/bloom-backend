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


class AlertPreference(models.Model):
    """Where and how a user wants bloom and hay-fever alerts.

    A row is created lazily the first time the user opens the preferences endpoint.
    Alerts only run for rows that have a location, so users opt in by setting lat/lng.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="alert_preference"
    )
    # Saved location used for alert queries. Null until the user shares a location.
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    radius_km = models.PositiveSmallIntegerField(default=50)
    bloom_alerts_enabled = models.BooleanField(default=True)
    hay_fever_alerts_enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            # Both coordinates or neither, mirroring ?lat=/?lng= on the read endpoints.
            models.CheckConstraint(
                condition=(
                    models.Q(latitude__isnull=True, longitude__isnull=True)
                    | models.Q(latitude__isnull=False, longitude__isnull=False)
                ),
                name="alert_preference_location_complete",
            ),
            models.CheckConstraint(
                condition=models.Q(radius_km__gte=1) & models.Q(radius_km__lte=500),
                name="alert_preference_radius_valid",
            ),
        ]

    def __str__(self):
        return f"Alert preferences for {self.user}"


class AlertDispatch(models.Model):
    """One already-sent alert, so a daily run does not notify about the same plant twice."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="alert_dispatches")
    plant = models.ForeignKey("plants.Plant", on_delete=models.CASCADE, related_name="alert_dispatches")
    kind = models.CharField(max_length=30, choices=Notification.Kind.choices)
    sent_on = models.DateField(default=timezone.localdate)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sent_on", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "plant", "kind", "sent_on"],
                name="alert_dispatch_user_plant_kind_day_uq",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "kind", "sent_on"], name="alert_dispatch_user_kind_idx"),
        ]

    def __str__(self):
        return f"{self.kind} for {self.user} / {self.plant} on {self.sent_on}"
