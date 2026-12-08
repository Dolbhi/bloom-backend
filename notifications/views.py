from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core import params
from core.pagination import CURSOR_PARAMETERS, CursorPagination

from .models import Device, Notification
from .serializers import DeviceRegisterSerializer, DeviceSerializer, NotificationSerializer


class DeviceCreateView(APIView):
    """Register (or refresh) the caller's Expo push token."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=DeviceRegisterSerializer,
        responses={200: DeviceSerializer, 201: DeviceSerializer},
        tags=["notifications"],
    )
    def post(self, request):
        serializer = DeviceRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        device, created = Device.objects.update_or_create(
            token=serializer.validated_data["token"],
            defaults={
                "user": request.user,
                "platform": serializer.validated_data["platform"],
            },
        )
        return Response(
            DeviceSerializer(device).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class DeviceDeleteView(APIView):
    """Remove one of the caller's registered devices."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses={204: None}, tags=["notifications"])
    def delete(self, request, pk):
        device = get_object_or_404(Device, pk=pk, user=request.user)
        device.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class NotificationListView(APIView):
    """The caller's active notifications, newest first."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter("unread", OpenApiTypes.BOOL, description="true = only unread, false = only read"),
            *CURSOR_PARAMETERS,
        ],
        responses=NotificationSerializer(many=True),
        tags=["notifications"],
    )
    def get(self, request):
        notifications = Notification.objects.filter(
            user=request.user,
            dismissed_at__isnull=True,
            expires_at__gt=timezone.now(),
        )
        unread = params.boolean(request.query_params, "unread")
        if unread is True:
            notifications = notifications.filter(read_at__isnull=True)
        elif unread is False:
            notifications = notifications.filter(read_at__isnull=False)
        paginator = CursorPagination()
        page = paginator.paginate_queryset(notifications, request, view=self)
        return paginator.get_paginated_response(NotificationSerializer(page, many=True).data)


class _NotificationActionView(APIView):
    permission_classes = [IsAuthenticated]

    def get_object(self, request, pk):
        return get_object_or_404(
            Notification.objects.select_for_update(),
            pk=pk,
            user=request.user,
        )


class NotificationReadView(_NotificationActionView):
    """Mark a notification read. Idempotent."""

    @extend_schema(request=OpenApiTypes.NONE, responses=NotificationSerializer, tags=["notifications"])
    def post(self, request, pk):
        with transaction.atomic():
            notification = self.get_object(request, pk)
            if notification.read_at is None:
                notification.read_at = timezone.now()
                notification.save(update_fields=["read_at"])
        return Response(NotificationSerializer(notification).data)


class NotificationDismissView(_NotificationActionView):
    """Dismiss a notification. Idempotent; dismissed items leave the list."""

    @extend_schema(request=OpenApiTypes.NONE, responses=NotificationSerializer, tags=["notifications"])
    def post(self, request, pk):
        with transaction.atomic():
            notification = self.get_object(request, pk)
            if notification.dismissed_at is None:
                notification.dismissed_at = timezone.now()
                notification.save(update_fields=["dismissed_at"])
        return Response(NotificationSerializer(notification).data)
