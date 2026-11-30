from unittest.mock import patch

from django.core.cache import cache
from rest_framework.test import APITestCase
from rest_framework.throttling import ScopedRateThrottle

from core.tests.factories import make_user
from users.urls_auth import RefreshView
from users.views import (
    LoginView,
    LogoutView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    ResendVerificationView,
    SignupView,
    VerifyEmailView,
)

AUTH_ENDPOINTS = [
    ("/api/v1/auth/signup", SignupView),
    ("/api/v1/auth/login", LoginView),
    ("/api/v1/auth/refresh", RefreshView),
    ("/api/v1/auth/logout", LogoutView),
    ("/api/v1/auth/verify-email", VerifyEmailView),
    ("/api/v1/auth/resend-verification", ResendVerificationView),
    ("/api/v1/auth/password-reset", PasswordResetRequestView),
    ("/api/v1/auth/password-reset/confirm", PasswordResetConfirmView),
]


class AuthThrottlingTests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_every_auth_endpoint_uses_the_auth_scope(self):
        for path, view in AUTH_ENDPOINTS:
            with self.subTest(path=path):
                self.assertIn(ScopedRateThrottle, view.throttle_classes)
                self.assertEqual(view.throttle_scope, "auth")

    def test_every_auth_endpoint_returns_429_after_the_limit(self):
        user = make_user(is_email_verified=True)
        with patch.dict(ScopedRateThrottle.THROTTLE_RATES, {"auth": "2/min"}):
            for path, _view in AUTH_ENDPOINTS:
                with self.subTest(path=path):
                    cache.clear()   # every endpoint shares the "auth" scope, so isolate each one
                    self.client.force_authenticate(user)
                    statuses = [self.client.post(path, {}).status_code for _ in range(3)]
                    self.assertNotIn(429, statuses[:2], statuses)
                    self.assertEqual(statuses[-1], 429, statuses)
