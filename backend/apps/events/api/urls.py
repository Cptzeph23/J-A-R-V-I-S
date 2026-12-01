from django.urls import path

from .views import WebhookView

urlpatterns = [
    path("webhooks/<slug:provider>", WebhookView.as_view(), name="webhook"),
]
