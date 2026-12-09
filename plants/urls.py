from django.urls import path

from .views import (
    PlantDetailView,
    PlantEditCreateView,
    PlantSearchView,
    PlantSubmissionsView,
    TrackedPlantListView,
    TrackedPlantView,
)

urlpatterns = [
    path("search", PlantSearchView.as_view(), name="plants-search"),
    path("tracked", TrackedPlantListView.as_view(), name="plants-tracked"),
    path("<uuid:pk>", PlantDetailView.as_view(), name="plants-detail"),
    path("<uuid:pk>/track", TrackedPlantView.as_view(), name="plants-track"),
    path("<uuid:pk>/submissions", PlantSubmissionsView.as_view(), name="plants-submissions"),
    path("<uuid:pk>/edits", PlantEditCreateView.as_view(), name="plants-edits"),
]
