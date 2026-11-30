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
NEW_PASSWORD = "N3w-Secure-Passw0rd!"
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


@override_settings(EMAIL_BACKEND=EMAIL_BACKEND)
class PasswordResetRequestTests(APITestCase):
    def setUp(self):
        self.url = reverse("accounts:password-reset")

    def test_request_for_existing_account_sends_email(self):
        user = User.objects.create_user(
            email="reset@example.com", password=PASSWORD
        )

        response = self.client.post(
            self.url, {"email": "reset@example.com"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [user.email])
        self.assertIn("reset-password", message.body)
        uid, token = extract_uid_token(message)
        self.assertEqual(uid, uid_for(user))
        self.assertEqual(token, reset_token_for(user))

    def test_request_for_unknown_account_does_not_leak_state(self):
        response = self.client.post(
            self.url, {"email": "nobody@example.com"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)

    def test_request_for_inactive_account_does_not_send_email(self):
        User.objects.create_user(
            email="inactive@example.com",
            password=PASSWORD,
            is_active=False,
        )

        response = self.client.post(
            self.url, {"email": "inactive@example.com"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)

    def test_request_rejects_invalid_email(self):
        response = self.client.post(
            self.url, {"email": "not-an-email"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)


@override_settings(EMAIL_BACKEND=EMAIL_BACKEND)
class PasswordResetConfirmTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="confirm@example.com", password=PASSWORD
        )
        self.url = reverse("accounts:password-reset-confirm")

    def _payload(self, **overrides):
        payload = {
            "uid": uid_for(self.user),
            "token": reset_token_for(self.user),
            "new_password": NEW_PASSWORD,
        }
        payload.update(overrides)
        return payload

    def test_confirm_changes_password(self):
        response = self.client.post(
            self.url, self._payload(), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertFalse(self.user.check_password(PASSWORD))

    def test_confirm_rejects_invalid_token(self):
        response = self.client.post(
            self.url, self._payload(token="bogus-token"), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("token", response.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_confirm_rejects_weak_password(self):
        response = self.client.post(
            self.url, self._payload(new_password="123"), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("new_password", response.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_confirm_rejects_unknown_uid(self):
        response = self.client.post(
            self.url, self._payload(uid="does-not-exist"), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("uid", response.data)

    def test_reset_token_cannot_be_reused(self):
        first = self.client.post(self.url, self._payload(), format="json")
        second = self.client.post(
            self.url,
            self._payload(new_password="Another-S3cure-Pass!"),
            format="json",
        )

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_400_BAD_REQUEST)

    def test_confirm_revokes_existing_api_tokens(self):
        Token.objects.create(user=self.user)

        response = self.client.post(
            self.url, self._payload(), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(Token.objects.filter(user=self.user).exists())

    def test_confirm_rejects_expired_token(self):
        token = reset_token_for(self.user)

        with self.settings(PASSWORD_RESET_TIMEOUT=-1):
            response = self.client.post(
                self.url, self._payload(token=token), format="json"
            )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("token", response.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_verification_token_is_not_accepted_for_password_reset(self):
        response = self.client.post(
            self.url,
            self._payload(token=verification_token_for(self.user)),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))
