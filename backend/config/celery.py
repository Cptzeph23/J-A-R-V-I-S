"""Celery application. Defaults to production settings so a misconfigured worker fails closed."""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")

app = Celery("jarvis")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
