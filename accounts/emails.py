from urllib.parse import urlencode

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.safestring import mark_safe

from .tokens import email_verification_token, password_reset_token


def _build_link(path, uid, token):
    base = settings.BLOOM_FRONTEND_URL.rstrip("/")
    if not path.startswith("/"):
        path = f"/{path}"
    query = urlencode({"uid": uid, "token": token})
    # The link is generated from urlencoded values, so it is safe to skip the
    # template autoescaping that would otherwise mangle ``&`` in text emails.
    return mark_safe(f"{base}{path}?{query}")


def _send_email(subject, text_template, html_template, context, recipient):
    subject = render_to_string(subject, context).strip()
    text_body = render_to_string(text_template, context)
    html_body = render_to_string(html_template, context)
    message = EmailMultiAlternatives(
        subject=subject,
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[recipient],
    )
    message.attach_alternative(html_body, "text/html")
    message.send()


def send_verification_email(user):
    """Email a verification link containing a single-use token."""
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = email_verification_token.make_token(user)
    context = {
        "user": user,
        "verification_url": _build_link(
            settings.EMAIL_VERIFICATION_PATH, uid, token
        ),
    }
    _send_email(
        "accounts/emails/email_verification_subject.txt",
        "accounts/emails/email_verification.txt",
        "accounts/emails/email_verification.html",
        context,
        user.email,
    )


def send_password_reset_email(user):
    """Email a password reset link containing a single-use token."""
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = password_reset_token.make_token(user)
    context = {
        "user": user,
        "reset_url": _build_link(settings.PASSWORD_RESET_PATH, uid, token),
    }
    _send_email(
        "accounts/emails/password_reset_subject.txt",
        "accounts/emails/password_reset.txt",
        "accounts/emails/password_reset.html",
        context,
        user.email,
    )
