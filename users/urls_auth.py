from django.urls import path
from django.contrib.auth import get_user_model
from django.conf import settings
from rest_framework.exceptions import PermissionDenied
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.views import TokenRefreshView

from .views import (
    LoginView,
    LogoutView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    ResendVerificationView,
    SignupView,
    VerifyEmailView,
)


class RefreshView(TokenRefreshView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request, *args, **kwargs):
        try:
            refresh = RefreshToken(str(request.data.get("refresh", "")))
            user_id = refresh.get("user_id")
            user = get_user_model().objects.filter(pk=user_id).first()
            if (
                user is not None
                and settings.BLOOM["REQUIRE_EMAIL_VERIFICATION"]
                and not user.is_email_verified
            ):
                raise PermissionDenied("Please verify your email address before signing in.")
        except (TokenError, TypeError, ValueError):
            pass
        return super().post(request, *args, **kwargs)


RefreshView = extend_schema_view(post=extend_schema(tags=["auth"]))(RefreshView)

urlpatterns = [
    path("signup", SignupView.as_view(), name="auth-signup"),
    path("login", LoginView.as_view(), name="auth-login"),
    path("refresh", RefreshView.as_view(), name="auth-refresh"),
    path("logout", LogoutView.as_view(), name="auth-logout"),
    path("verify-email", VerifyEmailView.as_view(), name="auth-verify-email"),
    path("resend-verification", ResendVerificationView.as_view(), name="auth-resend-verification"),
    path("password-reset", PasswordResetRequestView.as_view(), name="auth-password-reset"),
    path("password-reset/confirm", PasswordResetConfirmView.as_view(), name="auth-password-reset-confirm"),
]
