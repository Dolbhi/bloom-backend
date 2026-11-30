from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

User = get_user_model()

VALID_PAYLOAD = {
    "email": "jane@example.com",
    "password": "Str0ng-Passw0rd!",
    "password_confirm": "Str0ng-Passw0rd!",
    "first_name": "Jane",
    "last_name": "Doe",
}


class RegistrationTests(APITestCase):
    url = reverse("auth-register")

    def test_registers_user_with_hashed_password(self):
        response = self.client.post(self.url, VALID_PAYLOAD, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(email="jane@example.com")
        self.assertNotEqual(user.password, VALID_PAYLOAD["password"])
        self.assertTrue(user.check_password(VALID_PAYLOAD["password"]))
        self.assertTrue(user.password.startswith("pbkdf2_"))
        self.assertEqual(response.data["user"]["email"], "jane@example.com")
        self.assertIn("token", response.data)
        self.assertNotIn("password", response.data["user"])

    def test_normalizes_email_to_lowercase(self):
        payload = {**VALID_PAYLOAD, "email": "Jane@Example.COM"}

        response = self.client.post(self.url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(User.objects.filter(email="jane@example.com").exists())

    def test_rejects_duplicate_email_case_insensitively(self):
        User.objects.create_user(email="jane@example.com", password="Str0ng-Passw0rd!")
        payload = {**VALID_PAYLOAD, "email": "JANE@example.com"}

        response = self.client.post(self.url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)
        self.assertEqual(User.objects.count(), 1)

    def test_rejects_invalid_email(self):
        payload = {**VALID_PAYLOAD, "email": "not-an-email"}

        response = self.client.post(self.url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)

    def test_rejects_mismatched_passwords(self):
        payload = {**VALID_PAYLOAD, "password_confirm": "Different-Passw0rd!"}

        response = self.client.post(self.url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password_confirm", response.data)
        self.assertFalse(User.objects.exists())

    def test_rejects_weak_password(self):
        payload = {
            **VALID_PAYLOAD,
            "password": "password",
            "password_confirm": "password",
        }

        response = self.client.post(self.url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.data)
        self.assertFalse(User.objects.exists())

    def test_rejects_short_password(self):
        payload = {**VALID_PAYLOAD, "password": "Sh0rt!", "password_confirm": "Sh0rt!"}

        response = self.client.post(self.url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.data)

    def test_rejects_missing_fields(self):
        response = self.client.post(self.url, {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)
        self.assertIn("password", response.data)
        self.assertIn("password_confirm", response.data)


class LoginTests(APITestCase):
    url = reverse("auth-login")

    def setUp(self):
        self.user = User.objects.create_user(
            email="jane@example.com", password="Str0ng-Passw0rd!"
        )

    def test_login_returns_token(self):
        response = self.client.post(
            self.url,
            {"email": "jane@example.com", "password": "Str0ng-Passw0rd!"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["user"]["id"], self.user.id)
        self.assertTrue(Token.objects.filter(user=self.user).exists())

    def test_login_is_case_insensitive_for_email(self):
        response = self.client.post(
            self.url,
            {"email": "JANE@example.com", "password": "Str0ng-Passw0rd!"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_login_rejects_wrong_password(self):
        response = self.client.post(
            self.url,
            {"email": "jane@example.com", "password": "Wr0ng-Passw0rd!"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_login_rejects_unknown_email(self):
        response = self.client.post(
            self.url,
            {"email": "nobody@example.com", "password": "Str0ng-Passw0rd!"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_login_rejects_inactive_user(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])

        response = self.client.post(
            self.url,
            {"email": "jane@example.com", "password": "Str0ng-Passw0rd!"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class SessionTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="jane@example.com", password="Str0ng-Passw0rd!"
        )
        self.token = Token.objects.create(user=self.user)

    def test_me_requires_authentication(self):
        response = self.client.get(reverse("auth-me"))

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_me_returns_current_user(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

        response = self.client.get(reverse("auth-me"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["email"], "jane@example.com")

    def test_logout_deletes_token(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

        response = self.client.post(reverse("auth-logout"))

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Token.objects.filter(user=self.user).exists())

    def test_logout_requires_authentication(self):
        response = self.client.post(reverse("auth-logout"))

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class HealthTests(APITestCase):
    def test_health_endpoint(self):
        response = self.client.get(reverse("health"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), {"status": "ok"})
