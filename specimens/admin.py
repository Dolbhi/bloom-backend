from django.contrib import admin
from django.contrib.gis.admin import GISModelAdmin
from django.db.models import Count
from django.utils.html import format_html

from core.storage import photo_url
from submissions.models import Submission

from .models import ExternalSighting, Specimen


class SubmissionInline(admin.TabularInline):
    model = Submission
    fk_name = "specimen"
    extra = 0
    can_delete = False
    show_change_link = True
    fields = ("id", "user", "status", "observed_at", "bloom_start", "bloom_end", "specimen_pinned")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


class ExternalSightingInline(admin.TabularInline):
    model = ExternalSighting
    extra = 0
    can_delete = False
    show_change_link = True
    fields = ("id", "source", "source_id", "observed_at", "bloom_start", "bloom_end")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Specimen)
class SpecimenAdmin(GISModelAdmin):
    """Lock a specimen after fixing its members by hand so regroup_specimens leaves it alone."""

    list_display = ("id", "plant", "lat", "lng", "locked", "submission_total", "external_total", "created_at")
    list_filter = ("locked",)
    search_fields = ("plant__common_name", "plant__scientific_name")
    autocomplete_fields = ("plant",)
    readonly_fields = ("created_at", "updated_at")
    inlines = [SubmissionInline, ExternalSightingInline]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("plant").annotate(
            submission_total=Count("submissions", distinct=True),
            external_total=Count("external_sightings", distinct=True),
        )

    @admin.display(description="Submissions", ordering="submission_total")
    def submission_total(self, obj):
        return obj.submission_total

    @admin.display(description="External", ordering="external_total")
    def external_total(self, obj):
        return obj.external_total


@admin.register(ExternalSighting)
class ExternalSightingAdmin(GISModelAdmin):
    list_display = ("id", "thumb", "plant", "source", "source_id", "observed_at", "specimen")
    list_filter = ("source",)
    search_fields = ("plant__common_name", "source_id", "photo_attribution")
    list_select_related = ("plant", "specimen__plant")
    autocomplete_fields = ("plant",)
    raw_id_fields = ("specimen",)
    readonly_fields = ("photo", "created_at", "updated_at")
    ordering = ("-observed_at",)

    @admin.display(description="Photo")
    def thumb(self, obj):
        url = photo_url(obj.photo_key) if obj.photo_key else None
        return format_html('<img src="{}" style="height:40px">', url) if url else "-"

    @admin.display(description="Photo")
    def photo(self, obj):
        url = photo_url(obj.photo_key) if obj.photo_key else None
        return format_html('<img src="{}" style="max-height:300px">', url) if url else "-"
