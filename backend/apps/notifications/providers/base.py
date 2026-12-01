"""Push provider interface. Errors never carry a token, a URL or a response body."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from apps.integrations.providers.base import (
    ProviderError,
    ProviderNotConfigured,
    ProviderRateLimited,
    ProviderUnavailable,
)

__all__ = [
    "ProviderNotConfigured",
    "ProviderRateLimited",
    "ProviderUnavailable",
    "PushMessage",
    "PushProvider",
    "PushRejected",
    "PushTokenInvalid",
]


class PushTokenInvalid(ProviderError):
    """The provider says this token is no longer valid (app removed, token rotated)."""

    code = "token_invalid"


class PushRejected(ProviderError):
    """The provider refused the message itself; retrying the same message cannot help."""

    code = "rejected"


@dataclass(frozen=True, slots=True)
class PushMessage:
    title: str
    body: str
    data: dict[str, str] = field(default_factory=dict)
    collapse_key: str = ""  # a repeat with the same key replaces the earlier message on the device
    high_priority: bool = False


class PushProvider(Protocol):
    name: str

    def send(self, token: str, message: PushMessage) -> None:
        """Returns normally on acceptance. Raises one of the errors above otherwise."""
