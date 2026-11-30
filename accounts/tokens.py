from django.contrib.auth.tokens import PasswordResetTokenGenerator


class EmailVerificationTokenGenerator(PasswordResetTokenGenerator):
    """Stateless token used to confirm ownership of an email address.

    The hash includes ``is_email_verified`` so that a token becomes invalid as
    soon as the account has been verified, preventing replay of the same link.
    """

    key_salt = "bloom.accounts.tokens.EmailVerificationTokenGenerator"

    def _make_hash_value(self, user, timestamp):
        base = super()._make_hash_value(user, timestamp)
        return f"{base}{user.is_email_verified}"


class AccountPasswordResetTokenGenerator(PasswordResetTokenGenerator):
    """Token generator dedicated to password resets.

    A distinct key salt keeps password reset tokens from being accepted by the
    email verification endpoint (and vice versa).
    """

    key_salt = "bloom.accounts.tokens.AccountPasswordResetTokenGenerator"


email_verification_token = EmailVerificationTokenGenerator()
password_reset_token = AccountPasswordResetTokenGenerator()
