from django.contrib import admin, messages
from django.contrib.gis.admin import GISModelAdmin
from django.utils.html import format_html
from rest_framework.exceptions import APIException

from core.choices import Decision
from core.storage import photo_url
from moderation.services import decide_submission

from .models import Submission, SubmissionPhoto


class SubmissionPhotoInline(admin.TabularInline):
    model = SubmissionPhoto
    extra = 0
    readonly_fields = ("id", "created_at")
    fields = ("photo_key", "user", "position", "created_at")


def _decide(modeladmin, request, queryset, decision):
    done = 0
    for submission in queryset:
        try:
            decide_submission(submission.pk, request.user, decision)
            done += 1
        except APIException as exc:
            modeladmin.message_user(request, f"#{submission.pk}: {exc.detail}", messages.WARNING)
    if done:
        modeladmin.message_user(request, f"{decision}: {done} submission(s).", messages.SUCCESS)


@admin.action(description="Take down selected public or hidden submissions")
def take_down(modeladmin, request, queryset):
    _decide(modeladmin, request, queryset, Decision.REMOVE)


@admin.action(description="Restore selected hidden submissions")
def restore(modeladmin, request, queryset):
    _decide(modeladmin, request, queryset, Decision.APPROVE)


@admin.register(Submission)
class SubmissionAdmin(GISModelAdmin):
    list_display = ("id", "thumb", "plant", "user", "status", "source", "revision", "bloom_start", "bloom_end",
                    "created_at")
    list_filter = ("status", "source")
    search_fields = ("plant__common_name", "user__email", "description", "source_id")
    list_select_related = ("plant", "user")
    autocomplete_fields = ("plant", "user")
    readonly_fields = ("photo", "status", "revision", "source", "source_id", "source_url", "photo_license",
                       "photo_attribution", "created_at", "updated_at")
    actions = [take_down, restore]
    ordering = ("-created_at",)
    inlines = [SubmissionPhotoInline]

    @admin.display(description="Photo")
    def thumb(self, obj):
        url = photo_url(obj.photo_key)
        return format_html('<img src="{}" style="height:40px">', url) if url else "-"

    @admin.display(description="Photo")
    def photo(self, obj):
        url = photo_url(obj.photo_key)
        return format_html('<img src="{}" style="max-height:300px">', url) if url else "-"
