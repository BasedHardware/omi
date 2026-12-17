"""Onboarding paywall experiments: trial terms (Test 1) and paywall placement (Test 3).

The server assigns each arm once, stores it, and checkout refuses free days on a non-yearly price to a
reader stored in ``yearly_only``. Released builds never ask, so they are never assigned or refused.
"""

import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

import routers.payment as payment  # noqa: E402
import routers.paywall_tests as paywall_tests_router  # noqa: E402
from routers.payment import CreateCheckoutRequest  # noqa: E402
from utils import new_owner_offer, omi_flags  # noqa: E402
from utils import onboarding_paywall_tests as tests  # noqa: E402

NOW = datetime(2026, 12, 9, tzinfo=timezone.utc)
FREE = new_owner_offer.Reader(plan_is_free=True, stripe_customer=False, play_history=False, trial_eligible=True)
MONTHLY = 'price_pro_monthly_test'

YEARLY = 'price_pro_yearly_test'


@pytest.fixture(autouse=True)
def no_flags_in_store(monkeypatch):
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(version=1, rules={}))


@pytest.fixture
def ios_superwall(monkeypatch):
    rule = omi_flags.FlagRule.from_doc(
        omi_flags.SUPERWALL_PAYWALL_FLAG_KEY, {'active': True, 'rollout_percentage': 100, 'platforms': ['ios']}
    )
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(version=1, rules={rule.key: rule}))


def _rules(*enabled, inactive=()):
    def resolve(key, uid):
        if key in enabled:
            return omi_flags.Resolved(enabled=True)
        if key in inactive:
            return omi_flags.Resolved(enabled=False)
        return None

    return resolve


class _Store:
    def __init__(self, record=None):
        self.record = dict(record or {})
        self.writes = []
        self.reads = 0

    def read(self):
        self.reads += 1
        return dict(self.record)

    def write(self, field, value):
        self.writes.append((field, value))
        self.record[field] = value


def _assign(uid='uid_1', *, resolve, store=None, reader=FREE, play_client=False, create=True, platform=None):
    store = store or _Store()
    calls = []

    def read_reader():
        calls.append('reader')
        return reader

    arms = tests.assign(
        uid,
        resolve=resolve,
        play_client=play_client,
        reader=read_reader,
        stored=store.read,
        store=store.write,
        create=create,
        now=NOW,
        platform=platform,
    )
    return arms, store, calls


def _uid_in(test, arm):
    for i in range(1000):
        uid = f'uid_{i}'
        if tests.arm_for(test, uid) == arm:
            return uid
    raise AssertionError(arm)


# --- assignment -----------------------------------------------------------------------------------


def test_no_rule_assigns_nobody_and_reads_nothing():
    arms, store, calls = _assign(resolve=_rules())
    assert arms == tests.Arms()
    assert store.writes == [] and store.reads == 0 and calls == []


def test_inactive_rules_assign_nobody():
    arms, store, _ = _assign(resolve=_rules(inactive=(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY)))
    assert arms == tests.Arms()
    assert store.writes == []


def test_enrolled_eligible_reader_gets_both_arms_stored_once():
    uid = 'uid_42'
    arms, store, calls = _assign(uid, resolve=_rules(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY))
    assert arms.trial_terms == tests.arm_for(tests.TRIAL_TERMS, uid)
    assert arms.placement == tests.arm_for(tests.PLACEMENT, uid)
    assert store.writes == [
        ('trial_terms', {'arm': arms.trial_terms, 'assigned_at': NOW}),
        ('placement', {'arm': arms.placement, 'assigned_at': NOW}),
    ]
    assert calls == ['reader']  # eligibility read once for both tests


def test_stored_arm_is_kept_without_rereading_eligibility():
    uid = _uid_in(tests.TRIAL_TERMS, tests.TRIAL_CONTROL)
    store = _Store({'trial_terms': {'arm': tests.YEARLY_ONLY}})
    paid = new_owner_offer.Reader(plan_is_free=False, stripe_customer=True, play_history=False, trial_eligible=False)
    arms, store, calls = _assign(uid, resolve=_rules(tests.TRIAL_TERMS_KEY), store=store, reader=paid)
    assert arms.trial_terms == tests.YEARLY_ONLY
    assert store.writes == [] and calls == []


def test_switching_the_rule_off_returns_everyone_to_the_shipped_paywall():
    store = _Store({'trial_terms': {'arm': tests.YEARLY_ONLY}, 'placement': {'arm': tests.BOTH}})
    arms, _, _ = _assign(resolve=_rules(inactive=(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY)), store=store)
    assert arms == tests.Arms()


