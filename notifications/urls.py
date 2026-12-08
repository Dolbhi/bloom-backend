from django.urls import path

from .views import (
    DeviceCollectionView,
    DeviceDetailView,
    NotificationDismissView,
    NotificationListView,
    NotificationReadView,
)

urlpatterns = [
    path("devices", DeviceCollectionView.as_view(), name="devices"),
    path("devices/<uuid:pk>", DeviceDetailView.as_view(), name="devices-detail"),
    path("notifications", NotificationListView.as_view(), name="notifications"),
    path("notifications/<uuid:pk>/read", NotificationReadView.as_view(), name="notifications-read"),
    path("notifications/<uuid:pk>/dismiss", NotificationDismissView.as_view(), name="notifications-dismiss"),
]
