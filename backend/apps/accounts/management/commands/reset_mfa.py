"""Remove two-factor from an account when the authenticator and recovery codes are both lost.

Needs shell access to the server, which is the proof of ownership. Every device session of the
account is signed out too, so a session opened by someone else does not survive the reset.
The password is unchanged; sign in with it and enrol again.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from apps.accounts import lockout
from apps.accounts.models import MfaCredential, MfaRecoveryCode, User, normalize_email
from apps.accounts.services.mfa import lock_key
from apps.audit.recorder import record
from apps.devices.models import Device
from apps.devices.services.sessions import revoke_session


class Command(BaseCommand):
    help = "Turn two-factor off for an account and sign out all of its devices."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--email", required=True)
        parser.add_argument("--yes", action="store_true", help="Confirm the reset.")

    def handle(self, *args: Any, **options: Any) -> None:
        if not options["yes"]:
            raise CommandError("Add --yes to confirm. This signs out every device.")
        user = User.objects.filter(email=normalize_email(options["email"])).first()
        if user is None:
            raise CommandError("No such user.")
        with transaction.atomic():
            MfaCredential.objects.for_owner(user).delete()
            MfaRecoveryCode.objects.for_owner(user).delete()
            devices = list(Device.objects.for_owner(user).filter(revoked_at__isnull=True))
            for device in devices:
                revoke_session(device)
            record(
                "auth.mfa_reset",
                owner_id=user.id,
                actor="system",
                detail={"devices_signed_out": len(devices)},
            )
        lockout.reset(lock_key(user.id))
        self.stdout.write(
            self.style.SUCCESS(
                f"Two-factor removed for {user.email}; {len(devices)} device(s) signed out."
            )
        )