@pytest.mark.parametrize(
    'reader',
    [
        new_owner_offer.Reader(plan_is_free=False, stripe_customer=False, play_history=False, trial_eligible=True),
        new_owner_offer.Reader(plan_is_free=True, stripe_customer=True, play_history=False, trial_eligible=True),
        new_owner_offer.Reader(plan_is_free=True, stripe_customer=False, play_history=True, trial_eligible=True),
        new_owner_offer.Reader(plan_is_free=True, stripe_customer=False, play_history=False, trial_eligible=False),
    ],
)
def test_ineligible_readers_are_left_out(reader):
    arms, store, _ = _assign(resolve=_rules(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY), reader=reader)
    assert arms == tests.Arms()
    assert store.writes == []


def test_google_play_builds_are_left_out():
    arms, store, _ = _assign(resolve=_rules(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY), play_client=True)
    assert arms == tests.Arms()
    assert store.writes == []


@pytest.mark.parametrize('platform', ['ios', None, ''])
@pytest.mark.parametrize('create', [False, True])
def test_reserved_platform_hides_even_stored_arms_without_overwriting_them(ios_superwall, platform, create):
    stored = _Store({'trial_terms': {'arm': tests.YEARLY_ONLY}, 'placement': {'arm': tests.BOTH}})
    arms, store, calls = _assign(
        resolve=_rules(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY), platform=platform, store=stored, create=create
    )
    assert arms == tests.Arms()
    assert store.writes == [] and calls == []
    arms, _, _ = _assign(
        resolve=_rules(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY), platform='android', store=store, create=False
    )
    assert arms == tests.Arms(trial_terms=tests.YEARLY_ONLY, placement=tests.BOTH)


def test_later_decline_offer_enrollment_hides_only_stored_trial_terms():
    store = _Store({'trial_terms': {'arm': tests.YEARLY_ONLY}, 'placement': {'arm': tests.BOTH}})
    resolve = _rules(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY, 'paywall-decline-offer')
    arms, _, _ = _assign(resolve=resolve, store=store, create=False)
    assert arms == tests.Arms(placement=tests.BOTH)
    assert store.writes == []


def test_decline_offer_readers_skip_trial_terms_but_not_placement():
    resolve = _rules(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY, 'paywall-decline-offer')
    arms, store, _ = _assign('uid_7', resolve=resolve)
    assert arms.trial_terms is None
    assert arms.placement == tests.arm_for(tests.PLACEMENT, 'uid_7')
    assert [field for field, _ in store.writes] == ['placement']


def test_arms_split_evenly_and_independently():
    uids = [f'uid_{i}' for i in range(6000)]
    terms = [tests.arm_for(tests.TRIAL_TERMS, uid) for uid in uids]
    places = [tests.arm_for(tests.PLACEMENT, uid) for uid in uids]
    for arm in tests.TRIAL_TERMS_ARMS:
        assert abs(terms.count(arm) / len(uids) - 1 / 2) < 0.03
    for arm in tests.PLACEMENT_ARMS:
        assert abs(places.count(arm) / len(uids) - 1 / 3) < 0.03
    # Independent salts: each placement arm is split about evenly between trial-terms arms.
    for place in tests.PLACEMENT_ARMS:
        inside = [t for t, p in zip(terms, places) if p == place]
        assert abs(inside.count(tests.YEARLY_ONLY) / len(inside) - 1 / 2) < 0.05
    # And the arm hash is not the rule's rollout hash.
    assert tests.TRIAL_TERMS_ARM_SALT != tests.TRIAL_TERMS_KEY
    assert tests.PLACEMENT_ARM_SALT != tests.PLACEMENT_KEY


def test_a_read_outside_onboarding_never_enrolls():
    resolve = _rules(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY)
    arms, store, calls = _assign(resolve=resolve, create=False)
    assert arms == tests.Arms()
    assert store.writes == [] and calls == []
    stored = _Store({'trial_terms': {'arm': tests.YEARLY_ONLY}})
    arms, _, _ = _assign(resolve=resolve, store=stored, create=False)
    assert arms == tests.Arms(trial_terms=tests.YEARLY_ONLY)


def test_unknown_stored_arm_is_reassigned_from_the_hash():
    uid = 'uid_9'
    store = _Store({'placement': {'arm': 'tuesday'}})
    arms, store, _ = _assign(uid, resolve=_rules(tests.PLACEMENT_KEY), store=store)
    assert arms.placement == tests.arm_for(tests.PLACEMENT, uid)


# --- checkout guard -------------------------------------------------------------------------------


