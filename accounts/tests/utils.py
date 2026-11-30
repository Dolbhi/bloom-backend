import re
from urllib.parse import parse_qs, urlparse

from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from accounts.tokens import email_verification_token, password_reset_token


def uid_for(user):
    return urlsafe_base64_encode(force_bytes(user.pk))


def verification_token_for(user):
    return email_verification_token.make_token(user)


def reset_token_for(user):
    return password_reset_token.make_token(user)


def extract_uid_token(message):
    """Pull the uid/token pair out of the first URL in an email body."""
    match = re.search(r"https?://\S+", message.body)
    if match is None:
        raise AssertionError("Email does not contain a link")
    query = parse_qs(urlparse(match.group(0)).query)
    return query["uid"][0], query["token"][0]
