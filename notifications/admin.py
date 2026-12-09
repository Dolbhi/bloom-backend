from django.contrib import admin

from .models import Device, Notification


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
