"""Seed a deterministic dataset for load tests and local demos.

Run from backend/ against a database you can throw away:

    DJANGO_SETTINGS_MODULE=config.settings.dev DB_NAME=jarvis_load \\
    SEED_PASSWORD='...' python ../scripts/seed_dev_data.py --transactions 50000

It never runs against production settings and refuses a non-local database host. The password
comes from the environment (never an argument) so it stays out of shell history.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import random
import sys
from datetime import UTC, datetime, timedelta

import django

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", default="loadtest@example.invalid")
    parser.add_argument("--accounts", type=int, default=8)
    parser.add_argument("--transactions", type=int, default=50_000)
    parser.add_argument("--calls", type=int, default=20_000)
    parser.add_argument("--days", type=int, default=730)
    parser.add_argument("--seed", type=int, default=14)
    args = parser.parse_args()

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    sys.path.insert(0, os.getcwd())
    django.setup()

    from django.conf import settings
    from django.db import transaction

    if "prod" in os.environ["DJANGO_SETTINGS_MODULE"]:
        print("Refusing to seed with production settings.", file=sys.stderr)
        return 2
    if settings.DATABASES["default"]["HOST"] not in LOCAL_HOSTS:
        print("Refusing to seed a non-local database.", file=sys.stderr)
        return 2
    password = os.environ.get("SEED_PASSWORD", "")
    if not password:
        print("Set SEED_PASSWORD in the environment.", file=sys.stderr)
        return 2

    from apps.accounts.models import User
    from apps.devices.models import Device, DevicePlatform
    from apps.finance.models import (
        Category,
        FinancialAccount,
        Transaction,
        TransactionKind,
    )
    from apps.phonelog.models import CallDirection, CallRecord

    rng = random.Random(args.seed)  # noqa: S311  (reproducible test data, not security)
    now = datetime.now(UTC).replace(microsecond=0)

    with transaction.atomic():
        if User.objects.filter(email=args.email).exists():
            print("Seed user already exists; use a fresh database.", file=sys.stderr)
            return 2
        owner = User.objects.create_user(args.email, password)
        accounts = [
            FinancialAccount.objects.create(
                owner=owner, name=f"Account {i + 1}", type="mobile_money", currency="KES"
            )
            for i in range(args.accounts)
        ]
        categories = [
            Category.objects.create(owner=owner, name=name, essential=name in {"Rent", "Food"})
            for name in ("Rent", "Food", "Transport", "Airtime", "Utilities", "Leisure", "Other")
        ]
        rows: list[Transaction] = []
        for n in range(args.transactions):
            account = accounts[n % len(accounts)]
            posted = now - timedelta(seconds=rng.randrange(args.days * 86_400))
            income = rng.random() < 0.15
            amount = rng.randrange(50, 150_000) * 100
            kind = TransactionKind.INCOME if income else TransactionKind.EXPENSE
            rows.append(
                Transaction(
                    owner=owner,
                    account=account,
                    posted_at=posted,
                    posted_on=posted.date(),
                    amount_minor=amount if income else -amount,
                    currency="KES",
                    kind=kind.value,
                    description=f"Seed row {n}",
                    category=None if income else rng.choice(categories),
                    fingerprint=hashlib.sha256(f"seed-{args.seed}-{n}".encode()).hexdigest(),
                )
            )
        Transaction.objects.bulk_create(rows, batch_size=2_000)

        device = Device.objects.create(
            owner=owner, platform=DevicePlatform.ANDROID, name="Seed phone"
        )
        directions = [d.value for d in CallDirection]
        CallRecord.objects.bulk_create(
            [
                CallRecord(
                    owner=owner,
                    device=device,
                    source_record_id=f"seed-{n}",
                    direction=rng.choice(directions),
                    started_at=now - timedelta(seconds=rng.randrange(args.days * 86_400)),
                    duration_seconds=rng.randrange(0, 3_600),
                    counterpart_hash=hashlib.sha256(str(rng.randrange(500)).encode()).hexdigest(),
                )
                for n in range(args.calls)
            ],
            batch_size=2_000,
        )
    print(
        f"Seeded {args.email}: {args.accounts} accounts, {args.transactions} transactions, "
        f"{args.calls} calls."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
