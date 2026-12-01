"""In-memory push provider for tests: records sends and fails on demand."""

from __future__ import annotations

from .base import PushMessage, PushProvider


class FakePush:
    name = "fcm"

    def __init__(self) -> None:
        self.sent: list[tuple[str, PushMessage]] = []
        self._failures: list[Exception] = []
        self.always_fail: Exception | None = None

    def fail_next(self, *errors: Exception) -> None:
        self._failures.extend(errors)

    def send(self, token: str, message: PushMessage) -> None:
        if self._failures:
            raise self._failures.pop(0)
        if self.always_fail is not None:
            raise self.always_fail
        self.sent.append((token, message))


_: PushProvider = FakePush()  # the fake satisfies the interface
