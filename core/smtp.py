"""Centralised delivery for transactional email.

Call sites (``users.emails``) build the message; this module owns the delivery
step so SMTP behaviour is configured in one place instead of being repeated in
every send helper.

Delivery goes through Django's configured ``EMAIL_BACKEND``. That keeps local
development printing to the console and keeps the test runner filling
``mail.outbox``. In production the backend is SMTP, where the connection is
created with an explicit ``EMAIL_TIMEOUT`` so a stalled mail server cannot hang
a request forever, and every attempt is logged.

Whether a failure should surface to the caller is controlled by
``SMTP_FAIL_SILENTLY``. The account flows (signup, resend verification, password
reset) default to silent: a mail outage should not turn a valid request into a
500. Set it to ``False`` where email is critical and failures must be visible.
"""
import logging

from django.conf import settings
from django.core.mail import get_connection

logger = logging.getLogger(__name__)


class EmailDeliveryError(Exception):
    """Raised when an email cannot be sent and failures are not silent."""


def _recipients(message):
    return ", ".join(getattr(message, "to", []) or [])


def send(message, *, connection=None):
    """Deliver ``message`` and return the number of messages sent.

    ``message`` is a Django ``EmailMessage``/``EmailMultiAlternatives``. Pass
    ``connection`` to reuse an existing backend connection (for example when
    sending several messages in one request); otherwise one is created with the
    configured timeout.

    Raises :class:`EmailDeliveryError` if delivery fails and
    ``SMTP_FAIL_SILENTLY`` is off; otherwise logs the failure and returns ``0``.
    """
    if connection is None:
        connection = get_connection(timeout=getattr(settings, "EMAIL_TIMEOUT", 10))
    message.connection = connection
    recipients = _recipients(message)

    try:
        sent = message.send()
    except Exception as exc:  # noqa: BLE001 - every backend failure is handled the same way
        logger.exception("Email delivery failed: subject=%r to=%s", message.subject, recipients)
        if getattr(settings, "SMTP_FAIL_SILENTLY", True):
            return 0
        raise EmailDeliveryError(f"Could not send email to {recipients}.") from exc

    if sent:
        logger.info("Email sent: subject=%r to=%s", message.subject, recipients)
    else:
        logger.warning("Email not sent: subject=%r to=%s", message.subject, recipients)
    return sent
