from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from core.pagination import CURSOR_PARAMETERS, CursorPagination, QueueCursorPagination
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from core import params
from core.choices import ModerationStatus
from core.permissions import IsModerator
from core.storage import photo_url
from plants.models import PlantEdit
from submissions.duplicates import possible_duplicates
from submissions.models import Submission, SubmissionReport

from . import services
from .models import ModerationLog, Review
from .serializers import (
    DecisionSerializer,
    ModerationLogSerializer,
    PlantEditDecisionSerializer,
    ReviewHistorySerializer,
    SubmissionDecisionSerializer,
    contributor_block,
)

QUEUE_TYPES = ("plant_edit", "report")


class QueueView(APIView):
    """Pending plant edits and open reports, with high-reputation reports first."""

    permission_classes = [IsModerator]

    @extend_schema(
        parameters=[
            OpenApiParameter("type", OpenApiTypes.STR, enum=list(QUEUE_TYPES)),
            *CURSOR_PARAMETERS,
        ],
        responses=OpenApiTypes.OBJECT,
        tags=["moderation"],
    )
    def get(self, request):
        kind = params.choice(request.query_params, "type", QUEUE_TYPES)
        items = []

        if kind in (None, "plant_edit"):
            edits = (
                PlantEdit.objects.filter(status=ModerationStatus.PENDING)
                .exclude(user=request.user)
                .select_related("plant", "user")
            )
            items += [
                {
                    "type": "plant_edit",
                    "id": e.id,
                    "plant": {"id": e.plant_id, "common_name": e.plant.common_name},
                    "proposed_changes": e.proposed_changes,
                    "contributor": contributor_block(e.user),
                    "created_at": e.created_at,
                    "queued_at": e.updated_at,
                }
                for e in edits
            ]

        if kind in (None, "report"):
            reports = (
                SubmissionReport.objects.filter(status=SubmissionReport.Status.OPEN)
                .exclude(submission__user=request.user)
                .select_related("submission__plant", "submission__user")
            )
            items += [
                {
                    "type": "report",
                    "id": report.id,
                    "submission_id": report.submission_id,
                    "thumbnail_url": photo_url(report.submission.photo_key, request, size="thumbnail"),
                    "plant_name": report.submission.plant.common_name,
                    "reason": report.reason,
                    "weight": report.weight,
                    "contributor": contributor_block(report.submission.user),
                    "created_at": report.created_at,
                    "queued_at": report.created_at,
                }
                for report in reports
            ]

        # Higher-reputation reports surface first; ties stay oldest-first. Plant edits
        # have no weight and follow reports. The synthetic key preserves cursor ordering.
        for item in items:
            weight_key = 10**18 - max(int(item.get("weight", 0)), 0)
            item["_queue_key"] = f"{weight_key:019d}:{item['queued_at'].isoformat()}"
        paginator = QueueCursorPagination()
        page = paginator.paginate_queryset(items, request, view=self)
        return paginator.get_paginated_response(page)


class ModerationLogView(APIView):
    """Append-only audit trail of every moderation action, newest first."""

    permission_classes = [IsModerator]

    @extend_schema(
        parameters=[
            OpenApiParameter("action", OpenApiTypes.STR, enum=list(ModerationLog.Action.values)),
            OpenApiParameter("target_type", OpenApiTypes.STR, enum=list(ModerationLog.TargetType.values)),
            OpenApiParameter("target_id", OpenApiTypes.STR),
            *CURSOR_PARAMETERS,
        ],
        responses=ModerationLogSerializer(many=True),
        tags=["moderation"],
    )
    def get(self, request):
        logs = ModerationLog.objects.select_related("actor", "target_user")
        action = params.choice(request.query_params, "action", ModerationLog.Action.values)
        target_type = params.choice(request.query_params, "target_type", ModerationLog.TargetType.values)
        target_id = params.uuid_value(request.query_params, "target_id")
        if action:
            logs = logs.filter(action=action)
        if target_type:
            logs = logs.filter(target_type=target_type)
        if target_id:
            logs = logs.filter(target_id=target_id)
        paginator = CursorPagination()
        page = paginator.paginate_queryset(logs, request, view=self)
        return paginator.get_paginated_response(ModerationLogSerializer(page, many=True).data)


