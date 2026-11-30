from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from .models import User
from .tokens import email_verification_token

PASSWORD = "S3cur3Pass!word"


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_VERIFICATION_TIMEOUT=60 * 60 * 24 * 3,
    PASSWORD_RESET_TIMEOUT=60 * 60,
)
class AuthFlowTests(APITestCase):
    def setUp(self):
        mail.outbox.clear()

    def register(self, email="jane@example.com", password=PASSWORD, **extra):
        payload = {
            "email": email,
            "password": password,
            "password_confirm": password,
            **extra,
        }
        return self.client.post(
            reverse("accounts:register"),
            payload,
            format="json",
        )

    def create_user(self, email="jane@example.com", verified=True, password=PASSWORD):
        user = User.objects.create_user(email=email, password=password)
        if verified:
            user.mark_email_verified()
        return user

    def verification_payload(self, user, token=None):
        return {
            "uid": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": token or email_verification_token.make_token(user),
        }

    def reset_payload(self, user, new_password, token=None):
        return {
            "uid": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": token or default_token_generator.make_token(user),
            "new_password": new_password,
            "new_password_confirm": new_password,
        }

    def test_registration_creates_unverified_user_and_sends_email(self):
        response = self.register(first_name="Jane")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertFalse(response.data["user"]["email_verified"])

        user = User.objects.get(email="jane@example.com")
        self.assertFalse(user.email_verified)
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual(user.first_name, "Jane")

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("jane@example.com", mail.outbox[0].to)
        self.assertIn("/verify-email?uid=", mail.outbox[0].body)
        self.assertIn("token=", mail.outbox[0].body)

    def test_registration_rejects_duplicate_email_case_insensitively(self):
        self.create_user(email="jane@example.com", verified=False)

        response = self.register(email="JANE@example.com")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)
        self.assertEqual(User.objects.count(), 1)

    def test_registration_rejects_mismatched_passwords(self):
        response = self.client.post(
            reverse("accounts:register"),
            {
                "email": "jane@example.com",
                "password": PASSWORD,
                "password_confirm": "different-password",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password_confirm", response.data)
        self.assertFalse(User.objects.filter(email="jane@example.com").exists())

    def test_registration_rejects_weak_password(self):
        response = self.register(password="12345678")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.data)

    def test_verify_email_marks_user_verified_and_returns_token(self):
        self.register()
        user = User.objects.get(email="jane@example.com")

        response = self.client.post(
            reverse("accounts:verify-email"),
            self.verification_payload(user),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["token"])
        user.refresh_from_db()
        self.assertTrue(user.email_verified)
        self.assertIsNotNone(user.email_verified_at)
        self.assertTrue(Token.objects.filter(user=user).exists())

    def test_verify_email_does_not_issue_token_without_valid_token(self):
        user = self.create_user(verified=True)

        response = self.client.post(
            reverse("accounts:verify-email"),
            self.verification_payload(user, token="invalid-token"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn("token", response.data)

    def test_verify_email_link_cannot_be_reused_to_get_tokens(self):
        self.register()
        user = User.objects.get(email="jane@example.com")
        payload = self.verification_payload(user)

        first = self.client.post(
            reverse("accounts:verify-email"),
            payload,
            format="json",
        )
        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertTrue(first.data["token"])

        second = self.client.post(
            reverse("accounts:verify-email"),
            payload,
            format="json",
        )
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertNotIn("token", second.data)

    def test_verify_email_rejects_invalid_token(self):
        self.register()
        user = User.objects.get(email="jane@example.com")

        response = self.client.post(
            reverse("accounts:verify-email"),
            self.verification_payload(user, token="invalid-token"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        user.refresh_from_db()
        self.assertFalse(user.email_verified)

    def test_verify_email_rejects_unknown_uid(self):
        response = self.client.post(
            reverse("accounts:verify-email"),
            {"uid": "not-a-valid-uid", "token": "whatever"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @override_settings(EMAIL_VERIFICATION_TIMEOUT=-1)
    def test_verify_email_rejects_expired_token(self):
        user = self.create_user(verified=False)
        payload = self.verification_payload(user)

        response = self.client.post(
            reverse("accounts:verify-email"),
            payload,
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        user.refresh_from_db()
        self.assertFalse(user.email_verified)

    def test_login_is_blocked_until_email_is_verified(self):
        self.create_user(verified=False)

        response = self.client.post(
            reverse("accounts:login"),
            {"email": "jane@example.com", "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_login_returns_token_for_verified_user(self):
        self.create_user(verified=True)

        response = self.client.post(
            reverse("accounts:login"),
            {"email": "JANE@example.com", "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["token"])
        self.assertTrue(response.data["user"]["email_verified"])

    def test_login_rejects_invalid_credentials(self):
        self.create_user(verified=True)

        response = self.client.post(
            reverse("accounts:login"),
            {"email": "jane@example.com", "password": "wrong-password"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_logout_deletes_auth_token(self):
        user = self.create_user(verified=True)
        token = Token.objects.create(user=user)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        response = self.client.post(reverse("accounts:logout"))

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Token.objects.filter(user=user).exists())

    def test_me_requires_authentication(self):
        response = self.client.get(reverse("accounts:me"))

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_me_returns_authenticated_user(self):
        user = self.create_user(verified=True)
        token = Token.objects.create(user=user)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        response = self.client.get(reverse("accounts:me"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["email"], user.email)

    def test_resend_verification_is_generic_for_unknown_email(self):
        response = self.client.post(
            reverse("accounts:resend-verification"),
            {"email": "nobody@example.com"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)

    def test_resend_verification_sends_email_for_unverified_user(self):
        user = self.create_user(verified=False)

        response = self.client.post(
            reverse("accounts:resend-verification"),
            {"email": user.email},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(user.email, mail.outbox[0].to)

    def test_resend_verification_does_not_email_verified_user(self):
        user = self.create_user(verified=True)

        response = self.client.post(
            reverse("accounts:resend-verification"),
            {"email": user.email},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)

    def test_password_reset_request_is_generic_for_unknown_email(self):
        response = self.client.post(
            reverse("accounts:password-reset"),
            {"email": "nobody@example.com"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)

    def test_password_reset_request_sends_email(self):
        user = self.create_user(verified=True)

        response = self.client.post(
            reverse("accounts:password-reset"),
            {"email": user.email},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(user.email, mail.outbox[0].to)

    def test_password_reset_confirm_changes_password_and_invalidates_token(self):
        user = self.create_user(verified=True)
        Token.objects.create(user=user)
        payload = self.reset_payload(user, "N3wPass!word")

        response = self.client.post(
            reverse("accounts:password-reset-confirm"),
            payload,
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        user.refresh_from_db()
        self.assertTrue(user.check_password("N3wPass!word"))
        self.assertFalse(Token.objects.filter(user=user).exists())

        reused = self.client.post(
            reverse("accounts:password-reset-confirm"),
            payload,
            format="json",
        )
        self.assertEqual(reused.status_code, status.HTTP_400_BAD_REQUEST)

    def test_password_reset_confirm_rejects_invalid_token(self):
        user = self.create_user(verified=True)

        response = self.client.post(
            reverse("accounts:password-reset-confirm"),
            self.reset_payload(user, "N3wPass!word", token="invalid-token"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        user.refresh_from_db()
        self.assertTrue(user.check_password(PASSWORD))

    def test_password_reset_confirm_rejects_weak_password(self):
        user = self.create_user(verified=True)

        response = self.client.post(
            reverse("accounts:password-reset-confirm"),
            self.reset_payload(user, "12345678"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("new_password", response.data)
        user.refresh_from_db()
        self.assertTrue(user.check_password(PASSWORD))

    def test_password_reset_verifies_unverified_user(self):
        user = self.create_user(verified=False)

        response = self.client.post(
            reverse("accounts:password-reset-confirm"),
            self.reset_payload(user, "N3wPass!word"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        user.refresh_from_db()
        self.assertTrue(user.email_verified)
