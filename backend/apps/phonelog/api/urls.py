from django.urls import path

from . import views

urlpatterns = [
    path("calls/batch", views.CallBatchView.as_view(), name="phone-calls-batch"),
    path("messages/batch", views.MessageBatchView.as_view(), name="phone-messages-batch"),
    path("sms/financial/batch", views.FinancialSmsBatchView.as_view(), name="phone-sms-batch"),
    path("collection-settings", views.CollectionSettingsView.as_view(), name="phone-collection"),
    path("records", views.PurgeRecordsView.as_view(), name="phone-records"),
]
