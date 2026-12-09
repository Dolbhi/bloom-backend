from django.urls import path

from .views import (
    AlertPreferenceView,
    DeviceCollectionView,
    DeviceDetailView,
    NotificationDismissView,
    NotificationListView,
    NotificationReadView,
)

urlpatterns = [
    path("alerts/preferences", AlertPreferenceView.as_view(), name="alerts-preferences"),
    path("devices", DeviceCollectionView.as_view(), name="devices"),
    path("devices/<uuid:pk>", DeviceDetailView.as_view(), name="devices-detail"),
    path("notifications", NotificationListView.as_view(), name="notifications"),
    path("notifications/<uuid:pk>/read", NotificationReadView.as_view(), name="notifications-read"),
    path("notifications/<uuid:pk>/dismiss", NotificationDismissView.as_view(), name="notifications-dismiss"),
]
