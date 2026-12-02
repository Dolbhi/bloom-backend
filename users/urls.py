from django.urls import path

from .views import MeView, PublicUserView, ReviewerStatusView

urlpatterns = [
    path("me", MeView.as_view(), name="users-me"),
    path("<int:pk>/reviewer-status", ReviewerStatusView.as_view(), name="users-reviewer-status"),
    path("<int:pk>", PublicUserView.as_view(), name="users-detail"),
]
