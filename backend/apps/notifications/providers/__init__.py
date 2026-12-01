"""Provider lookup. Tests replace entries with `FakePush`."""

from __future__ import annotations

from .apns import ApnsProvider
from .base import PushProvider
from .fcm import FcmProvider

_PROVIDERS: dict[str, PushProvider] = {"fcm": FcmProvider(), "apns": ApnsProvider()}


def get_push_provider(name: str) -> PushProvider | None:
    return _PROVIDERS.get(name)
