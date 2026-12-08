from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from core.choices import Decision

from .models import Notification


def notify(user, *, title, body="", kind=Notification.Kind.SYSTEM, data=None, ttl_days=None):
    """Create a notification for ``user``. Push delivery is a later step."""
    days = settings.NOTIFICATION_TTL_DAYS if ttl_days is None else ttl_days
    return Notification.objects.create(
        user=user,
        kind=kind,
        title=title,
        body=body,
        data=data or {},
        expires_at=timezone.now() + timedelta(days=days),
    )


def notify_submission_reviewed(submission, review):
    """Tell a contributor that a moderator has decided on their sighting.

    Called from the same transaction as the review, so a failed notification
    rolls the decision back rather than leaving the user uninformed.
    """
    plant_name = submission.plant.common_name
    if review.decision == Decision.APPROVE:
        title = f"{plant_name} submission restored"
        body = "A moderator reviewed your sighting and made it visible again."
    else:
        title = f"{plant_name} submission removed"
        body = "A moderator reviewed your sighting and removed it."

    if review.comment:
        body = f"{body} Moderator note: {review.comment}"

    title_max = Notification._meta.get_field("title").max_length
    return notify(
        submission.user,
        kind=Notification.Kind.SYSTEM,
        title=title[:title_max],
        body=body,
        data={
            "submission_id": str(submission.id),
            "plant_id": str(submission.plant_id),
            "decision": review.decision,
        },
    )
