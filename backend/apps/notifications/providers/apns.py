"""APNs adapter: the interface exists, delivery does not (there is no iOS app yet).

A device that registers an apns token gets deliveries that fail permanently with
`provider_not_configured`, visibly, instead of silently never arriving.
"""

from __future__ import annotations

from .base import ProviderNotConfigured, PushMessage


class ApnsProvider:
    name = "apns"

    def send(self, token: str, message: PushMessage) -> None:
        raise ProviderNotConfigured("APNs delivery is not implemented until an iOS app exists.")
