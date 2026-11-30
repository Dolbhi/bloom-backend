from django.contrib.auth import get_user_model
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from .utils import (
    extract_uid_token,
    reset_token_for,
    uid_for,
    verification_token_for,
)

User = get_user_model()

PASSWORD = "S3cure-Passw0rd!"
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


@override_settings(EMAIL_BACKEND=EMAIL_BACKEND)
class EmailVerificationTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="verify@example.com", password=PASSWORD
        )
        self.url = reverse("accounts:verify-email")

    def test_verify_email_with_valid_token(self):
        response = self.client.post(
            self.url,
            {
                "uid": uid_for(self.user),
                "token": verification_token_for(self.user),
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_email_verified)

    def test_verification_token_cannot_be_reused(self):
        payload = {
            "uid": uid_for(self.user),
            "token": verification_token_for(self.user),
        }

        first = self.client.post(self.url, payload, format="json")
        second = self.client.post(self.url, payload, format="json")

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("token", second.data)

    def test_verify_email_with_invalid_token(self):
        response = self.client.post(
            self.url,
            {"uid": uid_for(self.user), "token": "bogus-token"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_email_verified)

    def test_verify_email_with_unknown_uid(self):
        response = self.client.post(
            self.url,
            {"uid": "does-not-exist", "token": "bogus-token"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("uid", response.data)

    def test_password_reset_token_is_not_accepted_for_verification(self):
        response = self.client.post(
            self.url,
            {
                "uid": uid_for(self.user),
                "token": reset_token_for(self.user),
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


@override_settings(EMAIL_BACKEND=EMAIL_BACKEND)
class ResendVerificationTests(APITestCase):
    def setUp(self):
        self.url = reverse("accounts:resend-verification")

    def test_resend_for_unverified_account_sends_email(self):
        user = User.objects.create_user(
            email="pending@example.com", password=PASSWORD
        )

        response = self.client.post(
            self.url, {"email": "pending@example.com"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [user.email])
        uid, token = extract_uid_token(mail.outbox[0])
        self.assertEqual(uid, uid_for(user))
        self.assertEqual(token, verification_token_for(user))

    def test_resend_for_unknown_account_does_not_leak_state(self):
        response = self.client.post(
            self.url, {"email": "nobody@example.com"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)

    def test_resend_for_verified_account_does_not_send_email(self):
        User.objects.create_user(
            email="verified@example.com",
            password=PASSWORD,
            is_email_verified=True,
        )

        response = self.client.post(
            self.url, {"email": "verified@example.com"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)


@override_settings(EMAIL_BACKEND=EMAIL_BACKEND)
class LoginTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="login@example.com", password=PASSWORD
        )
        self.login_url = reverse("accounts:login")
        self.me_url = reverse("accounts:me")
        self.logout_url = reverse("accounts:logout")

    def _verify(self):
        self.user.is_email_verified = True
        self.user.save(update_fields=["is_email_verified"])

    def test_login_is_blocked_until_email_is_verified(self):
        response = self.client.post(
            self.login_url,
            {"email": self.user.email, "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(Token.objects.filter(user=self.user).exists())

    def test_login_succeeds_after_verification(self):
        self._verify()

        response = self.client.post(
            self.login_url,
            {"email": self.user.email, "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("token", response.data)
        self.assertEqual(response.data["user"]["email"], self.user.email)
        self.assertTrue(
            Token.objects.filter(user=self.user, key=response.data["token"])
            .exists()
        )

    def test_login_rejects_bad_password(self):
        self._verify()

        response = self.client.post(
            self.login_url,
            {"email": self.user.email, "password": "wrong-password"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_me_requires_authentication(self):
        response = self.client.get(self.me_url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_me_returns_authenticated_user(self):
        self._verify()
        token = Token.objects.create(user=self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

        response = self.client.get(self.me_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["email"], self.user.email)

    def test_logout_revokes_token(self):
        self._verify()
        token = Token.objects.create(user=self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

        response = self.client.post(self.logout_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(Token.objects.filter(user=self.user).exists())
