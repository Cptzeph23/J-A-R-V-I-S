from django.urls import path

from . import views

urlpatterns = [
    path("summary", views.SummaryView.as_view(), name="dashboard-summary"),
    path("spending", views.SpendingView.as_view(), name="dashboard-spending"),
    path("calls", views.CallsView.as_view(), name="dashboard-calls"),
    path("messages", views.MessagesView.as_view(), name="dashboard-messages"),
    path("email", views.EmailView.as_view(), name="dashboard-email"),
    path("activity", views.ActivityView.as_view(), name="dashboard-activity"),
]
