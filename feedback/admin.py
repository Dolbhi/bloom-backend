import io

from django.contrib import admin, messages
from django.http import HttpResponse
from django.utils import timezone

from .export import write_csv
from .models import Feedback


@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ("created_at", "kind", "rating", "area", "short_message", "status", "event", "logged_in", "platform")
    list_filter = ("kind", "rating", "area", "status", "event", "platform", "created_at")
    search_fields = ("message", "staff_note", "app_version")
    list_select_related = ("user",)
    date_hierarchy = "created_at"
    raw_id_fields = ("user",)
    actions = ["mark_reviewed", "mark_actioned", "mark_spam", "mark_new", "export_csv"]
    # What people sent stays as they sent it; the team only triages.
    readonly_fields = (
        "id", "created_at", "user", "kind", "rating", "area", "message",
        "device_id", "platform", "app_version", "event",
    )
    fields = readonly_fields + ("status", "staff_note")

    def has_add_permission(self, request):
        return False   # feedback only comes from the app

    @admin.display(description="message")
    def short_message(self, obj):
        return (obj.message[:80] + "…") if len(obj.message) > 80 else obj.message

    @admin.display(boolean=True, description="logged in")
    def logged_in(self, obj):
        return obj.user_id is not None

    def _set_status(self, request, queryset, status):
        count = queryset.update(status=status)
        self.message_user(request, f"Marked {count} feedback entr{'y' if count == 1 else 'ies'} as {status}.", messages.SUCCESS)

    @admin.action(description="Mark selected as reviewed", permissions=["change"])
    def mark_reviewed(self, request, queryset):
        self._set_status(request, queryset, Feedback.Status.REVIEWED)

    @admin.action(description="Mark selected as actioned", permissions=["change"])
    def mark_actioned(self, request, queryset):
        self._set_status(request, queryset, Feedback.Status.ACTIONED)

    @admin.action(description="Mark selected as spam (left out of the summary)", permissions=["change"])
    def mark_spam(self, request, queryset):
        self._set_status(request, queryset, Feedback.Status.SPAM)

    @admin.action(description="Mark selected as new", permissions=["change"])
    def mark_new(self, request, queryset):
        self._set_status(request, queryset, Feedback.Status.NEW)

    @admin.action(description="Export selected as CSV", permissions=["view"])
    def export_csv(self, request, queryset):
        buffer = io.StringIO()
        write_csv(queryset, buffer)
        stamp = timezone.now().strftime("%Y%m%d-%H%M")
        # utf-8-sig so Excel shows emoji and accents correctly
        response = HttpResponse(buffer.getvalue().encode("utf-8-sig"), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="feedback-{stamp}.csv"'
        return response
