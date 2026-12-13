from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import update_last_login
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from core.choices import PlantStatus, SubmissionStatus
from core.permissions import IsModerator
from core.pagination import CURSOR_PARAMETERS
from core.serializers import paginate_nested
from moderation.services import set_reviewer_disabled
from submissions.models import Submission, SubmissionPhoto
from submissions.serializers import GallerySubmissionSerializer, MySubmissionSerializer, with_latest_review

from .emails import send_password_reset_email, send_verification_email
from .models import User
from .serializers import (
    AuthResponseSerializer,
    LoginSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    PublicUserSerializer,
    RefreshSerializer,
    ResendVerificationSerializer,
    ReviewerEligibilitySerializer,
    ReviewerStatusSerializer,
    SignupSerializer,
    UserSerializer,
    VerifyEmailSerializer,
    auth_payload,
)
from .tokens import blacklist_user_tokens


class SignupView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(request=SignupSerializer, responses={201: AuthResponseSerializer}, tags=["auth"])
    def post(self, request):
        serializer = SignupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        # Update last_login *before* minting the token: Django's token hash includes
        # last_login, so changing it afterwards would invalidate the emailed link.
        update_last_login(None, user)
        send_verification_email(user)
        if settings.BLOOM["REQUIRE_EMAIL_VERIFICATION"] and not user.is_email_verified:
            return Response(
                {
                    "message": "Account created. Please verify your email before signing in.",
                    "user": UserSerializer(user).data,
                },
                status=status.HTTP_201_CREATED,
            )
        return Response(auth_payload(user), status=status.HTTP_201_CREATED)


class LoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def get_authenticate_header(self, request):
        # Preserve the API's validation-error response for bad credentials.
        return 'Bearer realm="api"'

    @extend_schema(request=LoginSerializer, responses={200: AuthResponseSerializer}, tags=["auth"])
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = authenticate(request, email=serializer.validated_data["email"], password=serializer.validated_data["password"])
        if user is None:
            # Same message for wrong email and wrong password, so nobody can probe which emails exist
            raise ValidationError({"non_field_errors": ["Email or password is incorrect."]})
        if settings.BLOOM["REQUIRE_EMAIL_VERIFICATION"] and not user.is_email_verified:
            raise PermissionDenied("Please verify your email address before logging in.")
        update_last_login(None, user)
        return Response(auth_payload(user))


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(request=RefreshSerializer, responses={204: None}, tags=["auth"])
    def post(self, request):
        serializer = RefreshSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            token = RefreshToken(serializer.validated_data["refresh"])
            if str(token["user_id"]) != str(request.user.id):
                raise ValidationError({"refresh": ["This token belongs to another user."]})
            token.blacklist()
        except TokenError as exc:
            raise ValidationError({"refresh": [str(exc)]})
        return Response(status=status.HTTP_204_NO_CONTENT)


class VerifyEmailView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(request=VerifyEmailSerializer, responses={200: UserSerializer}, tags=["auth"])
    def post(self, request):
        serializer = VerifyEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        user.is_email_verified = True
        user.save(update_fields=["is_email_verified"])
        return Response({"message": "Email verified successfully.", "user": UserSerializer(user).data})


class ResendVerificationView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(request=ResendVerificationSerializer, responses={202: None}, tags=["auth"])
    def post(self, request):
        serializer = ResendVerificationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = User.objects.filter(email__iexact=serializer.validated_data["email"]).first()
        if user is not None and user.is_active and not user.is_email_verified:
            send_verification_email(user)
        # Same response either way so the endpoint can't be used to probe which emails exist.
        return Response(
            {"message": "If an unverified account exists for this address, a verification email has been sent."},
            status=status.HTTP_202_ACCEPTED,
        )


