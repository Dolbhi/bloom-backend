import re
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APITestCase
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
from rest_framework_simplejwt.tokens import RefreshToken

from users.emails import send_password_reset_email, send_verification_email
from users.tokens import password_reset_token

User = get_user_model()

PASSWORD = "correct-horse-battery-9"
NEW_PASSWORD = "another-good-password-42"


def extract_uid_token(message):
    match = re.search(r"https?://\S+", message.body)
    assert match is not None, "Email does not contain a link"
    query = parse_qs(urlparse(match.group(0)).query)
    return query["uid"][0], query["token"][0]


def make_user(email="user@example.com", **extra):
    return User.objects.create_user(email=email, password=PASSWORD, **extra)


class EmailVerificationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()
        send_verification_email(self.user)
        self.uid, self.token = extract_uid_token(mail.outbox[0])
        mail.outbox.clear()

    def verify(self, uid=None, token=None):
        return self.client.post(
            "/api/v1/auth/verify-email",
            {"uid": self.uid if uid is None else uid, "token": self.token if token is None else token},
        )

    def test_valid_token_verifies_email(self):
        res = self.verify()
        self.assertEqual(res.status_code, 200, res.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_email_verified)
        self.assertTrue(res.data["user"]["is_email_verified"])

    def test_token_cannot_be_reused(self):
        self.assertEqual(self.verify().status_code, 200)
        res = self.verify()
        self.assertEqual(res.status_code, 400)
        self.assertIn("token", res.data)

    def test_invalid_token_is_rejected(self):
        res = self.verify(token="bogus-token")
        self.assertEqual(res.status_code, 400)
        self.assertIn("token", res.data)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_email_verified)

    def test_expired_token_is_rejected(self):
        with self.settings(PASSWORD_RESET_TIMEOUT=-1):
            res = self.verify()
        self.assertEqual(res.status_code, 400)
        self.assertIn("token", res.data)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_email_verified)

    def test_unknown_uid_is_rejected(self):
        res = self.verify(uid="not-a-uid")
        self.assertEqual(res.status_code, 400)
        self.assertIn("uid", res.data)

    def test_password_reset_token_is_not_accepted(self):
        res = self.verify(token=password_reset_token.make_token(self.user))
        self.assertEqual(res.status_code, 400)
        self.assertIn("token", res.data)


class ResendVerificationTests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_unverified_account_gets_a_new_email(self):
        user = make_user("pending@example.com")
        res = self.client.post("/api/v1/auth/resend-verification", {"email": "PENDING@example.com"})
        self.assertEqual(res.status_code, 202)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [user.email])

    def test_request_is_accepted(self):
        response = self.client.post(
            "/api/v1/auth/resend-verification",
            {"email": "nobody@example.com"},
        )
        self.assertEqual(response.status_code, 202)

    def test_unknown_account_does_not_leak_state(self):
        res = self.client.post("/api/v1/auth/resend-verification", {"email": "nobody@example.com"})
        self.assertEqual(res.status_code, 202)
        self.assertEqual(len(mail.outbox), 0)

    def test_verified_account_does_not_get_another_email(self):
        make_user("verified@example.com", is_email_verified=True)
        res = self.client.post("/api/v1/auth/resend-verification", {"email": "verified@example.com"})
        self.assertEqual(res.status_code, 202)
        self.assertEqual(len(mail.outbox), 0)

    def test_inactive_account_does_not_get_an_email(self):
        make_user("inactive@example.com", is_active=False)
        res = self.client.post("/api/v1/auth/resend-verification", {"email": "inactive@example.com"})
        self.assertEqual(res.status_code, 202)
        self.assertEqual(len(mail.outbox), 0)


class LoginVerificationGateTests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_login_is_blocked_until_email_is_verified(self):
        make_user("unverified@example.com")
        res = self.client.post("/api/v1/auth/login", {"email": "unverified@example.com", "password": PASSWORD})
        self.assertEqual(res.status_code, 403)

    def test_login_succeeds_after_verification(self):
        make_user("verified@example.com", is_email_verified=True)
        res = self.client.post("/api/v1/auth/login", {"email": "verified@example.com", "password": PASSWORD})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn("access", res.data)
        self.assertTrue(res.data["user"]["is_email_verified"])

    def test_verification_can_be_made_optional(self):
        make_user("optional@example.com")
        bloom = {**settings.BLOOM, "REQUIRE_EMAIL_VERIFICATION": False}
        with override_settings(BLOOM=bloom):
            res = self.client.post("/api/v1/auth/login", {"email": "optional@example.com", "password": PASSWORD})
        self.assertEqual(res.status_code, 200, res.data)


