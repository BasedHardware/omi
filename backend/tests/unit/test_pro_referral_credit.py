from copy import deepcopy

import pytest

from config import pro_referral as program
from config.subscription_promo import effective_promo_subscription_payload
from datetime import datetime, timezone

NOW = 1900000000


@pytest.mark.parametrize(
    'subscription',
    [
        {'plan': 'unlimited_v2', 'current_period_end': NOW + 100, 'stripe_subscription_id': 'sub'},
        {'plan': 'plus', 'status': 'inactive', 'current_period_end': NOW + 100, 'cancel_at_period_end': True},
        {'plan': 'operator', 'current_period_end': NOW + 100, 'provider': 'play'},
        {'plan': 'basic', 'trial_end': NOW + 100},
        {'plan': 'architect', 'status': 'trialing'},
        {'plan': 'unlimited', 'current_period_end': None},
    ],
)
def test_paid_or_trial_defers_without_mutation(subscription):
    user = {'subscription': subscription}
    original = deepcopy(user)
    patch, grants = program.credit_patch(user, NOW, 'friend')
    assert user == original
    assert set(patch) == {program.CREDIT} and not grants
    user.update(patch)
    user['subscription'] = {'plan': 'unlimited_v2', 'current_period_end': NOW + 10000000}
    updated, grants = program.credit_patch(user, NOW + 1000)
    user.update(updated)
    assert not grants and user[program.CREDIT] == {'seconds': program.MONTH, 'pending': ['friend']}
    assert program.credit_patch(user, NOW + 1001) == ({}, [])
    user['subscription'] = {'plan': 'basic'}
    patch, grants = program.credit_patch(user, NOW + 10000001)
    assert grants == ['friend']
    user.update(patch)
    assert user['subscription_promo']['expires_at'] == NOW + 10000001 + 30 * 86400
    assert program.credit_patch(user, NOW + 10000002) == ({}, [])


def test_pause_preserves_balance_and_does_not_count_another_grant():
    user, grants = program.credit_patch({}, NOW, 'friend')
    assert grants == ['friend']
    paid = {'plan': 'plus', 'current_period_end': NOW + 5000000}
    user.update(program.pause_patch(user, paid, NOW + 300))
    assert program.pause_patch(user, paid, NOW + 500) == {}
    assert user['subscription_promo']['status'] == 'paused'
    patch, grants = program.credit_patch(user, NOW + 5000001)
    assert not grants
    assert patch['subscription_promo']['expires_at'] == NOW + 5000001 + program.MONTH - 300


def test_partner_access_survives_and_months_stack():
    user = {'subscription_promo': {'source': 'partner', 'plan': 'plus', 'expires_at': NOW + 60}}
    for role in ('friend', 'inviter'):
        patch, grants = program.credit_patch(user, NOW, role)
        assert 'subscription_promo' not in patch and not grants
        user.update(patch)
    patch, grants = program.credit_patch(user, NOW + 61)
    assert grants == ['friend', 'inviter']
    user.update(patch)
    patch, grants = program.credit_patch(user, NOW + 62, 'inviter')
    assert grants == ['inviter']
    projected = effective_promo_subscription_payload(
        {}, patch['subscription_promo'], now=datetime.fromtimestamp(NOW + 62, timezone.utc)
    )
    assert projected['plan'] == 'unlimited_v2'
    assert projected['stripe_subscription_id'] is None
    assert projected['current_period_end'] == NOW + 61 + 3 * program.MONTH


def test_payment_intent_defers_only_until_organization_grant_ends():
    grant = {'plan': 'unlimited_v2', 'stripe_subscription_id': 'pi_org', 'current_period_end': NOW}
    user = {'subscription': grant.copy()}
    patch, grants = program.credit_patch(user, NOW - 1, 'friend')
    assert not grants and 'subscription_promo' not in patch
    user.update(patch)
    patch, grants = program.credit_patch(user, NOW + 1)
    assert grants == ['friend'] and patch['subscription_promo']['expires_at'] == NOW + 1 + program.MONTH
    assert user['subscription'] == grant
