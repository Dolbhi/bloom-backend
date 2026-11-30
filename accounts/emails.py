import logging

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from .tokens import email_verification_token

logger = logging.getLogger(__name__)


def _build_link(path, uid, token):
    return f"{settings.FRONTEND_URL}{path}?uid={uid}&token={token}"


def _encode_uid(user):
    return urlsafe_base64_encode(force_bytes(user.pk))


def send_verification_email(user):
    uid = _encode_uid(user)
    token = email_verification_token.make_token(user)
    link = _build_link(settings.EMAIL_VERIFICATION_PATH, uid, token)

    subject = "Verify your Bloom email address"
    message = (
        "Welcome to Bloom!\n\n"
        "Confirm your email address by opening the link below:\n\n"
        f"{link}\n\n"
        "If you did not create a Bloom account, you can ignore this email."
    )

    try:
        return send_mail(
            subject,
            message,
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
        )
    except Exception:
        logger.exception("Failed to send verification email to %s", user.email)
        return 0


def send_password_reset_email(user):
    uid = _encode_uid(user)
    token = default_token_generator.make_token(user)
    link = _build_link(settings.PASSWORD_RESET_PATH, uid, token)

    subject = "Reset your Bloom password"
    message = (
        "We received a request to reset your Bloom password.\n\n"
        "Choose a new password by opening the link below:\n\n"
        f"{link}\n\n"
        "If you did not request a password reset, you can ignore this email."
    )

    try:
        return send_mail(
            subject,
            message,
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
        )
    except Exception:
        logger.exception("Failed to send password reset email to %s", user.email)
        return 0