@pytest.fixture
def prices(monkeypatch):
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', MONTHLY)
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', YEARLY)


def _refused(price_id, *, arm, enabled=True):
    resolve = _rules(tests.TRIAL_TERMS_KEY) if enabled else _rules(inactive=(tests.TRIAL_TERMS_KEY,))
    stored = {'trial_terms': {'arm': arm}} if arm else {}
    return tests.monthly_trial_refused('uid_1', price_id, resolve=resolve, stored=lambda: stored, platform=None)


def test_yearly_price_is_recognised(prices):
    assert tests.is_yearly_price(YEARLY)
    assert not tests.is_yearly_price(MONTHLY)
    assert not tests.is_yearly_price('price_unknown')
    assert not tests.is_yearly_price('')


def test_guard_refuses_monthly_free_days_only_for_a_stored_yearly_only_reader(prices):
    assert _refused(MONTHLY, arm=tests.YEARLY_ONLY)
    assert _refused('price_unknown', arm=tests.YEARLY_ONLY)  # anything not yearly fails closed
    assert not _refused(YEARLY, arm=tests.YEARLY_ONLY)
    assert not _refused(MONTHLY, arm=tests.TRIAL_CONTROL)
    assert not _refused(MONTHLY, arm=None)  # never asked: an older build keeps today's terms
    assert not _refused(MONTHLY, arm=tests.YEARLY_ONLY, enabled=False)  # rule off is the rollback


def test_guard_steps_aside_for_a_decline_offer_reader_enrolled_later(prices):
    stored = {'trial_terms': {'arm': tests.YEARLY_ONLY}}
    resolve = _rules(tests.TRIAL_TERMS_KEY, 'paywall-decline-offer')
    assert not tests.monthly_trial_refused('uid_1', MONTHLY, resolve=resolve, stored=lambda: stored, platform=None)


def _checkout(price_id, trial_days, stored, *, platform=None):
    captured = {}

    def create_session(uid, price_id, idempotency_key, **options):
        captured.update(options, price_id=price_id)
        return SimpleNamespace(url='https://checkout.stripe.com/c/pay/cs_test', id='cs_test')

    with (
        patch.object(payment, 'is_purchasable_price_id', return_value=True),
        patch.object(payment.subscription_utils, 'can_user_make_payment', return_value=(True, '')),
        patch.object(payment.subscription_utils, 'new_buyer_single_plan_violation', return_value=None),
        patch.object(payment, '_try_reactivate_subscription', return_value=None),
        patch.object(payment, 'play_client_refusal', return_value=None),
        patch.object(payment, '_new_buyer_checkout_currency', return_value=None),
        patch.object(payment.users_db, 'get_stripe_customer_id', return_value=None),
        patch.object(payment.play_subscriptions_db, 'is_play_customer', return_value=False),
        patch.object(payment.users_db, 'get_onboarding_paywall_test_arms', return_value=stored),
        patch.object(payment.omi_flags, 'resolve', side_effect=_rules(tests.TRIAL_TERMS_KEY)),
        patch.object(payment.stripe_utils, 'create_subscription_checkout_session', side_effect=create_session),
    ):
        result = payment.create_checkout_session_endpoint(
            CreateCheckoutRequest(price_id=price_id, trial_days=trial_days), uid='uid_1', x_app_platform=platform
        )
    return result, captured


YEARLY_ONLY_READER = {'trial_terms': {'arm': tests.YEARLY_ONLY}}


def test_checkout_refuses_a_monthly_trial_to_a_yearly_only_reader(prices):
    with pytest.raises(HTTPException) as excinfo:
        _checkout(MONTHLY, 7, YEARLY_ONLY_READER)
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail == 'trial_unavailable'


@pytest.mark.parametrize('platform', ['ios', None, ''])
def test_checkout_keeps_superwall_monthly_terms_on_reserved_platforms(prices, ios_superwall, platform):
    _, captured = _checkout(MONTHLY, 7, YEARLY_ONLY_READER, platform=platform)
    assert captured['trial_period_days'] == 7


def test_android_checkout_enforces_yearly_only_with_ios_superwall(prices, ios_superwall):
    with pytest.raises(HTTPException) as excinfo:
        _checkout(MONTHLY, 7, YEARLY_ONLY_READER, platform='android')
    assert excinfo.value.detail == 'trial_unavailable'


def test_checkout_keeps_the_yearly_trial_for_a_yearly_only_reader(prices):
    result, captured = _checkout(YEARLY, 7, YEARLY_ONLY_READER)
    assert result['session_id'] == 'cs_test'
    assert captured['trial_period_days'] == 7


