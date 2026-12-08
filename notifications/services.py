from datetime import timedelta

from django.conf import settings
from django.utils import timezone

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
