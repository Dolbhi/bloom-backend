from django.conf import settings
from django.db.models import Avg, Count
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Feedback
from .permissions import CanSendFeedback
from .serializers import (
    FeedbackCreatedSerializer,
    FeedbackCreateSerializer,
    FeedbackSummaryEntrySerializer,
    FeedbackSummarySerializer,
)
from .throttling import FeedbackIPRateThrottle, FeedbackRateThrottle

SUMMARY_LIMIT_DEFAULT = 10
SUMMARY_LIMIT_MAX = 50


class FeedbackCreateView(APIView):
    permission_classes = [CanSendFeedback]
    throttle_classes = [FeedbackIPRateThrottle, FeedbackRateThrottle]

    @extend_schema(
        request=FeedbackCreateSerializer,
        responses={201: FeedbackCreatedSerializer},
        tags=["feedback"],
        description="Send app feedback. Works without logging in only while FEEDBACK_ALLOW_ANONYMOUS is on.",
    )
    def post(self, request):
        serializer = FeedbackCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user if request.user.is_authenticated else None
        feedback = serializer.save(user=user, event=settings.BLOOM["FEEDBACK_EVENT_TAG"])
        return Response(FeedbackCreatedSerializer(feedback).data, status=status.HTTP_201_CREATED)


class FeedbackSummaryView(APIView):
    permission_classes = [IsAdminUser]

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "event", OpenApiTypes.STR, required=False,
                description="Event tag to count. Defaults to the current FEEDBACK_EVENT_TAG; `all` counts every entry.",
            ),
            OpenApiParameter(
                "limit", OpenApiTypes.INT, required=False,
                description=f"Newest entries to include in `latest` (0–{SUMMARY_LIMIT_MAX}, default {SUMMARY_LIMIT_DEFAULT}).",
            ),
        ],
        responses={200: FeedbackSummarySerializer},
        tags=["feedback"],
    )
    def get(self, request):
        limit = self._limit(request.query_params.get("limit"))
        event = request.query_params.get("event")
        if event is None:
            event = settings.BLOOM["FEEDBACK_EVENT_TAG"] or "all"
        event = event.strip()

        entries = Feedback.objects.exclude(status=Feedback.Status.SPAM)
        if event != "all":
            entries = entries.filter(event=event)

        ratings = entries.aggregate(average=Avg("rating"), count=Count("rating"))
        by_kind = dict.fromkeys(Feedback.Kind.values, 0)
        by_kind.update(entries.order_by().values_list("kind").annotate(n=Count("id")))
        by_area = dict.fromkeys(Feedback.Area.values, 0)
        by_area.update(entries.order_by().values_list("area").annotate(n=Count("id")))
        average = ratings["average"]

        return Response({
            "event": None if event == "all" else event,
            "total": sum(by_kind.values()),
            "rating_count": ratings["count"],
            "average_rating": round(average, 2) if average is not None else None,
            "by_kind": by_kind,
            "by_area": by_area,
            "latest": FeedbackSummaryEntrySerializer(entries.order_by("-created_at")[:limit], many=True).data,
        })

    @staticmethod
    def _limit(raw):
        if raw in (None, ""):
            return SUMMARY_LIMIT_DEFAULT
        try:
            value = int(raw)
        except ValueError:
            value = -1
        if not 0 <= value <= SUMMARY_LIMIT_MAX:
            raise ValidationError({"limit": [f"Must be a whole number from 0 to {SUMMARY_LIMIT_MAX}."]})
        return value
