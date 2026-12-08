from django.contrib import admin, messages
from rest_framework.exceptions import APIException

from core.choices import Decision
from moderation.services import decide_plant_edit

from .models import Plant, PlantEdit, TrackedPlant


@admin.register(Plant)
class PlantAdmin(admin.ModelAdmin):
    list_display = ("id", "common_name", "scientific_name", "family", "growth_habit", "allergen_level",
                    "status", "created_by", "created_at")
    list_filter = ("status", "growth_habit", "allergen_level")
    search_fields = ("common_name", "scientific_name", "family")
    raw_id_fields = ("created_by", "hero_submission")
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("common_name", "scientific_name", "description", "status")}),
        (
            "Traits",
            {
                "fields": ("family", "growth_habit", "allergen_level", "flowering_months"),
                "description": "allergen_level drives hay-fever alerts for users nearby.",
            },
        ),
        ("Photos and ownership", {"fields": ("hero_submission", "created_by")}),
        (
            "Bloom prediction parameters",
            {
                "fields": ("gdd_base_temp_c", "gdd_threshold", "bloom_duration_days", "chill_units_required"),
                "description": (
                    "Optional thermal-time model data. Leave blank to use the historical "
                    "sighting-based prediction. chill_units_required uses the Utah model."
                ),
            },
        ),
        ("Metadata", {"fields": ("created_at", "updated_at")}),
    )


def _decide(modeladmin, request, queryset, decision):
    for edit in queryset:
        try:
            decide_plant_edit(edit.pk, request.user, decision)
        except APIException as exc:
            modeladmin.message_user(request, f"#{edit.pk}: {exc.detail}", messages.WARNING)


@admin.action(description="Approve selected edits (applies them to the plant)")
def approve(modeladmin, request, queryset):
    _decide(modeladmin, request, queryset, Decision.APPROVE)


@admin.action(description="Reject selected edits")
def reject(modeladmin, request, queryset):
    _decide(modeladmin, request, queryset, Decision.REJECT)


@admin.register(PlantEdit)
class PlantEditAdmin(admin.ModelAdmin):
    list_display = ("id", "plant", "user", "status", "proposed_changes", "created_at")
    list_filter = ("status",)
    list_select_related = ("plant", "user")
    raw_id_fields = ("plant", "user")
    readonly_fields = ("status", "created_at", "updated_at")
    actions = [approve, reject]


@admin.register(TrackedPlant)
class TrackedPlantAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "plant", "created_at")
    list_select_related = ("user", "plant")
    raw_id_fields = ("user", "plant")
    readonly_fields = ("created_at",)
