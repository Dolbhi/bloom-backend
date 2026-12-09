from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken

from core.exceptions import Conflict

from .models import User
from .tokens import email_verification_token, password_reset_token
from .utils import decode_uid


class ReviewerEligibilitySerializer(serializers.Serializer):
    eligible = serializers.BooleanField()
    reason = serializers.CharField()
    disabled = serializers.BooleanField()
    reputation = serializers.IntegerField()
    reputation_required = serializers.IntegerField()
    submissions = serializers.IntegerField()
    submissions_required = serializers.IntegerField()
    declined_submissions = serializers.IntegerField()
    declined_percent = serializers.IntegerField()
    max_declined_percent = serializers.IntegerField()


class ReviewerStatusSerializer(serializers.Serializer):
    disabled = serializers.BooleanField()


class UserSerializer(serializers.ModelSerializer):
    """The logged-in user's own account (includes email)."""

    email = serializers.EmailField(required=False)
    can_moderate = serializers.BooleanField(read_only=True)
    reviewer_eligibility = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id", "email", "display_name", "reputation", "role", "is_email_verified",
            "can_moderate", "reviewer_disabled", "reviewer_eligibility",
        ]
        read_only_fields = [
            "id", "reputation", "role", "is_email_verified",
            "can_moderate", "reviewer_disabled", "reviewer_eligibility",
        ]

    def validate_email(self, value):
        value = User.objects.normalize_email(value)
        existing = User.objects.filter(email__iexact=value)
        if self.instance is not None:
            existing = existing.exclude(pk=self.instance.pk)
        if existing.exists():
            raise Conflict("An account with this email already exists.")
        return value

    def update(self, instance, validated_data):
        email = validated_data.get("email")
        email_changed = email is not None and email.casefold() != instance.email.casefold()
        if email_changed:
            validated_data["is_email_verified"] = False

        try:
            with transaction.atomic():
                return super().update(instance, validated_data)
        except IntegrityError as exc:
            if email_changed and User.objects.filter(email__iexact=email).exclude(pk=instance.pk).exists():
                raise Conflict("An account with this email already exists.") from exc
            raise

    @extend_schema_field(ReviewerEligibilitySerializer)
    def get_reviewer_eligibility(self, obj):
        return obj.reviewer_eligibility


class SignupSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    display_name = serializers.CharField(max_length=50, required=False, allow_blank=True, default="")

    def validate_email(self, value):
        value = User.objects.normalize_email(value)
        if User.objects.filter(email__iexact=value).exists():
            raise Conflict("An account with this email already exists.")
        return value

    def validate(self, attrs):
        candidate = User(email=attrs["email"], display_name=attrs.get("display_name", ""))
        try:
            password_validation.validate_password(attrs["password"], candidate)
        except DjangoValidationError as exc:   # weak password -> DRF field error
            raise serializers.ValidationError({"password": list(exc.messages)})
        return attrs

    def create(self, validated_data):
        try:
            return User.objects.create_user(**validated_data)
        except IntegrityError:
            # Two signups for the same email can pass validate_email at the same time;
            # the lower(email) unique constraint catches it, so return the same 409.
            raise Conflict("An account with this email already exists.")


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class RefreshSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class AuthResponseSerializer(serializers.Serializer):
    user = UserSerializer()
    access = serializers.CharField()
    refresh = serializers.CharField()


def auth_payload(user):
    refresh = RefreshToken.for_user(user)
    return {"user": UserSerializer(user).data, "access": str(refresh.access_token), "refresh": str(refresh)}


class UidTokenSerializer(serializers.Serializer):
    """Shared validation for flows driven by an emailed uid/token pair."""

    uid = serializers.CharField()
    token = serializers.CharField()

    def validate(self, attrs):
        uid = decode_uid(attrs["uid"])
        if uid is None:
            raise serializers.ValidationError({"uid": "Invalid user identifier."})
        try:
            user = User.objects.get(pk=uid)
        except (User.DoesNotExist, TypeError, ValueError):
            raise serializers.ValidationError({"uid": "Invalid user identifier."})
        attrs["user"] = user
        return attrs


class VerifyEmailSerializer(UidTokenSerializer):
    def validate(self, attrs):
        attrs = super().validate(attrs)
        user = attrs["user"]
        if user.is_email_verified:
            raise serializers.ValidationError({"token": "This email address has already been verified."})
        if not email_verification_token.check_token(user, attrs["token"]):
            raise serializers.ValidationError({"token": "This verification link is invalid or has expired."})
        return attrs


class ResendVerificationSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value):
        return User.objects.normalize_email(value)


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value):
        return User.objects.normalize_email(value)


class PasswordResetConfirmSerializer(UidTokenSerializer):
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        user = attrs["user"]
        if not password_reset_token.check_token(user, attrs["token"]):
            raise serializers.ValidationError({"token": "This password reset link is invalid or has expired."})
        try:
            password_validation.validate_password(attrs["new_password"], user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": list(exc.messages)})
        return attrs


class PublicUserSerializer(serializers.ModelSerializer):
    """Contributor profile (F14). Never includes the email."""

    display_name = serializers.CharField(source="public_name")

    class Meta:
        model = User
        fields = ["id", "display_name", "reputation", "date_joined"]
