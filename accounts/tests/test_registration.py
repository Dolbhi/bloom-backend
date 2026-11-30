from django.contrib.auth import get_user_model
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from .utils import extract_uid_token

User = get_user_model()

PASSWORD = "S3cure-Passw0rd!"
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


@override_settings(EMAIL_BACKEND=EMAIL_BACKEND)
class RegistrationTests(APITestCase):
    def setUp(self):
        self.url = reverse("accounts:register")

    def test_register_creates_unverified_user_and_sends_email(self):
        response = self.client.post(
            self.url,
            {
                "email": "New.User@Example.com",
                "full_name": "New User",
                "password": PASSWORD,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(email="new.user@example.com")
        self.assertEqual(user.full_name, "New User")
        self.assertFalse(user.is_email_verified)
        self.assertTrue(user.check_password(PASSWORD))
        self.assertNotEqual(user.password, PASSWORD)
        self.assertEqual(response.data["user"]["email"], "new.user@example.com")
        self.assertFalse(response.data["user"]["is_email_verified"])

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["new.user@example.com"])
        self.assertIn("verify-email", message.body)

    def test_register_rejects_duplicate_email_case_insensitively(self):
        User.objects.create_user(
            email="taken@example.com", password=PASSWORD
        )

        response = self.client.post(
            self.url,
            {
                "email": "TAKEN@example.com",
                "password": PASSWORD,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 0)

    def test_register_rejects_weak_password(self):
        response = self.client.post(
            self.url,
            {"email": "weak@example.com", "password": "123"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.data)
        self.assertFalse(
            User.objects.filter(email="weak@example.com").exists()
        )

    def test_register_rejects_invalid_email(self):
        response = self.client.post(
            self.url,
            {"email": "not-an-email", "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)

    def test_full_registration_verification_login_flow(self):
        register = self.client.post(
            self.url,
            {"email": "flow@example.com", "password": PASSWORD},
            format="json",
        )

        self.assertEqual(register.status_code, status.HTTP_201_CREATED)
        uid, token = extract_uid_token(mail.outbox[0])

        verify = self.client.post(
            reverse("accounts:verify-email"),
            {"uid": uid, "token": token},
            format="json",
        )
        self.assertEqual(verify.status_code, status.HTTP_200_OK)

        login = self.client.post(
            reverse("accounts:login"),
            {"email": "flow@example.com", "password": PASSWORD},
            format="json",
        )
        self.assertEqual(login.status_code, status.HTTP_200_OK)
        self.assertIn("token", login.data)
