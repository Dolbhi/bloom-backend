from datetime import timedelta

from django.core import mail
from django.core.cache import cache
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from core.tests.factories import make_plant, make_submission, make_user

PASSWORD = "correct-horse-battery-9"


class SignupLoginTests(APITestCase):
    def setUp(self):
        cache.clear()   # reset the auth throttle between tests

    def signup(self, email="bevan@example.com", password=PASSWORD, verified=False):
        res = self.client.post("/api/v1/auth/signup", {"email": email, "password": password, "display_name": "Bevan"})
        if verified and res.status_code == 201:
            from users.models import User

            User.objects.filter(email=email.strip().lower()).update(is_email_verified=True)
        return res

    def login(self, email="bevan@example.com", password=PASSWORD):
        return self.client.post("/api/v1/auth/login", {"email": email, "password": password})

    def test_signup_returns_user_and_tokens(self):
        res = self.signup()
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["user"]["email"], "bevan@example.com")
        self.assertEqual(res.data["user"]["reputation"], 0)
        self.assertFalse(res.data["user"]["can_moderate"])
        self.assertNotIn("access", res.data)
        self.assertNotIn("refresh", res.data)

    def test_email_is_case_insensitive(self):
        from users.models import User

        self.signup("Bevan@Example.com")
        self.assertEqual(self.signup("bevan@example.com").status_code, 409)
        User.objects.filter(email="bevan@example.com").update(is_email_verified=True)
        res = self.client.post("/api/v1/auth/login", {"email": "BEVAN@example.com", "password": PASSWORD})
        self.assertEqual(res.status_code, 200)

    def test_weak_password_rejected(self):
        res = self.signup(password="123")
        self.assertEqual(res.status_code, 400)
        self.assertIn("password", res.data)

    def test_password_is_hashed_not_stored_raw(self):
        from users.models import User

        self.signup()
        user = User.objects.get(email="bevan@example.com")
        self.assertNotEqual(user.password, PASSWORD)
        self.assertNotIn(PASSWORD, user.password)
        self.assertTrue(user.password.startswith(("pbkdf2_", "argon2", "bcrypt")))
        self.assertTrue(user.check_password(PASSWORD))

    def test_email_is_normalized_when_stored(self):
        from users.models import User

        self.signup("  Bevan@Example.com  ")
        self.assertTrue(User.objects.filter(email="bevan@example.com").exists())

    def test_login_returns_user_and_tokens(self):
        self.signup(verified=True)
        res = self.login()
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["user"]["email"], "bevan@example.com")
        self.assertIn("access", res.data)
        self.assertIn("refresh", res.data)

    def test_login_updates_last_login(self):
        from users.models import User

        self.signup(verified=True)
        User.objects.filter(email="bevan@example.com").update(last_login=None)
        res = self.login()
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIsNotNone(User.objects.get(email="bevan@example.com").last_login)

    def test_wrong_password_is_400(self):
        self.signup()
        res = self.login(password="nope-nope-nope")
        self.assertEqual(res.status_code, 400)

    def test_inactive_user_cannot_login(self):
        from users.models import User

        self.signup()
        User.objects.filter(email="bevan@example.com").update(is_active=False)
        res = self.login()
        self.assertEqual(res.status_code, 400)
        self.assertNotIn("access", res.data)

    def test_trailing_slash_also_works(self):
        self.assertEqual(self.client.post("/api/v1/auth/signup/", {
            "email": "slash@example.com", "password": PASSWORD}).status_code, 201)

    def test_refresh_rotates_and_blacklists_old_token(self):
        tokens = self.signup(verified=True).data
        # Signing up and logging in are separate operations when verification is required.
        login = self.login()
        tokens = login.data
        res = self.client.post("/api/v1/auth/refresh", {"refresh": tokens["refresh"]})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIn("access", res.data)
        self.assertIn("refresh", res.data)
        self.assertNotEqual(res.data["refresh"], tokens["refresh"])
        # Rotation blacklists the token that was just used.
        self.assertEqual(
            self.client.post("/api/v1/auth/refresh", {"refresh": tokens["refresh"]}).status_code, 401)
        # The rotated token still works.
        self.assertEqual(
            self.client.post("/api/v1/auth/refresh", {"refresh": res.data["refresh"]}).status_code, 200)

    def test_invalid_refresh_is_401(self):
        self.assertEqual(
            self.client.post("/api/v1/auth/refresh", {"refresh": "not-a-token"}).status_code, 401)

    def test_unverified_user_cannot_refresh_a_session(self):
        from users.models import User

        self.signup()
        user = User.objects.get(email="bevan@example.com")
        refresh = str(RefreshToken.for_user(user))
        res = self.client.post("/api/v1/auth/refresh", {"refresh": refresh})
        self.assertEqual(res.status_code, 403)

    def test_logout_requires_auth(self):
        tokens = self.signup(verified=True).data
        tokens = self.login().data
        self.client.credentials()
        self.assertEqual(
            self.client.post("/api/v1/auth/logout", {"refresh": tokens["refresh"]}).status_code, 401)

    def test_logout_blacklists_refresh(self):
        tokens = self.signup(verified=True).data
        tokens = self.login().data
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        self.assertEqual(
            self.client.post("/api/v1/auth/logout", {"refresh": tokens["refresh"]}).status_code, 204)
        self.assertEqual(
            self.client.post("/api/v1/auth/refresh", {"refresh": tokens["refresh"]}).status_code, 401)

    def test_logout_rejects_another_users_refresh(self):
        mine = self.signup(verified=True).data
        mine = self.login().data
        theirs = self.signup("other@example.com", verified=True).data
        theirs = self.login("other@example.com").data
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {mine['access']}")
        res = self.client.post("/api/v1/auth/logout", {"refresh": theirs["refresh"]})
        self.assertEqual(res.status_code, 400)
        # Their token must not be blacklisted by my request.
        self.assertEqual(
            self.client.post("/api/v1/auth/refresh", {"refresh": theirs["refresh"]}).status_code, 200)

    def test_logout_rejects_malformed_and_expired_refresh(self):
        tokens = self.signup(verified=True).data
        tokens = self.login().data
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")

        self.assertEqual(
            self.client.post("/api/v1/auth/logout", {"refresh": "not-a-token"}).status_code, 400)

        expired = RefreshToken(tokens["refresh"])
        expired.set_exp(lifetime=timedelta(seconds=-1))
        self.assertEqual(
            self.client.post("/api/v1/auth/logout", {"refresh": str(expired)}).status_code, 400)


