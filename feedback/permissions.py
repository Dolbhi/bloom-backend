from django.conf import settings
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission


class CanSendFeedback(BasePermission):
    """Logged-in users can always send feedback (while it is open).

    FEEDBACK_ALLOW_ANONYMOUS lets anyone send it without an account. That is for the
    presentation only: switch it off for a public launch so the endpoint can't be spammed.
    Settings are read per request so they can be changed without a code change.
    """

    def has_permission(self, request, view):
        if not settings.BLOOM["FEEDBACK_ENABLED"]:
            # Raised directly so it is a 403 even for anonymous callers (a False here would be a 401).
            raise PermissionDenied("Feedback is closed.")
        if settings.BLOOM["FEEDBACK_ALLOW_ANONYMOUS"]:
            return True
        return bool(request.user and request.user.is_authenticated)
