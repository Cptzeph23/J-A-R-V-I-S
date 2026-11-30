"""Print operational findings and exit 1 when any check fails (for cron or an uptime monitor)."""

from __future__ import annotations

import json
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from apps.common import ops


class Command(BaseCommand):
    help = "Check queues, stuck work, sync freshness and backup age. Exit 1 on any failure."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--json", action="store_true", help="Machine-readable output.")
        parser.add_argument("--skip-backup", action="store_true", help="Do not check backup age.")

    def handle(self, *args: Any, **options: Any) -> None:
        findings = ops.run_all(timezone.now())
        if options["skip_backup"]:
            findings = [f for f in findings if f.name != "backup_age"]
        failed = [f for f in findings if not f.ok]
        if options["json"]:
            self.stdout.write(
                json.dumps(
                    {
                        "ok": not failed,
                        "checks": [
                            {"name": f.name, "ok": f.ok, "value": f.value, "limit": f.limit}
                            for f in findings
                        ],
                    }
                )
            )
        else:
            for f in findings:
                mark = "ok  " if f.ok else "FAIL"
                self.stdout.write(f"{mark} {f.name:34} {f.value:>18}  (limit {f.limit})")
        if failed:
            raise SystemExit(1)
