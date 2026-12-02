from django.urls import path

from .views import SubmissionDetailView, SubmissionReportCreateView

urlpatterns = [
    path("<uuid:pk>/reports", SubmissionReportCreateView.as_view(), name="submission-report-create"),
    path("<uuid:pk>", SubmissionDetailView.as_view(), name="submissions-detail"),
]
