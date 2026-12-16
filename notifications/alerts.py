"""Bloom and hay-fever alert generation.

Alerts are built from the same bloom prediction used by the plant/calendar screens,
so there is no separate pollen provider. A user opts in by saving a location in their
alert preferences; a management command (``send_alerts``) then checks nearby plants and
creates ``Notification`` rows (which the app reads through ``GET /notifications/``).

``AlertDispatch`` records what was sent so re-running the command does not spam the user.
"""
from datetime import timedelta

from django.conf import settings
from django.contrib.gis.measure import D
from django.db import transaction
from django.utils import timezone

from core import bloom
from core.choices import AllergenLevel, PlantStatus, SubmissionStatus
from core.params import point
from plants.models import Plant
from plants.prediction import predict_for_plant
from submissions.models import Submission

from .models import AlertDispatch, AlertPreference, Notification
from .services import notify

HAY_FEVER_LEVELS = {AllergenLevel.MODERATE, AllergenLevel.HIGH}
ALERT_STATUSES = {bloom.BLOOMING_NOW, bloom.BLOOMING_SOON}


def get_alert_preference(user):
    """Return the user's preferences, creating the defaults on first use."""
    preference, _ = AlertPreference.objects.get_or_create(user=user)
    return preference


def _nearby_plants(preference):
    plant_ids = (
        Submission.objects.filter(
            status=SubmissionStatus.APPROVED,
            plant__status=PlantStatus.APPROVED,
            location__dwithin=(
                point(preference.latitude, preference.longitude),
                D(km=preference.radius_km),
            ),
        )
        .values_list("plant_id", flat=True)
        .distinct()
    )
    return Plant.objects.filter(id__in=plant_ids)


def _cooldown_days():
    return max(1, settings.BLOOM.get("ALERT_COOLDOWN_DAYS", 7))


def _recently_sent(user, plant, kind, today):
    cutoff = today - timedelta(days=_cooldown_days() - 1)
    return AlertDispatch.objects.filter(
        user=user, plant=plant, kind=kind, sent_on__gte=cutoff
    ).exists()


def _dispatch(user, plant, kind, title, body, data, today, dry_run):
    """Create one notification unless a matching alert was sent recently. Returns bool."""
    if _recently_sent(user, plant, kind, today):
        return False
    if dry_run:
        return True

    with transaction.atomic():
        dispatch, created = AlertDispatch.objects.get_or_create(
            user=user, plant=plant, kind=kind, sent_on=today
        )
        if not created:
            return False
        # The dispatch log outlives the notification (purge_notifications deletes old
        # notifications), so the cooldown still applies after cleanup.
        notify(user, kind=kind, title=title, body=body, data=data)
    return True


def _bloom_phrase(prediction):
    if prediction["bloom_status"] == bloom.BLOOMING_NOW:
        return "is blooming now"
    days = prediction.get("starts_in_days")
    if days is None:
        return "is blooming soon"
    if days <= 0:
        return "is blooming today"
    return f"is expected to bloom in {days} day{'s' if days != 1 else ''}"


def bloom_alert_content(plant, radius_km, prediction):
    """Title, body and data of a bloom alert. Shared with the demo alerts (demo.py)."""
    phrase = _bloom_phrase(prediction)
    if prediction["bloom_status"] == bloom.BLOOMING_NOW:
        title = f"{plant.common_name} is blooming near you"
    else:
        title = f"{plant.common_name} is blooming soon"
    body = f"{phrase.capitalize()} within {radius_km} km of your saved location."
    data = {
        "plant_id": str(plant.id),
        "common_name": plant.common_name,
        "bloom_status": prediction["bloom_status"],
        "start": prediction["start"],
        "end": prediction["end"],
        "radius_km": radius_km,
    }
    if "starts_in_days" in prediction:
        data["starts_in_days"] = prediction["starts_in_days"]
    return title, body, data


def hay_fever_alert_content(plant, radius_km, prediction):
    """Title, body and data of a hay-fever alert. Shared with the demo alerts (demo.py)."""
    phrase = _bloom_phrase(prediction)
    title = f"Hay fever risk: {plant.common_name}"
    body = (
        f"{plant.common_name} is a {plant.allergen_level} allergen and {phrase} "
        f"within {radius_km} km. Pollen may aggravate hay fever."
    )
    data = {
        "plant_id": str(plant.id),
        "common_name": plant.common_name,
        "allergen_level": plant.allergen_level,
        "bloom_status": prediction["bloom_status"],
        "start": prediction["start"],
        "end": prediction["end"],
        "radius_km": radius_km,
    }
    if "starts_in_days" in prediction:
        data["starts_in_days"] = prediction["starts_in_days"]
    return title, body, data


def _bloom_alert(plant, preference, prediction, today, dry_run):
    title, body, data = bloom_alert_content(plant, preference.radius_km, prediction)
    return _dispatch(
        preference.user, plant, Notification.Kind.BLOOM_ALERT, title, body, data, today, dry_run
    )


def _hay_fever_alert(plant, preference, prediction, today, dry_run):
    title, body, data = hay_fever_alert_content(plant, preference.radius_km, prediction)
    return _dispatch(
        preference.user, plant, Notification.Kind.HAY_FEVER_ALERT, title, body, data, today, dry_run
    )


def generate_alerts_for_user(user, today=None, dry_run=False):
    """Create due bloom/hay-fever alerts for one user. Returns counts keyed by kind."""
    counts = {Notification.Kind.BLOOM_ALERT: 0, Notification.Kind.HAY_FEVER_ALERT: 0}
    preference = getattr(user, "alert_preference", None)
    if preference is None or preference.latitude is None or preference.longitude is None:
        return counts
    if not (preference.bloom_alerts_enabled or preference.hay_fever_alerts_enabled):
        return counts

    today = today or timezone.localdate()
    for plant in _nearby_plants(preference).iterator():
        prediction = predict_for_plant(plant, preference.latitude, preference.longitude, today)
        if not prediction or prediction.get("bloom_status") not in ALERT_STATUSES:
            continue

        if preference.bloom_alerts_enabled and _bloom_alert(plant, preference, prediction, today, dry_run):
            counts[Notification.Kind.BLOOM_ALERT] += 1

        if (
            preference.hay_fever_alerts_enabled
            and plant.allergen_level in HAY_FEVER_LEVELS
            and _hay_fever_alert(plant, preference, prediction, today, dry_run)
        ):
            counts[Notification.Kind.HAY_FEVER_ALERT] += 1

    return counts


def generate_alerts(today=None, user_ids=None, dry_run=False):
    """Run the alert engine for every opted-in user (or just ``user_ids``)."""
    today = today or timezone.localdate()
    preferences = (
        AlertPreference.objects.select_related("user")
        .exclude(latitude__isnull=True)
        .exclude(longitude__isnull=True)
    )
    if user_ids is not None:
        preferences = preferences.filter(user_id__in=user_ids)

    totals = {Notification.Kind.BLOOM_ALERT: 0, Notification.Kind.HAY_FEVER_ALERT: 0}
    for preference in preferences.iterator():
        counts = generate_alerts_for_user(preference.user, today, dry_run)
        for kind, value in counts.items():
            totals[kind] += value
    return totals