class MeTests(APITestCase):
    def test_requires_login(self):
        self.assertEqual(self.client.get("/api/v1/users/me").status_code, 401)

    def test_rejects_invalid_and_expired_access_tokens(self):
        self.client.credentials(HTTP_AUTHORIZATION="Bearer not-a-real-token")
        self.assertEqual(self.client.get("/api/v1/users/me").status_code, 401)

        expired = AccessToken.for_user(make_user())
        expired.set_exp(lifetime=timedelta(seconds=-1))
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {expired}")
        self.assertEqual(self.client.get("/api/v1/users/me").status_code, 401)

    def test_profile_lists_own_submissions(self):
        user = make_user()
        make_submission(user=user)
        make_submission()   # someone else's
        self.client.force_authenticate(user)
        res = self.client.get("/api/v1/users/me")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data["submissions"]["results"]), 1)
        self.assertEqual(res.data["submissions"]["results"][0]["status"], "approved")
        self.assertIsNone(res.data["submissions"]["results"][0]["latest_review"])

    def test_change_display_name_only(self):
        user = make_user()
        self.client.force_authenticate(user)
        res = self.client.patch("/api/v1/users/me", {"display_name": "Bev", "reputation": 999, "role": "admin"})
        self.assertEqual(res.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.display_name, "Bev")
        self.assertEqual(user.reputation, 0)
        self.assertEqual(user.role, "user")

    def test_change_email_sends_verification_and_unverifies_account(self):
        user = make_user()
        self.client.force_authenticate(user)

        res = self.client.patch("/api/v1/users/me", {"email": "New.Address@example.com"})

        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["email"], "new.address@example.com")
        self.assertFalse(res.data["is_email_verified"])
        user.refresh_from_db()
        self.assertEqual(user.email, "new.address@example.com")
        self.assertFalse(user.is_email_verified)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["new.address@example.com"])

    def test_change_email_rejects_case_insensitive_duplicate(self):
        user = make_user()
        other = make_user()
        self.client.force_authenticate(user)

        res = self.client.patch("/api/v1/users/me", {"email": other.email.upper()})

        self.assertEqual(res.status_code, 409)
        user.refresh_from_db()
        self.assertNotEqual(user.email.casefold(), other.email.casefold())
        self.assertTrue(user.is_email_verified)
        self.assertEqual(len(mail.outbox), 0)

    def test_reputation_threshold_unlocks_review(self):
        from django.conf import settings

        rules = settings.BLOOM
        user = make_user(reputation=rules["MODERATOR_REPUTATION"])
        plant = make_plant()
        for _ in range(rules["REVIEWER_MIN_SUBMISSIONS"]):
            make_submission(user=user, plant=plant, status="approved")
        self.client.force_authenticate(user)
        self.assertTrue(self.client.get("/api/v1/users/me").data["can_moderate"])


class PublicProfileTests(APITestCase):
    def test_never_shows_email_or_removed_sightings(self):
        user = make_user()
        make_submission(user=user, status="approved")
        make_submission(user=user, status="removed")
        res = self.client.get(f"/api/v1/users/{user.id}")
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("email", res.data)
        self.assertEqual(len(res.data["submissions"]["results"]), 1)
