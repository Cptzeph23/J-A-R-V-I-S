from django.urls import path

from .views import DeviceDetailView, DeviceListView, DevicePushTokenView

urlpatterns = [
    path("devices", DeviceListView.as_view(), name="device-list"),
    path("devices/<uuid:pk>", DeviceDetailView.as_view(), name="device-detail"),
    path("devices/<uuid:pk>/push-token", DevicePushTokenView.as_view(), name="device-push-token"),
]
