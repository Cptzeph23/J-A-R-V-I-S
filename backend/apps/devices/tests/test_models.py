from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.common.models import OwnedQuerySet
from apps.devices.models import Device, RefreshToken
from tests.factories import DeviceFactory, UserFactory

pytestmark = pytest.mark.django_db


def test_new_device_is_active():
    device = DeviceFactory()
    assert device.is_active
    device.revoked_at = timezone.now()
    assert not device.is_active


def test_invalid_platform_violates_the_check_constraint():
    with pytest.raises(IntegrityError), transaction.atomic():
        DeviceFactory(platform="playstation")


def test_deleting_a_user_cascades_to_devices_and_tokens():
    device = DeviceFactory()
    RefreshToken.objects.create(
        owner=device.owner,
        device=device,
        family_id=device.id,
        token_hash="h" * 64,
        expires_at=timezone.now(),
    )
    device.owner.delete()
    assert not Device.objects.exists()
    assert not RefreshToken.objects.exists()


def test_refresh_token_hash_is_unique():
    device = DeviceFactory()
    kwargs = {
        "owner": device.owner,
        "device": device,
        "family_id": device.id,
        "token_hash": "h" * 64,
        "expires_at": timezone.now(),
    }
    RefreshToken.objects.create(**kwargs)
    with pytest.raises(IntegrityError), transaction.atomic():
        RefreshToken.objects.create(**kwargs)


def test_for_owner_scopes_by_user_and_by_id():
    a, b = UserFactory(), UserFactory()
    mine = DeviceFactory(owner=a)
    DeviceFactory(owner=b)
    assert list(Device.objects.for_owner(a)) == [mine]
    assert list(Device.objects.for_owner(a.id)) == [mine]
    assert list(Device.objects.all().for_owner(b)) != [mine]
    assert isinstance(Device.objects.all(), OwnedQuerySet)


def test_refresh_token_expiry_check():
    device = DeviceFactory()
    token = RefreshToken(
        owner=device.owner, device=device, expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert token.is_expired()
