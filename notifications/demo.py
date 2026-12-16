"""Demo notifications, sent on demand for presentations.

Real alerts only appear when ``send_alerts`` finds a nearby plant that is due to bloom,
which is hard to arrange on stage. These helpers send one realistic notification right
away, worded exactly like the real ones (alerts.py, services.py), so the app shows what a
user would really see.

Unlike real alerts, demo alerts:
- ignore the user's alert preferences (location, radius, on/off switches);
- ignore the cooldown and write no ``AlertDispatch`` row, so real alerts still fire later;
- carry ``data["demo"] = True``, so they can be told apart and cleaned up.

Triggered from Django admin (Users → select users → action) or with
``python manage.py send_demo_alert``.
"""
from datetime import timedelta
from types import SimpleNamespace

from django.utils import timezone

from core import bloom
from core.choices import Decision, PlantStatus
from plants.models import Plant
from submissions.models import Submission

from .alerts import HAY_FEVER_LEVELS, bloom_alert_content, hay_fever_alert_content
from .models import Notification
from .services import notify, notify_submission_reviewed

BLOOM = "bloom"
HAY_FEVER = "hay_fever"
MODERATION = "moderation"
PRESETS = (BLOOM, HAY_FEVER, MODERATION)

# Used when the user has not saved alert preferences, so there is no radius to quote.
DEFAULT_RADIUS_KM = 5
BLOOM_DAYS = 21
MODERATION_COMMENT = "Thanks for the clear photo!"


class DemoAlertError(Exception):
    """A demo alert cannot be built for this user, e.g. there is no suitable plant."""


def _demo_prediction(today):
    """A "blooming now" prediction in the same shape as plants.prediction returns."""
    return {
        "bloom_status": bloom.BLOOMING_NOW,
        "start": today.strftime("%m-%d"),
        "end": (today + timedelta(days=BLOOM_DAYS)).strftime("%m-%d"),
    }


def _radius_km(user):
    preference = getattr(user, "alert_preference", None)
    return preference.radius_km if preference is not None else DEFAULT_RADIUS_KM


def pick_plant(preset):
    """A random approved plant suited to ``preset`` (an allergen for hay fever), or None."""
    plants = Plant.objects.filter(status=PlantStatus.APPROVED)
    if preset == HAY_FEVER:
        plants = plants.filter(allergen_level__in=HAY_FEVER_LEVELS)
    return plants.order_by("?").first()


def _send_bloom(user, plant, content, kind, today):
    plant = plant or pick_plant(BLOOM if kind == Notification.Kind.BLOOM_ALERT else HAY_FEVER)
    if plant is None:
        if kind == Notification.Kind.HAY_FEVER_ALERT:
            raise DemoAlertError(
                "no approved plant has a moderate or high allergen level "
                "(set one in admin: Plants → Allergen level)"
            )
        raise DemoAlertError("there are no approved plants")
    title, body, data = content(plant, _radius_km(user), _demo_prediction(today))
    return notify(user, kind=kind, title=title, body=body, data={**data, "demo": True})


def _send_moderation(user, plant):
    """Mimic a moderator approving the user's latest sighting (of ``plant``, if given)."""
    submissions = Submission.objects.filter(user=user).select_related("plant")
    if plant is not None:
        submissions = submissions.filter(plant=plant)
    submission = submissions.order_by("-created_at").first()
    if submission is None:
        raise DemoAlertError("has no sightings to review")
    review = SimpleNamespace(decision=Decision.APPROVE, comment=MODERATION_COMMENT)
    notification = notify_submission_reviewed(submission, review)
    notification.data = {**notification.data, "demo": True}
    notification.save(update_fields=["data"])
    return notification


def send_demo_alert(user, preset, plant=None, today=None):
    """Send one demo notification of type ``preset`` to ``user`` and return it.

    ``plant`` is optional: by default a random suitable plant is used. Raises
    DemoAlertError when no suitable plant or sighting exists.
    """
    today = today or timezone.localdate()
    if preset == BLOOM:
        return _send_bloom(user, plant, bloom_alert_content, Notification.Kind.BLOOM_ALERT, today)
    if preset == HAY_FEVER:
        if plant is not None and plant.allergen_level not in HAY_FEVER_LEVELS:
            raise DemoAlertError(f"{plant.common_name} is not a moderate or high allergen")
        return _send_bloom(user, plant, hay_fever_alert_content, Notification.Kind.HAY_FEVER_ALERT, today)
    if preset == MODERATION:
        return _send_moderation(user, plant)
    raise ValueError(f"Unknown demo alert type: {preset!r}")