def test_checkout_sells_monthly_charged_at_start_to_a_yearly_only_reader(prices):
    result, captured = _checkout(MONTHLY, None, YEARLY_ONLY_READER)
    assert result['session_id'] == 'cs_test'
    assert captured['trial_period_days'] is None


def test_checkout_keeps_the_monthly_trial_for_control_and_unassigned_readers(prices):
    for stored in ({'trial_terms': {'arm': tests.TRIAL_CONTROL}}, {}):
        _, captured = _checkout(MONTHLY, 7, stored)
        assert captured['trial_period_days'] == 7


# --- endpoint -------------------------------------------------------------------------------------


@pytest.mark.parametrize('platform, reserved', [('android', False), ('ios', True), (None, True)])
def test_endpoint_assigns_and_stores_only_on_unreserved_platform(ios_superwall, platform, reserved):
    writes = []
    with (
        patch.object(
            paywall_tests_router.omi_flags,
            'resolve',
            side_effect=_rules(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY),
        ),
        patch.object(paywall_tests_router.play_billing_config, 'client_uses_play', return_value=False),
        patch.object(paywall_tests_router.new_owner_offer, 'reader_for', return_value=FREE),
        patch.object(paywall_tests_router.users_db, 'get_onboarding_paywall_test_arms', return_value={}),
        patch.object(
            paywall_tests_router.users_db,
            'set_paywall_test_arm',
            side_effect=lambda uid, test, record: writes.append((uid, test, record['arm'])),
        ),
    ):
        response = paywall_tests_router.onboarding_paywall_tests_endpoint(
            assign=True, uid='uid_3', x_app_platform=platform, x_app_build='1000'
        )
    if reserved:
        assert response.trial_terms is None and response.placement is None
        assert writes == []
        return
    assert response.trial_terms == tests.arm_for(tests.TRIAL_TERMS, 'uid_3')
    assert response.placement == tests.arm_for(tests.PLACEMENT, 'uid_3')
    assert writes == [
        ('uid_3', 'trial_terms', response.trial_terms),
        ('uid_3', 'placement', response.placement),
    ]


@pytest.mark.parametrize('stored', [{}, {'trial_terms': {'arm': tests.YEARLY_ONLY}, 'placement': {'arm': tests.BOTH}}])
def test_endpoint_for_a_play_build_returns_no_arms(stored):
    with (
        patch.object(
            paywall_tests_router.omi_flags,
            'resolve',
            side_effect=_rules(tests.TRIAL_TERMS_KEY, tests.PLACEMENT_KEY),
        ),
        patch.object(paywall_tests_router.play_billing_config, 'client_uses_play', return_value=True),
        patch.object(paywall_tests_router.new_owner_offer, 'reader_for', return_value=FREE),
        patch.object(paywall_tests_router.users_db, 'get_onboarding_paywall_test_arms', return_value=stored),
        patch.object(paywall_tests_router.users_db, 'set_paywall_test_arm') as store,
    ):
        response = paywall_tests_router.onboarding_paywall_tests_endpoint(
            assign=True, uid='uid_3', x_app_platform='android', x_app_build='1000'
        )
    assert response.trial_terms is None and response.placement is None
    store.assert_not_called()


def test_a_trial_request_never_reactivates_a_cancel_scheduled_subscription(prices):
    """A stale free-trial button for a reader whose subscription is set to cancel is refused before the
    reactivation path, which would clear cancel_at_period_end and renew them."""
    with (
        patch.object(payment, 'is_purchasable_price_id', return_value=True),
        patch.object(payment.subscription_utils, 'can_user_make_payment', return_value=(True, '')),
        patch.object(payment.users_db, 'get_stripe_customer_id', return_value='cus_cancelling'),
        patch.object(payment.play_subscriptions_db, 'is_play_customer', return_value=False),
        patch.object(payment, '_try_reactivate_subscription') as reactivate,
    ):
        with pytest.raises(HTTPException) as excinfo:
            payment.create_checkout_session_endpoint(CreateCheckoutRequest(price_id=YEARLY, trial_days=7), uid='uid_1')
        assert excinfo.value.detail == 'trial_unavailable'
        reactivate.assert_not_called()
        # A plain resubscribe (no trial) still reaches reactivation.
        reactivate.return_value = {'status': 'reactivated', 'message': 'ok', 'next_billing_date': 1}
        result = payment.create_checkout_session_endpoint(CreateCheckoutRequest(price_id=YEARLY), uid='uid_1')
        assert result['status'] == 'reactivated'
        reactivate.assert_called_once()
