"""Local development settings. The key below is a development placeholder, not a secret."""

import os

os.environ.setdefault("DJANGO_SECRET_KEY", "dev-only-insecure-key-do-not-use-elsewhere")
os.environ.setdefault("LOG_JSON", "false")

from .base import *

DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