class PasswordResetRequestTests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_existing_account_gets_an_email(self):
        user = make_user()
        res = self.client.post("/api/v1/auth/password-reset", {"email": "USER@example.com"})
        self.assertEqual(res.status_code, 202)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [user.email])
        self.assertIn("/reset-password", mail.outbox[0].body)
        self.assertIn("mobile://reset-password", mail.outbox[0].body)

    def test_request_is_accepted(self):
        response = self.client.post(
            "/api/v1/auth/password-reset",
            {"email": "nobody@example.com"},
        )
        self.assertEqual(response.status_code, 202)

    def test_unknown_account_does_not_leak_state(self):
        res = self.client.post("/api/v1/auth/password-reset", {"email": "nobody@example.com"})
        self.assertEqual(res.status_code, 202)
        self.assertEqual(len(mail.outbox), 0)

    def test_inactive_account_does_not_get_an_email(self):
        make_user("inactive@example.com", is_active=False)
        res = self.client.post("/api/v1/auth/password-reset", {"email": "inactive@example.com"})
        self.assertEqual(res.status_code, 202)
        self.assertEqual(len(mail.outbox), 0)


class PasswordResetConfirmTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()
        send_password_reset_email(self.user)
        self.uid, self.token = extract_uid_token(mail.outbox[0])
        mail.outbox.clear()

    def confirm(self, token=None, new_password=NEW_PASSWORD):
        return self.client.post(
            "/api/v1/auth/password-reset/confirm",
            {
                "uid": self.uid,
                "token": self.token if token is None else token,
                "new_password": new_password,
            },
        )

    def test_confirm_changes_password(self):
        res = self.confirm()
        self.assertEqual(res.status_code, 200, res.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertFalse(self.user.check_password(PASSWORD))

    def test_invalid_token_is_rejected(self):
        res = self.confirm(token="bogus-token")
        self.assertEqual(res.status_code, 400)
        self.assertIn("token", res.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_weak_password_is_rejected(self):
        res = self.confirm(new_password="123")
        self.assertEqual(res.status_code, 400)
        self.assertIn("new_password", res.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_token_cannot_be_reused(self):
        self.assertEqual(self.confirm().status_code, 200)
        self.assertEqual(self.confirm(new_password="yet-another-password-7").status_code, 400)

    def test_verification_token_is_not_accepted(self):
        from users.tokens import email_verification_token

        res = self.confirm(token=email_verification_token.make_token(self.user))
        self.assertEqual(res.status_code, 400)
        self.assertIn("token", res.data)

    def test_expired_token_is_rejected(self):
        with self.settings(PASSWORD_RESET_TIMEOUT=-1):
            res = self.confirm()
        self.assertEqual(res.status_code, 400)
        self.assertIn("token", res.data)

    def test_existing_refresh_tokens_are_blacklisted(self):
        RefreshToken.for_user(self.user)
        self.assertEqual(self.confirm().status_code, 200)
        self.assertTrue(BlacklistedToken.objects.filter(token__user=self.user).exists())


class SignupVerificationEmailTests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_signup_sends_verification_email_and_starts_unverified(self):
        res = self.client.post(
            "/api/v1/auth/signup",
            {"email": "new@example.com", "password": PASSWORD, "display_name": "New"},
        )
        self.assertEqual(res.status_code, 201, res.data)
        self.assertFalse(res.data["user"]["is_email_verified"])
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["new@example.com"])
        self.assertIn("/verify-email", mail.outbox[0].body)
        self.assertIn("mobile://verify-email", mail.outbox[0].body)

        # The link must still work after signup updates last_login.
        uid, token = extract_uid_token(mail.outbox[0])
        verify = self.client.post("/api/v1/auth/verify-email", {"uid": uid, "token": token})
        self.assertEqual(verify.status_code, 200, verify.data)
