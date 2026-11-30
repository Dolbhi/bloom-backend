from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from .tokens import email_verification_token, password_reset_token
from .utils import decode_uid

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = (
            "id",
            "email",
            "full_name",
            "is_email_verified",
            "date_joined",
        )
        read_only_fields = fields


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    full_name = serializers.CharField(
        required=False, allow_blank=True, max_length=255
    )
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_email(self, value):
        email = value.strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise serializers.ValidationError(
                "An account with this email already exists."
            )
        return email

    def validate_password(self, value):
        validate_password(value)
        return value

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)


class UidTokenSerializer(serializers.Serializer):
    """Shared validation for workflows driven by an emailed uid/token pair."""

    uid = serializers.CharField()
    token = serializers.CharField()

    def validate(self, attrs):
        uid = decode_uid(attrs["uid"])
        if uid is None:
            raise serializers.ValidationError(
                {"uid": "Invalid user identifier."}
            )
        try:
            user = User.objects.get(pk=uid)
        except (User.DoesNotExist, TypeError, ValueError):
            raise serializers.ValidationError(
                {"uid": "Invalid user identifier."}
            )
        attrs["user"] = user
        return attrs


class VerifyEmailSerializer(UidTokenSerializer):
    def validate(self, attrs):
        attrs = super().validate(attrs)
        user = attrs["user"]
        if user.is_email_verified:
            raise serializers.ValidationError(
                {"token": "This email address has already been verified."}
            )
        if not email_verification_token.check_token(user, attrs["token"]):
            raise serializers.ValidationError(
                {"token": "This verification link is invalid or has expired."}
            )
        return attrs


class ResendVerificationSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value):
        return value.strip().lower()


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate(self, attrs):
        user = authenticate(
            request=self.context.get("request"),
            username=attrs["email"].strip().lower(),
            password=attrs["password"],
        )
        if user is None:
            raise serializers.ValidationError(
                {"detail": "Invalid email or password."}
            )
        if not user.is_email_verified:
            raise PermissionDenied(
                "Email address has not been verified yet."
            )
        attrs["user"] = user
        return attrs


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value):
        return value.strip().lower()


class PasswordResetConfirmSerializer(UidTokenSerializer):
    new_password = serializers.CharField(
        write_only=True, trim_whitespace=False
    )

    def validate_new_password(self, value):
        validate_password(value)
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        user = attrs["user"]
        if not password_reset_token.check_token(user, attrs["token"]):
            raise serializers.ValidationError(
                {"token": "This password reset link is invalid or has expired."}
            )
        return attrs
