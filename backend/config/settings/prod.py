"""Production settings. Every sensitive value must come from the environment."""

from config.env import env_bool, env_int, env_list

from .base import *

DEBUG = False
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS")
if not ALLOWED_HOSTS:
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("ALLOWED_HOSTS must contain at least one host in production.")

# HS256 needs a key at least as long as the hash output (RFC 7518 section 3.2).
MIN_JWT_KEY_BYTES = 32
if len(JWT_SIGNING_KEY.encode("utf-8")) < MIN_JWT_KEY_BYTES:
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured(
        f"JWT_SIGNING_KEY (or DJANGO_SECRET_KEY when unset) must be at least "
        f"{MIN_JWT_KEY_BYTES} bytes in production."
    )

if not FIELD_ENCRYPTION_KEYS:
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("FIELD_ENCRYPTION_KEYS must be set in production.")

SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 31536000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", True)
SECURE_HSTS_PRELOAD = env_bool("SECURE_HSTS_PRELOAD", False)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# Only enable behind a reverse proxy that sets and sanitizes X-Forwarded-Proto.
if env_bool("USE_X_FORWARDED_PROTO", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Deliberately silenced `check --deploy` warnings (revisit if the design changes):
#  security.W003: the API authenticates with bearer tokens, not cookies, so CSRF
#                 middleware does not apply. Revisit if cookie/session auth is added.
#  security.W021: HSTS preload is irreversible in practice; enable only on purpose via
#                 SECURE_HSTS_PRELOAD=true after the domain is ready for it.
SILENCED_SYSTEM_CHECKS = ["security.W003", "security.W021"]
