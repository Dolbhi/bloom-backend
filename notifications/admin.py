from django.contrib import admin

from .models import AlertDispatch, AlertPreference, Device, Notification


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "platform", "created_at", "updated_at")
    list_filter = ("platform",)
    search_fields = ("token", "user__email")
    list_select_related = ("user",)
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "kind", "title", "read_at", "dismissed_at", "expires_at", "created_at")
    list_filter = ("kind", "dismissed_at")
    search_fields = ("title", "body", "user__email")
    list_select_related = ("user",)
    readonly_fields = ("id", "created_at")


@admin.register(AlertPreference)
class AlertPreferenceAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "latitude", "longitude", "radius_km",
                    "bloom_alerts_enabled", "hay_fever_alerts_enabled", "updated_at")
    list_filter = ("bloom_alerts_enabled", "hay_fever_alerts_enabled")
    search_fields = ("user__email",)
    list_select_related = ("user",)
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(AlertDispatch)
class AlertDispatchAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "plant", "kind", "sent_on", "created_at")
    list_filter = ("kind", "sent_on")
    search_fields = ("user__email", "plant__common_name")
    list_select_related = ("user", "plant")
    raw_id_fields = ("user", "plant")
    readonly_fields = ("id", "created_at")
