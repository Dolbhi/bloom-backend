"""Single-use tokens for emailed account flows.

Both generators reuse Django's ``PasswordResetTokenGenerator`` machinery (a hash of
the user's state plus a timestamp) but use different salts, so a verification token
can never be replayed against the password-reset endpoint and vice versa.
"""
from django.contrib.auth.tokens import PasswordResetTokenGenerator

from rest_framework_simplejwt.token_blacklist.models import (
    BlacklistedToken,
    OutstandingToken,
)


class EmailVerificationTokenGenerator(PasswordResetTokenGenerator):
    key_salt = "users.tokens.EmailVerificationTokenGenerator"

    def _make_hash_value(self, user, timestamp):
        # Including is_email_verified makes the token single-use: confirming the
        # address changes the hash, so the same link can't be used again.
        return f"{super()._make_hash_value(user, timestamp)}{user.is_email_verified}"


class BloomPasswordResetTokenGenerator(PasswordResetTokenGenerator):
    key_salt = "users.tokens.BloomPasswordResetTokenGenerator"


email_verification_token = EmailVerificationTokenGenerator()
password_reset_token = BloomPasswordResetTokenGenerator()


def blacklist_user_tokens(user):
    """Blacklist every refresh token that was issued to ``user``.

    Used after a password reset so sessions on other devices can't outlive it.
    """
    for token in OutstandingToken.objects.filter(user=user):
        BlacklistedToken.objects.get_or_create(token=token)
