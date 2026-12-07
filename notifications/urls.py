from django.urls import path

from .views import (
    DeviceCreateView,
    DeviceDeleteView,
    NotificationDismissView,
    NotificationListView,
    NotificationReadView,
)

urlpatterns = [
    path("devices", DeviceCreateView.as_view(), name="devices-create"),
    path("devices/<uuid:pk>", DeviceDeleteView.as_view(), name="devices-delete"),
    path("notifications", NotificationListView.as_view(), name="notifications-list"),
    path("notifications/<uuid:pk>/read", NotificationReadView.as_view(), name="notifications-read"),
    path("notifications/<uuid:pk>/dismiss", NotificationDismissView.as_view(), name="notifications-dismiss"),
]
