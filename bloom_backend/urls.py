"""URL configuration for the Bloom backend."""

from django.contrib import admin
from django.urls import include, path

from .views import health_check

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/auth/", include("accounts.urls")),
    path("health/", health_check, name="health-check"),
]
