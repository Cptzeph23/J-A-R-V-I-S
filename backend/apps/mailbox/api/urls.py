from django.urls import path

from . import views

urlpatterns = [path("messages", views.MailMessageListView.as_view(), name="mail-messages")]
