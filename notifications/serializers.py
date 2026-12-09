from rest_framework import serializers

from .models import AlertPreference, Device, Notification


class DeviceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Device
        fields = ["id", "token", "platform", "created_at", "updated_at"]


class DeviceRegisterSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=255)
    platform = serializers.ChoiceField(choices=Device.Platform.choices)

    def validate_token(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("This field may not be blank.")
        return value


class NotificationSerializer(serializers.ModelSerializer):
    is_read = serializers.BooleanField(read_only=True)

    class Meta:
        model = Notification
        fields = [
            "id", "kind", "title", "body", "data",
            "created_at", "expires_at", "read_at", "dismissed_at", "is_read",
        ]


class AlertPreferenceSerializer(serializers.ModelSerializer):
    """User alert settings. ``lat``/``lng`` follow the same names as the read APIs."""

    lat = serializers.FloatField(source="latitude", required=False, allow_null=True)
    lng = serializers.FloatField(source="longitude", required=False, allow_null=True)

    class Meta:
        model = AlertPreference
        fields = [
            "lat", "lng", "radius_km",
            "bloom_alerts_enabled", "hay_fever_alerts_enabled", "updated_at",
        ]
        read_only_fields = ["updated_at"]

    def validate_radius_km(self, value):
        if not 1 <= value <= 500:
            raise serializers.ValidationError("Must be between 1 and 500 km.")
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        lat = attrs.get("latitude", getattr(self.instance, "latitude", None))
        lng = attrs.get("longitude", getattr(self.instance, "longitude", None))

        if (lat is None) != (lng is None):
            raise serializers.ValidationError({"lat": "Send both lat and lng, or neither."})
        if lat is not None and not -90 <= lat <= 90:
            raise serializers.ValidationError({"lat": "Must be between -90 and 90."})
        if lng is not None and not -180 <= lng <= 180:
            raise serializers.ValidationError({"lng": "Must be between -180 and 180."})
        return attrs