def _decision_response(item_key, item_id, result):
    return {
        item_key: {"id": item_id, "status": result.status},
        "review": {
            "id": result.review.id,
            "decision": result.review.decision,
            "comment": result.review.comment,
            "submission_revision": result.review.submission_revision,
        },
        "reputation_changes": result.reputation_changes,
    }


class SubmissionReviewView(APIView):
    permission_classes = [IsModerator]

    @extend_schema(responses=OpenApiTypes.OBJECT, tags=["moderation"])
    def get(self, request, pk):
        s = get_object_or_404(Submission.objects.select_related("plant", "user"), pk=pk)
        history = Review.objects.filter(submission=s).select_related("reviewer").order_by("-created_at")
        return Response({
            "id": s.id,
            "status": s.status,
            "revision": s.revision,
            "photo_url": photo_url(s.photo_key, request, size="normal"),
            "plant": {"id": s.plant_id, "common_name": s.plant.common_name, "status": s.plant.status,
                      "scientific_name": s.plant.scientific_name},
            "lat": s.lat,
            "lng": s.lng,
            "bloom_start": s.bloom_start,
            "bloom_end": s.bloom_end,
            "description": s.description,
            "contributor": contributor_block(s.user),
            "is_own": s.user_id == request.user.id,
            "possible_duplicates": possible_duplicates(s),
            "previous_reviews": ReviewHistorySerializer(history, many=True).data,
            "reports": [
                {
                    "id": report.id,
                    "reason": report.reason,
                    "status": report.status,
                    "weight": report.weight,
                    "created_at": report.created_at,
                    "resolved_at": report.resolved_at,
                }
                for report in s.reports.order_by("-created_at")
            ],
            "created_at": s.created_at,
            "updated_at": s.updated_at,
        })


class SubmissionDecisionView(APIView):
    permission_classes = [IsModerator]

    @extend_schema(request=SubmissionDecisionSerializer, responses=OpenApiTypes.OBJECT, tags=["moderation"])
    def post(self, request, pk):
        submission = get_object_or_404(Submission, pk=pk)
        serializer = SubmissionDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = services.decide_submission(submission.pk, request.user, **serializer.validated_data)
        return Response(_decision_response("submission", submission.pk, result))


class PlantEditReviewView(APIView):
    permission_classes = [IsModerator]

    @extend_schema(responses=OpenApiTypes.OBJECT, tags=["moderation"])
    def get(self, request, pk):
        e = get_object_or_404(PlantEdit.objects.select_related("plant", "user"), pk=pk)
        plant = e.plant
        history = Review.objects.filter(plant_edit=e).select_related("reviewer").order_by("-created_at")
        return Response({
            "id": e.id,
            "status": e.status,
            "plant": {"id": plant.id, "common_name": plant.common_name, "status": plant.status},
            # Current values next to proposed ones, so the moderator can compare
            "current": {k: getattr(plant, k) for k in e.proposed_changes},
            "proposed_changes": e.proposed_changes,
            "reason": e.reason,
            "contributor": contributor_block(e.user),
            "is_own": e.user_id == request.user.id,
            "previous_reviews": ReviewHistorySerializer(history, many=True).data,
            "created_at": e.created_at,
        })


class PlantEditDecisionView(APIView):
    permission_classes = [IsModerator]

    @extend_schema(request=DecisionSerializer, responses=OpenApiTypes.OBJECT, tags=["moderation"])
    def post(self, request, pk):
        edit = get_object_or_404(PlantEdit, pk=pk)
        serializer = PlantEditDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = services.decide_plant_edit(edit.pk, request.user, **serializer.validated_data)
        return Response(_decision_response("plant_edit", edit.pk, result))


class SubmissionReportDismissView(APIView):
    permission_classes = [IsModerator]

    @extend_schema(
        request=OpenApiTypes.NONE,
        responses=inline_serializer("DismissedSubmissionReport", {
            "id": serializers.UUIDField(),
            "status": serializers.CharField(),
            "resolved_at": serializers.DateTimeField(),
        }),
        tags=["moderation"],
    )
    def post(self, request, pk):
        report = get_object_or_404(SubmissionReport, pk=pk)
        resolved = services.dismiss_submission_report(report.pk, request.user)
        return Response({
            "id": resolved.id,
            "status": resolved.status,
            "resolved_at": resolved.resolved_at,
        })
