"""Rate limits for POST /feedback.

At a presentation the whole audience is usually on the venue Wi-Fi, so they share one public
IP address. A normal per-IP limit would lock everyone out after a handful of people, so:

* FeedbackRateThrottle ("feedback") limits each person: by user when logged in, otherwise by
  the `device_id` the app sends, otherwise by IP.
* FeedbackIPRateThrottle ("feedback_ip") is a generous per-IP ceiling for everyone, so a
  script making up new device IDs still runs out.

The app makes up `device_id`, so it is good enough for a friendly audience, not real protection.
Before launch: anonymous feedback off, NUM_PROXIES set (see PROGRESS.md).
"""

import uuid

from rest_framework.throttling import SimpleRateThrottle


def _device_id(request):
    data = request.data
    value = data.get("device_id") if hasattr(data, "get") else None
    if not value:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None   # the serializer rejects it with a 400


class FeedbackRateThrottle(SimpleRateThrottle):
    scope = "feedback"

    def get_cache_key(self, request, view):
        if request.user and request.user.is_authenticated:
            ident = f"user-{request.user.pk}"
        elif device := _device_id(request):
            ident = f"device-{device}"
        else:
            ident = f"ip-{self.get_ident(request)}"
        return self.cache_format % {"scope": self.scope, "ident": ident}


class FeedbackIPRateThrottle(SimpleRateThrottle):
    scope = "feedback_ip"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}
