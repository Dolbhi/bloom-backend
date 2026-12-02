from django.urls import path

from .views import SubmissionDetailView, SubmissionReportCreateView

urlpatterns = [
    path("<int:pk>/reports", SubmissionReportCreateView.as_view(), name="submission-report-create"),
    path("<int:pk>", SubmissionDetailView.as_view(), name="submissions-detail"),
]
