"""Test settings: Celery runs tasks eagerly; everything else uses real services from the env."""

import os

os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-insecure-key-do-not-use-elsewhere")
os.environ.setdefault("LOG_JSON", "false")
os.environ.setdefault("LOG_LEVEL", "WARNING")

from config.env import env_str

from .base import *

DEBUG = False
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Throttle and lockout counters live in the cache. Use a dedicated Redis database so tests
# can flush it freely without touching Celery or any other data in database 0.
CACHES = {
    "default": {
        **CACHES["default"],
        "LOCATION": env_str("TEST_CACHE_URL", "redis://127.0.0.1:6379/15"),
        "KEY_PREFIX": "jarvis-test",
    }
}
