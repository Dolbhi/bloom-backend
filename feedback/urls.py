from django.urls import path

from .views import FeedbackCreateView, FeedbackSummaryView

urlpatterns = [
    path("feedback", FeedbackCreateView.as_view(), name="feedback-create"),
    path("feedback/summary", FeedbackSummaryView.as_view(), name="feedback-summary"),
]