class PasswordResetRequestView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(request=PasswordResetRequestSerializer, responses={202: None}, tags=["auth"])
    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = User.objects.filter(email__iexact=serializer.validated_data["email"]).first()
        if user is not None and user.is_active:
            send_password_reset_email(user)
        # Same response either way so the endpoint can't be used to probe which emails exist.
        return Response(
            {"message": "If an account exists for this address, a password reset email has been sent."},
            status=status.HTTP_202_ACCEPTED,
        )


class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(request=PasswordResetConfirmSerializer, responses={200: None}, tags=["auth"])
    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        user.set_password(serializer.validated_data["new_password"])
        user.save(update_fields=["password"])
        # A password reset signs the account out everywhere else.
        blacklist_user_tokens(user)
        return Response({"message": "Password reset successfully."})


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def _payload(self, request):
        data = UserSerializer(request.user).data
        submissions = with_latest_review(
            Submission.objects.filter(user=request.user).select_related("plant").order_by("-created_at")
        )
        data["submissions"] = paginate_nested(
            request, submissions, MySubmissionSerializer, {"request": request}
        )
        return data

    @extend_schema(
        parameters=CURSOR_PARAMETERS,
        responses=inline_serializer("Me", {
            "id": serializers.UUIDField(), "email": serializers.EmailField(),
            "display_name": serializers.CharField(), "reputation": serializers.IntegerField(),
            "role": serializers.CharField(), "is_email_verified": serializers.BooleanField(),
            "can_moderate": serializers.BooleanField(),
            "reviewer_disabled": serializers.BooleanField(),
            "reviewer_eligibility": ReviewerEligibilitySerializer(),
            "submissions": inline_serializer("MySubmissionsPage", {
                "next": serializers.CharField(allow_null=True),
                "previous": serializers.CharField(allow_null=True),
                "results": MySubmissionSerializer(many=True),
            }),
        }),
        tags=["users"],
    )
    def get(self, request):
        return Response(self._payload(request))

    @extend_schema(request=UserSerializer, responses=UserSerializer, tags=["users"])
    def patch(self, request):
        previous_email = request.user.email
        serializer = UserSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        if user.email.casefold() != previous_email.casefold():
            send_verification_email(user)
        return Response(self._payload(request))


class ReviewerStatusView(APIView):
    """Moderator switch to disable/enable review access regardless of the metrics."""

    permission_classes = [IsModerator]

    @extend_schema(
        request=ReviewerStatusSerializer,
        responses=inline_serializer("ReviewerStatusResponse", {
            "reviewer_disabled": serializers.BooleanField(),
        }),
        tags=["users"],
    )
    def patch(self, request, pk):
        user = get_object_or_404(User, pk=pk)
        serializer = ReviewerStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = set_reviewer_disabled(user.pk, request.user, serializer.validated_data["disabled"])
        return Response({"reviewer_disabled": user.reviewer_disabled})


class PublicUserView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        parameters=CURSOR_PARAMETERS,
        responses=inline_serializer("PublicProfile", {
            "id": serializers.UUIDField(), "display_name": serializers.CharField(),
            "reputation": serializers.IntegerField(), "date_joined": serializers.DateTimeField(),
            "submissions": inline_serializer("PublicProfileSubmissions", {
                "next": serializers.CharField(allow_null=True),
                "previous": serializers.CharField(allow_null=True),
                "results": GallerySubmissionSerializer(many=True),
            }),
        }),
        tags=["users"],
    )
    def get(self, request, pk):
        user = get_object_or_404(User, pk=pk, is_active=True)
        data = PublicUserSerializer(user).data
        approved = (
            Submission.objects.filter(
                user=user,
                status=SubmissionStatus.APPROVED,
                plant__status=PlantStatus.APPROVED,
            )
            .select_related("plant", "user")
            .prefetch_related(Prefetch("photos", queryset=SubmissionPhoto.objects.order_by("position", "created_at")))
            .order_by("-created_at")
        )
        data["submissions"] = paginate_nested(request, approved, GallerySubmissionSerializer, {"request": request})
        return Response(data)
