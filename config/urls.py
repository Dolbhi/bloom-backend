from django.conf import settings
from django.contrib import admin
from django.db import connection
from django.http import Http404, JsonResponse
from django.urls import include, path, re_path
from django.views.static import serve
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from plants.views import CalendarView, PlantListView
from submissions.views import PhotoView, SubmissionCreateView

admin.site.site_header = "Bloom admin"
admin.site.site_title = "Bloom admin"


def health(request):
    """Render pings this to check the service is up. Kept DB-free so it stays fast."""
    return JsonResponse({"status": "ok"})


def db_check(request):
    """Manual check that Django can reach the database and PostGIS is enabled."""
    with connection.cursor() as cur:
        cur.execute("SELECT version(), postgis_version()")
        pg, postgis = cur.fetchone()
    return JsonResponse({"postgres": pg, "postgis": postgis})


def local_media(request, path):
    """Dev only: serve uploaded photos when PHOTO_STORAGE=local. In production photos come from the bucket.
    Settings are read per request (not at import) so the folder can change, e.g. in tests."""
    if settings.PHOTO_STORAGE != "local":
        raise Http404
    return serve(request, path, document_root=settings.MEDIA_ROOT)


# API paths have NO trailing slash; core.middleware.ApiTrailingSlashMiddleware also accepts one.
api_v1 = [
    path("auth/", include("users.urls_auth")),
    path("users/", include("users.urls")),
    path("plants", PlantListView.as_view(), name="plants-list"),
    path("plants/", include("plants.urls")),
    path("map/", include("specimens.urls_map")),
    path("specimens/", include("specimens.urls")),
    path("calendar", CalendarView.as_view(), name="calendar"),
    path("uploads/", include("submissions.urls_uploads")),
    path("photos/<path:key>", PhotoView.as_view(), name="photo-variant"),
    path("submissions", SubmissionCreateView.as_view(), name="submissions-create"),
    path("submissions/", include("submissions.urls")),
    path("moderation/", include("moderation.urls")),
    path("", include("notifications.urls")),
    path("", include("feedback.urls")),
]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", health),
    path("health/db/", db_check),
    path("api/v1/", include(api_v1)),
    # No trailing slash, like every /api/v1/ route: ApiTrailingSlashMiddleware strips it, so
    # "api/v1/schema/" here made /api/v1/schema/ redirect to itself forever (and broke Swagger).
    path("api/v1/schema", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    re_path(r"^media/(?P<path>.*)$", local_media),
]
