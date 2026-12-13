"""Transactional email helpers for account verification and password resets."""
from urllib.parse import urlencode

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from core.smtp import send as send_email

from .tokens import email_verification_token, password_reset_token
from .utils import encode_uid


def _build_link(path, uid, token):
    base = settings.BLOOM_FRONTEND_URL.rstrip("/")
    if not path.startswith("/"):
        path = f"/{path}"
    return f"{base}{path}?{urlencode({'uid': uid, 'token': token})}"


def _build_app_link(path, uid, token):
    scheme = settings.BLOOM_APP_SCHEME.rstrip(":/")
    route = path.lstrip("/")
    return f"{scheme}://{route}?{urlencode({'uid': uid, 'token': token})}"


def _send(subject_template, text_template, html_template, context, recipient):
    subject = render_to_string(subject_template, context).strip()
    text_body = render_to_string(text_template, context)
    html_body = render_to_string(html_template, context)
    message = EmailMultiAlternatives(
        subject=subject,
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[recipient],
    )
    message.attach_alternative(html_body, "text/html")
    return send_email(message)


def send_verification_email(user):
    uid = encode_uid(user)
    token = email_verification_token.make_token(user)
    context = {
        "user": user,
        "verification_url": _build_link(settings.EMAIL_VERIFICATION_PATH, uid, token),
        "verification_app_url": _build_app_link(settings.EMAIL_VERIFICATION_PATH, uid, token),
    }
    _send(
        "users/emails/email_verification_subject.txt",
        "users/emails/email_verification.txt",
        "users/emails/email_verification.html",
        context,
        user.email,
    )


def send_password_reset_email(user):
    uid = encode_uid(user)
    token = password_reset_token.make_token(user)
    context = {
        "user": user,
        "reset_url": _build_link(settings.PASSWORD_RESET_PATH, uid, token),
        "reset_app_url": _build_app_link(settings.PASSWORD_RESET_PATH, uid, token),
    }
    _send(
        "users/emails/password_reset_subject.txt",
        "users/emails/password_reset.txt",
        "users/emails/password_reset.html",
        context,
        user.email,
    )
