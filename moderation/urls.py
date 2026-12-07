from django.urls import path

from .views import (
    ModerationLogView,
    PlantEditDecisionView,
    PlantEditReviewView,
    QueueView,
    SubmissionDecisionView,
    SubmissionReportDismissView,
    SubmissionReviewView,
)

urlpatterns = [
    path("queue", QueueView.as_view(), name="moderation-queue"),
    path("logs", ModerationLogView.as_view(), name="moderation-logs"),
    path("submissions/<uuid:pk>", SubmissionReviewView.as_view(), name="moderation-submission"),
    path("submissions/<uuid:pk>/decision", SubmissionDecisionView.as_view(), name="moderation-submission-decision"),
    path("reports/<uuid:pk>/dismiss", SubmissionReportDismissView.as_view(), name="moderation-report-dismiss"),
    path("plant-edits/<uuid:pk>", PlantEditReviewView.as_view(), name="moderation-plant-edit"),
    path("plant-edits/<uuid:pk>/decision", PlantEditDecisionView.as_view(), name="moderation-plant-edit-decision"),
]
