from django.urls import path

from . import views

urlpatterns = [
    path("connect", views.IntegrationConnectView.as_view(), name="integration-connect"),
    path("oauth/callback", views.OAuthCallbackView.as_view(), name="integration-callback"),
    path("<uuid:pk>", views.IntegrationDetailView.as_view(), name="integration-detail"),
    path("<uuid:pk>/sync", views.IntegrationSyncView.as_view(), name="integration-sync"),
]
