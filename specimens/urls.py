from django.urls import path

from .views import SpecimenDetailView

urlpatterns = [
    path("<uuid:pk>", SpecimenDetailView.as_view(), name="specimens-detail"),
]
