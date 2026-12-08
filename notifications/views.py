from django.db import IntegrityError, transaction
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

from .alerts import get_alert_preference
from .models import Device, Notification
from .serializers import (
    AlertPreferenceSerializer,
    DeviceRegisterSerializer,
    DeviceSerializer,
    NotificationSerializer,
)


class DeviceCollectionView(APIView):
    """Register (or refresh) the Expo push token for the caller's phone."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=DeviceRegisterSerializer,
        responses={200: DeviceSerializer, 201: DeviceSerializer},
        tags=["notifications"],
    )
    def post(self, request):
        serializer = DeviceRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        token = serializer.validated_data["token"]
        defaults = {"user": request.user, "platform": serializer.validated_data["platform"]}
        try:
            device, created = Device.objects.update_or_create(token=token, defaults=defaults)
        except IntegrityError:
            # A concurrent registration won the unique-token race; update that row instead.
            device = Device.objects.get(token=token)
            for field, value in defaults.items():
                setattr(device, field, value)
            device.save()
            created = False
        return Response(
            DeviceSerializer(device).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class DeviceDetailView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={204: None}, tags=["notifications"])
    def delete(self, request, pk):
        device = get_object_or_404(Device, pk=pk, user=request.user)
        device.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class NotificationListView(APIView):
    """Active (not dismissed/expired) notifications, newest first."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            *CURSOR_PARAMETERS,
            OpenApiParameter("unread", OpenApiTypes.BOOL, description="Only unread (true) or read (false) items"),
        ],
        responses=NotificationSerializer(many=True),
        tags=["notifications"],
    )
    def get(self, request):
        notifications = Notification.objects.filter(user=request.user).active()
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


class AlertPreferenceView(APIView):
    """Read or update where/how the caller receives bloom and hay-fever alerts.

    ``GET`` creates the defaults on first use. Saving ``lat``/``lng`` opts the user
    into the alert engine; sending both as ``null`` pauses location-based alerts.
    """

    permission_classes = [IsAuthenticated]

    def _payload(self, request):
        preference = get_alert_preference(request.user)
        return AlertPreferenceSerializer(preference).data

    @extend_schema(responses=AlertPreferenceSerializer, tags=["notifications"])
    def get(self, request):
        return Response(self._payload(request))

    def _update(self, request, partial):
        preference = get_alert_preference(request.user)
        serializer = AlertPreferenceSerializer(preference, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    @extend_schema(request=AlertPreferenceSerializer, responses=AlertPreferenceSerializer, tags=["notifications"])
    def put(self, request):
        return self._update(request, partial=False)

    @extend_schema(request=AlertPreferenceSerializer, responses=AlertPreferenceSerializer, tags=["notifications"])
    def patch(self, request):
        return self._update(request, partial=True)
