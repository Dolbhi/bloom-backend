from rest_framework import serializers

from .models import Device, Notification


class DeviceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Device
        fields = ["id", "token", "platform", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]


class DeviceRegisterSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=255)
    platform = serializers.ChoiceField(choices=Device.Platform.choices)


class NotificationSerializer(serializers.ModelSerializer):
    is_read = serializers.BooleanField(read_only=True)

    class Meta:
        model = Notification
        fields = [
            "id",
            "kind",
            "title",
            "body",
            "data",
            "created_at",
            "expires_at",
            "read_at",
            "dismissed_at",
            "is_read",
        ]
