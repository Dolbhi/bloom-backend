from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from notifications.demo import BLOOM, HAY_FEVER, MODERATION, DemoAlertError, send_demo_alert

from .models import User


def _send_demo_alerts(modeladmin, request, queryset, preset, label):
    sent, skipped = 0, []
    for user in queryset:
        try:
            send_demo_alert(user, preset)
        except DemoAlertError as error:
            skipped.append(f"{user.email}: {error}")
        else:
            sent += 1
    if sent:
        modeladmin.message_user(
            request,
            f"Sent a demo {label} to {sent} user(s). It shows in the app's Alerts tab.",
            messages.SUCCESS,
        )
    if skipped:
        modeladmin.message_user(request, "Skipped " + "; ".join(skipped), messages.WARNING)


@admin.action(description="Send demo alert: plant blooming nearby", permissions=["send_notification"])
def send_demo_bloom_alert(modeladmin, request, queryset):
    _send_demo_alerts(modeladmin, request, queryset, BLOOM, "bloom alert")


@admin.action(description="Send demo alert: hay fever risk", permissions=["send_notification"])
def send_demo_hay_fever_alert(modeladmin, request, queryset):
    _send_demo_alerts(modeladmin, request, queryset, HAY_FEVER, "hay-fever alert")


@admin.action(description="Send demo alert: sighting reviewed", permissions=["send_notification"])
def send_demo_moderation_alert(modeladmin, request, queryset):
    _send_demo_alerts(modeladmin, request, queryset, MODERATION, "sighting-reviewed notice")


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ("email",)
    list_display = (
        "email", "display_name", "role", "reputation", "is_email_verified",
        "reviewer_disabled", "is_active",
    )
    list_filter = ("role", "is_email_verified", "reviewer_disabled", "is_active", "is_staff")
    search_fields = ("email", "display_name")
    # Demo notifications for presentations (notifications/demo.py)
    actions = [send_demo_bloom_alert, send_demo_hay_fever_alert, send_demo_moderation_alert]
    # Change reputation by adding a Reputation event (admin_adjustment), so the log stays correct
    readonly_fields = ("reputation", "last_login", "date_joined")
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Profile", {"fields": ("display_name", "role", "reputation", "is_email_verified")}),
        ("Review access", {"fields": ("reviewer_disabled",)}),
        ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("email", "password1", "password2")}),
    )

    def has_send_notification_permission(self, request):
        """Demo-alert actions need the right to create notifications."""
        return request.user.has_perm("notifications.add_notification")
