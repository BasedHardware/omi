"""Released desktop paywall wire fields retain the permanently-disabled answers."""

import os

import pytest

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from routers import users as users_router  # noqa: E402


@pytest.mark.parametrize('platform', [None, 'desktop', 'macos', 'windows', 'ios', 'android'])
def test_paywall_status_remains_false_without_any_entitlement_or_cache_lookup(platform):
    assert users_router.get_user_paywall_status('any-user', platform, platform).model_dump() == {'paywalled': False}
