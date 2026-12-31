"""Onboarding paywall experiments: trial terms (Test 1) and paywall placement (Test 3).

The server assigns each arm once, stores it, and checkout refuses free days on a non-yearly price to a
reader stored in ``yearly_only``. Released builds never ask, so they are never assigned or refused.
"""

import asyncio
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import BackgroundTasks, HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from database import onboarding_paywall_tests as paywall_db  # noqa: E402
import routers.payment as payment  # noqa: E402
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore  # noqa: E402
from models.users import PlanType  # noqa: E402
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
            background_tasks=BackgroundTasks(), assign=True, uid='uid_3', x_app_platform=platform, x_app_build='1000'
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
            background_tasks=BackgroundTasks(), assign=True, uid='uid_3', x_app_platform='android', x_app_build='1000'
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


# --- hard or soft, start or end ---------------------------------------------------------------------

FOUR_ARMS = '{"arms": {"soft_start": 25, "hard_start": 25, "soft_end": 25, "hard_end": 25}}'


def _hard_rules(payload=FOUR_ARMS, *also):
    def resolve(key, uid):
        if key == tests.HARD_POSITION_FLAG_KEY:
            return omi_flags.Resolved(enabled=True, payload=payload)
        return omi_flags.Resolved(enabled=True) if key in also else None

    return resolve


def _uid_in_paywall_arm(name, payload=FOUR_ARMS):
    arms = tests.paywall_arms(payload)
    for i in range(1000):
        if tests.paywall_arm_for(arms, f'uid_{i}').name == name:
            return f'uid_{i}'
    raise AssertionError(name)


def test_payload_names_the_four_built_in_arms_by_weight():
    arms = tests.paywall_arms(FOUR_ARMS)
    assert [(a.name, a.position, a.dismissible, a.weight) for a in arms] == [
        ('soft_start', 'start', True, 25.0),
        ('hard_start', 'start', False, 25.0),
        ('soft_end', 'end', True, 25.0),
        ('hard_end', 'end', False, 25.0),
    ]


def test_payload_can_define_a_new_arm_without_code():
    payload = '{"arms": {"soft_start": 1, "late_lock": {"weight": 3, "position": "end", "dismissible": false}}}'
    arms = tests.paywall_arms(payload)
    assert arms[1] == tests.PaywallArm('late_lock', 3.0, 'end', False)
    # A built-in arm's behaviour can be restated but an unknown arm must say both.
    assert tests.paywall_arms('{"arms": {"late_lock": {"weight": 3, "position": "end"}}}') == ()
    assert tests.paywall_arms('{"arms": {"late_lock": 3}}') == ()


@pytest.mark.parametrize(
    'payload',
    [
        None,
        '',
        'not json',
        '[]',
        '{}',
        '{"arms": {}}',
        '{"arms": []}',
        '{"arms": {"soft_start": 0, "hard_start": 0}}',
        '{"arms": {"soft_start": -1, "hard_start": 2}}',
        '{"arms": {"soft_start": "25"}}',
        '{"arms": {"soft_start": true}}',
        '{"arms": {"soft_start": 50, "hard_strat": 50}}',
        '{"arms": {"soft_start": 1, "x": {"weight": 1, "position": "middle", "dismissible": true}}}',
        '{"arms": {"soft_start": 1, "x": {"weight": 1, "position": "end", "dismissible": "no"}}}',
    ],
)
def test_a_wrong_payload_enrolls_nobody(payload):
    assert tests.paywall_arms(payload) == ()
    arms, store, calls = _assign(resolve=_hard_rules(payload))
    assert arms == tests.Arms()
    assert store.writes == [] and calls == []


def test_no_rule_or_an_inactive_rule_enrolls_nobody_in_the_hard_position_test():
    stored = _Store({'hard_position': {'arm': 'hard_end'}})
    arms, store, _ = _assign(resolve=_rules(inactive=(tests.HARD_POSITION_FLAG_KEY,)), store=stored)
    assert arms == tests.Arms() and store.writes == []
    arms, store, _ = _assign(resolve=_rules(), store=_Store({'hard_position': {'arm': 'hard_end'}}))
    assert arms == tests.Arms() and store.writes == []


def test_an_eligible_reader_is_assigned_once_and_told_position_and_dismissible():
    uid = _uid_in_paywall_arm('hard_end')
    arms, store, calls = _assign(uid, resolve=_hard_rules())
    assert arms.hard_position == tests.PaywallArm('hard_end', 25.0, 'end', False)
    assert store.writes == [('hard_position', {'arm': 'hard_end', 'assigned_at': NOW})]
    assert calls == ['reader']
    # The stored arm is returned later with no eligibility read, even to a reader who has paid since.
    paid = new_owner_offer.Reader(plan_is_free=False, stripe_customer=True, play_history=False, trial_eligible=False)
    arms, store, calls = _assign(uid, resolve=_hard_rules(), store=store, reader=paid, create=False)
    assert arms.hard_position.name == 'hard_end'
    assert len(store.writes) == 1 and calls == []


def test_weights_decide_the_shares_and_zero_weight_gets_no_new_reader():
    arms = tests.paywall_arms('{"arms": {"soft_start": 70, "hard_start": 0, "soft_end": 10, "hard_end": 20}}')
    names = [tests.paywall_arm_for(arms, f'uid_{i}').name for i in range(8000)]
    assert names.count('hard_start') == 0
    assert abs(names.count('soft_start') / len(names) - 0.70) < 0.03
    assert abs(names.count('soft_end') / len(names) - 0.10) < 0.03
    assert abs(names.count('hard_end') / len(names) - 0.20) < 0.03
    for payload in (FOUR_ARMS, '{"arms": {"hard_start": 50, "hard_after_connect": 50}}'):
        even = tests.paywall_arms(payload)
        names = [tests.paywall_arm_for(even, f'uid_{i}').name for i in range(8000)]
        for arm in even:
            assert abs(names.count(arm.name) / len(names) - 1 / len(even)) < 0.03
    assert tests.HARD_POSITION_ARM_SALT not in (tests.HARD_POSITION_FLAG_KEY, tests.PLACEMENT_ARM_SALT)


def test_a_stored_arm_survives_weight_zero_and_ends_when_the_payload_drops_it():
    uid = _uid_in_paywall_arm('hard_start')
    stored = _Store({'hard_position': {'arm': 'hard_start'}})
    frozen = '{"arms": {"soft_start": 50, "hard_start": 0, "soft_end": 50}}'
    arms, store, _ = _assign(uid, resolve=_hard_rules(frozen), store=stored)
    assert arms.hard_position.name == 'hard_start' and not arms.hard_position.dismissible
    # The arm is removed: its readers are on the shipped flow and are never moved to another arm.
    dropped = '{"arms": {"soft_start": 50, "soft_end": 50}}'
    arms, store, calls = _assign(uid, resolve=_hard_rules(dropped), store=stored)
    assert arms == tests.Arms()
    assert store.writes == [] and calls == []


@pytest.mark.parametrize(
    'reader',
    [
        new_owner_offer.Reader(plan_is_free=False, stripe_customer=False, play_history=False, trial_eligible=True),
        new_owner_offer.Reader(plan_is_free=True, stripe_customer=True, play_history=False, trial_eligible=True),
        new_owner_offer.Reader(plan_is_free=True, stripe_customer=False, play_history=True, trial_eligible=True),
        new_owner_offer.Reader(plan_is_free=True, stripe_customer=False, play_history=False, trial_eligible=False),
    ],
)
def test_hard_position_keeps_the_first_assignment_eligibility(reader):
    arms, store, _ = _assign(resolve=_hard_rules(), reader=reader)
    assert arms == tests.Arms() and store.writes == []


def test_hard_position_leaves_out_play_builds_and_reads_never_enroll():
    arms, store, _ = _assign(resolve=_hard_rules(), play_client=True)
    assert arms == tests.Arms() and store.writes == []
    arms, store, calls = _assign(resolve=_hard_rules(), create=False)
    assert arms == tests.Arms() and store.writes == [] and calls == []


@pytest.mark.parametrize('platform', ['ios', 'android', None])
def test_hard_position_includes_readers_superwall_reserves(ios_superwall, platform):
    uid = _uid_in_paywall_arm('hard_start')
    resolve = _hard_rules(FOUR_ARMS, tests.TRIAL_TERMS_KEY)
    arms, store, _ = _assign(uid, resolve=resolve, platform=platform)
    assert arms.hard_position.name == 'hard_start'
    # Test 1 still leaves the reserved platform alone.
    assert (arms.trial_terms is None) == (platform != 'android')


def test_hard_position_takes_placement_from_test_3_new_and_stored():
    uid = _uid_in_paywall_arm('soft_end')
    resolve = _hard_rules(FOUR_ARMS, tests.PLACEMENT_KEY, tests.TRIAL_TERMS_KEY)
    arms, store, _ = _assign(uid, resolve=resolve)
    assert arms.hard_position.name == 'soft_end'
    assert arms.placement is None
    assert arms.trial_terms == tests.arm_for(tests.TRIAL_TERMS, uid)
    assert [field for field, _ in store.writes] == ['hard_position', 'trial_terms']
    # An account Test 3 stored earlier: the new test still decides, and the old arm is left as it was.
    stored = _Store({'placement': {'arm': tests.BOTH}})
    arms, store, _ = _assign(uid, resolve=resolve, store=stored)
    assert arms.hard_position.name == 'soft_end' and arms.placement is None
    assert store.record['placement'] == {'arm': tests.BOTH}


def test_test_3_keeps_its_readers_where_the_hard_position_test_has_none():
    resolve = _hard_rules(FOUR_ARMS, tests.PLACEMENT_KEY)
    paid = new_owner_offer.Reader(plan_is_free=True, stripe_customer=True, play_history=False, trial_eligible=False)
    stored = _Store({'placement': {'arm': tests.AFTER_CONNECT}})
    arms, _, _ = _assign(resolve=resolve, store=stored, reader=paid)
    assert arms == tests.Arms(placement=tests.AFTER_CONNECT)


def _endpoint(
    rule_doc,
    *,
    platform,
    stored=None,
    assign=True,
    monkeypatch,
    hidden_versions=(),
    version='1.0.700',
    paywall_plan=True,
    paywall_after_connect=False,
    uid='uid_3',
    subscription=None,
    also_active=(),
    tasks=None,
    records=None,
    winner=None,
):
    rules = {tests.HARD_POSITION_FLAG_KEY: omi_flags.FlagRule.from_doc(tests.HARD_POSITION_FLAG_KEY, rule_doc)}
    for key in also_active:
        rules[key] = omi_flags.FlagRule.from_doc(key, {'active': True, 'rollout_percentage': 100})
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(version=1, rules=rules))
    writes = []

    def store(uid, test, record):
        if winner:
            return winner
        writes.append((test, record['arm']))
        if records is not None:
            records[test] = record

    with (
        patch.object(
            paywall_tests_router,
            'claim_hard_position',
            side_effect=lambda uid, record: store(uid, 'hard_position', record),
        ),
        patch.object(
            paywall_tests_router,
            'should_hide_subscription_ui',
            side_effect=lambda uid, platform, version: version in hidden_versions,
        ),
        patch.object(paywall_tests_router.play_billing_config, 'client_uses_play', return_value=False),
        patch.object(paywall_tests_router.new_owner_offer, 'reader_for', return_value=FREE),
        patch.object(paywall_tests_router.users_db, 'get_onboarding_paywall_test_arms', return_value=stored or {}),
        patch.object(
            paywall_tests_router.users_db,
            'set_paywall_test_arm',
            side_effect=store,
        ),
        patch.object(
            paywall_tests_router.users_db,
            'get_user_valid_subscription',
            side_effect=subscription if callable(subscription) else lambda uid: subscription,
        ),
    ):
        response = paywall_tests_router.onboarding_paywall_tests_endpoint(
            background_tasks=tasks or BackgroundTasks(),
            assign=assign,
            paywall_plan=paywall_plan,
            paywall_after_connect=paywall_after_connect,
            uid=uid,
            x_app_platform=platform,
            x_app_build='1000',
            x_app_version=version,
        )
    return response, writes


@pytest.mark.parametrize(('arm', 'variant'), [('soft_start', 'control'), ('hard_after_connect', 'hard_after_connect')])
def test_new_hard_position_captures_stored_timestamp_once_after_response(monkeypatch, arm, variant):
    payload = '{"arms": {"soft_start": 50, "hard_after_connect": 50}}'
    doc = {'active': True, 'rollout_percentage': 100, 'payload': payload}
    uid = _uid_in_paywall_arm(arm, payload)
    request_args = dict(platform='ios', uid=uid, paywall_after_connect=True, monkeypatch=monkeypatch)
    tasks = BackgroundTasks()
    records = {}
    with patch('utils.product_telemetry.get_server_posthog_client') as client:
        response, _ = _endpoint(doc, tasks=tasks, records=records, **request_args)
        client.assert_not_called()
        for assign in (True, False):
            _endpoint(doc, stored=records, assign=assign, tasks=tasks, **request_args)
        _endpoint(doc, assign=False, tasks=tasks, **request_args)
        asyncio.run(tasks())
    client.assert_called_once_with('$feature_flag_called', server_assigned=True)
    capture = client.return_value.capture
    capture.assert_called_once()
    args = capture.call_args.kwargs
    record = records['hard_position']
    assert args['event'] == '$feature_flag_called' and args['distinct_id'] == uid
    assert args['timestamp'] == record['assigned_at']
    props = args['properties']
    assert props['assigned_at'] == record['assigned_at'].astimezone(timezone.utc).isoformat()
    assert props['$feature_flag'] == 'onboarding-paywall-hard-position'
    assert props['$feature_flag_response'] == variant
    assert props['$feature/onboarding-paywall-hard-position'] == variant
    assert props['arm'] == record['arm'] == response.hard_position == arm
    assert props['assignment_source'] == 'server' and props['$is_identified'] is True
    assert (props['platform'], props['app_version'], props['app_build']) == ('ios', '1.0.700', '1000')


def test_hard_position_transaction_preserves_first_timestamp():
    key = ('users', 'uid')
    client = StrictFirestore({key: {'paywall_tests': {'placement': {'arm': 'both'}}}}, require_begun=True)
    first = {'arm': 'hard_start', 'assigned_at': NOW}
    assert paywall_db.claim_hard_position('uid', first, firestore_client=client) is None
    later = {'arm': 'soft_start', 'assigned_at': NOW.replace(hour=1)}
    assert paywall_db.claim_hard_position('uid', later, firestore_client=client) == 'hard_start'
    assert client.rows[key]['paywall_tests'] == {'placement': {'arm': 'both'}, 'hard_position': first}
    assert not client.transactions[-1].updates


def test_concurrent_assignment_returns_winner_without_capture(monkeypatch):
    doc = {'active': True, 'rollout_percentage': 100, 'payload': FOUR_ARMS}
    tasks = BackgroundTasks()
    response, writes = _endpoint(doc, platform='ios', tasks=tasks, winner='hard_start', monkeypatch=monkeypatch)
    assert response.hard_position == 'hard_start'
    assert not writes and not tasks.tasks


def test_capture_failure_keeps_assignment(monkeypatch):
    doc = {'active': True, 'rollout_percentage': 100, 'payload': FOUR_ARMS}
    tasks = BackgroundTasks()
    response, writes = _endpoint(doc, platform='ios', tasks=tasks, monkeypatch=monkeypatch)
    with patch('utils.product_telemetry.get_server_posthog_client') as client:
        client.return_value.capture.side_effect = TimeoutError()
        asyncio.run(tasks())
        client.return_value.capture.assert_called_once()
    assert response.hard_position and writes == [('hard_position', response.hard_position)]


def test_endpoint_never_assigns_a_build_that_cannot_place_the_paywall(monkeypatch):
    """Store builds from before the test ask the same endpoint: they get no arm and none is stored."""
    doc = {'active': True, 'rollout_percentage': 100, 'payload': FOUR_ARMS}
    response, writes = _endpoint(doc, platform='ios', paywall_plan=False, monkeypatch=monkeypatch)
    assert response.model_dump(exclude_none=True) == {} and writes == []
    response, writes = _endpoint(doc, platform='ios', paywall_plan=True, monkeypatch=monkeypatch)
    assert response.hard_position in tests.BUILT_IN_PAYWALL_ARMS and len(writes) == 1


@pytest.mark.parametrize(('arm', 'position'), [('hard_start', 'start'), ('hard_after_connect', 'after_connect')])
def test_after_connect_split_requires_both_capabilities_before_assigning_either_arm(monkeypatch, arm, position):
    payload = '{"arms": {"hard_start": 50, "hard_after_connect": 50}}'
    doc = {'active': True, 'rollout_percentage': 100, 'payload': payload}
    args = dict(platform='ios', monkeypatch=monkeypatch, uid=_uid_in_paywall_arm(arm, payload))
    for plan, after_connect in ((False, False), (True, False), (False, True)):
        response, writes = _endpoint(doc, **args, paywall_plan=plan, paywall_after_connect=after_connect)
        assert response.hard_position is None and writes == []

    response, writes = _endpoint(doc, **args, paywall_after_connect=True, also_active=(tests.PLACEMENT_KEY,))
    assert (response.hard_position, response.paywall_position, response.paywall_dismissible) == (arm, position, False)
    assert response.placement is None and writes == [('hard_position', arm)]
    stored = {'hard_position': {'arm': arm}}
    for capable in (True, False):
        read, writes = _endpoint(doc, **args, stored=stored, assign=False, paywall_after_connect=capable)
        assert writes == []
        if capable or position == 'start':
            assert read == response
        else:
            assert read.model_dump(exclude_none=True) == {}


def test_zero_weight_custom_after_connect_is_hidden_on_legacy_builds_without_blocking_start(monkeypatch):
    payload = '{"arms":{"hard_start":1,"paired":{"weight":0,"position":"after_connect","dismissible":false}}}'
    doc = {'active': True, 'rollout_percentage': 100, 'payload': payload}
    response, writes = _endpoint(doc, platform='ios', monkeypatch=monkeypatch)
    assert response.hard_position == 'hard_start' and writes == [('hard_position', 'hard_start')]
    stored = {'hard_position': {'arm': 'paired'}}
    response, writes = _endpoint(
        doc, platform='ios', stored=stored, monkeypatch=monkeypatch, also_active=(tests.PLACEMENT_KEY,)
    )
    assert response.model_dump(exclude_none=True) == {} and writes == []


def test_endpoint_never_holds_a_reader_who_has_a_plan(monkeypatch):
    doc = {'active': True, 'rollout_percentage': 100, 'payload': '{"arms": {"hard_end": 1}}'}
    stored = {'hard_position': {'arm': 'hard_end'}}

    def failing(uid):
        raise RuntimeError('firestore down')

    for subscription, dismissible in (
        (None, False),
        (SimpleNamespace(plan=PlanType.basic), False),
        (SimpleNamespace(plan=PlanType.unlimited), True),
        (failing, True),
    ):
        response, _ = _endpoint(
            doc, platform='ios', stored=stored, assign=False, subscription=subscription, monkeypatch=monkeypatch
        )
        assert (response.hard_position, response.paywall_position) == ('hard_end', 'end')
        assert response.paywall_dismissible is dismissible


def test_endpoint_answers_arm_position_and_dismissible(monkeypatch):
    doc = {'active': True, 'rollout_percentage': 100, 'payload': '{"arms": {"hard_end": 1}}'}
    response, writes = _endpoint(doc, platform='ios', monkeypatch=monkeypatch)
    assert (response.hard_position, response.paywall_position, response.paywall_dismissible) == (
        'hard_end',
        'end',
        False,
    )
    assert response.placement is None
    assert writes == [('hard_position', 'hard_end')]
    assert response.model_dump(exclude_none=True) == {
        'hard_position': 'hard_end',
        'paywall_position': 'end',
        'paywall_dismissible': False,
    }


def test_endpoint_rule_switched_off_frees_a_stored_hard_reader(monkeypatch):
    stored = {'hard_position': {'arm': 'hard_end'}}
    for doc in (
        {'active': False, 'rollout_percentage': 100, 'payload': FOUR_ARMS},
        {'active': True, 'rollout_percentage': 0, 'payload': FOUR_ARMS},
    ):
        response, writes = _endpoint(doc, platform='ios', stored=stored, assign=False, monkeypatch=monkeypatch)
        assert response.model_dump(exclude_none=True) == {} and writes == []


def test_endpoint_honours_the_rule_platform_limit_and_its_allow_list(monkeypatch):
    doc = {'active': True, 'rollout_percentage': 100, 'platforms': ['android'], 'payload': FOUR_ARMS}
    response, writes = _endpoint(doc, platform='ios', monkeypatch=monkeypatch)
    assert response.hard_position is None and writes == []
    response, writes = _endpoint(doc, platform='android', monkeypatch=monkeypatch)
    assert response.hard_position in tests.BUILT_IN_PAYWALL_ARMS and len(writes) == 1
    # 0% with an allow list: only the listed account, which is how the rule is checked before launch.
    doc = {'active': True, 'rollout_percentage': 0, 'allow_uids': ['uid_3'], 'payload': FOUR_ARMS}
    response, writes = _endpoint(doc, platform='ios', monkeypatch=monkeypatch)
    assert response.hard_position in tests.BUILT_IN_PAYWALL_ARMS and len(writes) == 1


def test_endpoint_keeps_app_review_builds_out_and_never_holds_them(monkeypatch):
    doc = {'active': True, 'rollout_percentage': 100, 'payload': '{"arms": {"hard_start": 1}}'}
    hidden = ('1.0.700',)
    response, writes = _endpoint(doc, platform='ios', monkeypatch=monkeypatch, hidden_versions=hidden)
    assert response.model_dump(exclude_none=True) == {} and writes == []
    # A reader enrolled on an earlier build is not held on a build whose paywalls are hidden.
    stored = {'hard_position': {'arm': 'hard_start'}}
    response, writes = _endpoint(
        doc, platform='ios', stored=stored, assign=False, monkeypatch=monkeypatch, hidden_versions=hidden
    )
    assert response.model_dump(exclude_none=True) == {} and writes == []
    response, writes = _endpoint(doc, platform='ios', stored=stored, assign=False, monkeypatch=monkeypatch)
    assert response.hard_position == 'hard_start' and response.paywall_dismissible is False


# --- the highest released version per platform (``max_version``) -------------------------------------

LIMITED = '{"arms": {"hard_start": 1}, "max_version": {"ios": "1.0.618"}}'


def test_a_version_limit_leaves_the_arms_as_they_were():
    limited = FOUR_ARMS[:-1] + ', "max_version": {"ios": "1.0.618"}}'
    assert tests.paywall_arms(limited) == tests.paywall_arms(FOUR_ARMS)
    assert tests.within_max_version(FOUR_ARMS, 'ios', None) and tests.within_max_version(None, 'ios', '9.9.9')


@pytest.mark.parametrize(
    'platform, version, inside',
    [
        ('ios', '1.0.617+1880', True),
        ('ios', '1.0.618', True),
        ('ios', '1.0.618+1890', True),
        ('ios', '1.0.619+1898', False),
        ('ios', '1.1.0', False),
        ('IOS ', ' 1.0.619+1898 ', False),
        ('ios', None, False),
        ('ios', '', False),
        ('ios', 'latest', False),
        ('ios', '1.0.618-beta', False),
        # Android has no value in this payload, and a call that names no platform has none either.
        ('android', '1.0.619+1895', True),
        ('android', None, True),
        (None, '1.0.619+1898', True),
    ],
)
def test_a_phone_above_its_platform_limit_or_with_no_readable_version_is_outside(platform, version, inside):
    assert tests.within_max_version(LIMITED, platform, version) is inside


def test_a_build_number_in_the_limit_is_compared_too():
    payload = '{"arms": {"hard_start": 1}, "max_version": {"ios": "1.0.619+1894", "android": "1.0.618"}}'
    assert tests.within_max_version(payload, 'ios', '1.0.619+1894')
    assert not tests.within_max_version(payload, 'ios', '1.0.619+1898')
    assert not tests.within_max_version(payload, 'android', '1.0.619+1895')


@pytest.mark.parametrize(
    'limit',
    ['"1.0.618"', '["ios"]', '{"ios": 1.0}', '{"ios": null}', '{"ios": "newest"}', '{"iphone": "1.0.618"}', 'null'],
)
def test_a_wrong_limit_leaves_every_phone_out(limit, monkeypatch):
    payload = '{"arms": {"hard_start": 1}, "max_version": %s}' % limit
    for platform, version in (('ios', '1.0.1'), ('android', '1.0.1'), (None, None)):
        assert not tests.within_max_version(payload, platform, version)
    doc = {'active': True, 'rollout_percentage': 100, 'payload': payload}
    response, writes = _endpoint(doc, platform='android', version='1.0.1', monkeypatch=monkeypatch)
    assert response.model_dump(exclude_none=True) == {} and writes == []


def test_endpoint_enrolls_only_versions_up_to_the_platform_limit(monkeypatch):
    doc = {'active': True, 'rollout_percentage': 100, 'payload': LIMITED}
    for version in ('1.0.619+1898', None, 'unknown'):
        response, writes = _endpoint(doc, platform='ios', version=version, monkeypatch=monkeypatch)
        assert response.model_dump(exclude_none=True) == {} and writes == []
    for version in ('1.0.618+1890', '1.0.617+1880'):
        response, writes = _endpoint(doc, platform='ios', version=version, monkeypatch=monkeypatch)
        assert (response.hard_position, response.paywall_dismissible) == ('hard_start', False)
        assert writes == [('hard_position', 'hard_start')]
    # A platform the payload gives no value is not limited, with or without a version.
    for version in ('1.0.619+1895', None):
        response, writes = _endpoint(doc, platform='android', version=version, monkeypatch=monkeypatch)
        assert response.hard_position == 'hard_start' and writes == [('hard_position', 'hard_start')]


def test_endpoint_without_a_limit_enrolls_any_version(monkeypatch):
    doc = {'active': True, 'rollout_percentage': 100, 'payload': '{"arms": {"hard_start": 1}}'}
    for version in ('9.9.9+1', None):
        response, writes = _endpoint(doc, platform='ios', version=version, monkeypatch=monkeypatch)
        assert response.hard_position == 'hard_start' and writes == [('hard_position', 'hard_start')]


def test_endpoint_hides_a_stored_arm_above_the_limit_and_returns_it_on_a_released_version(monkeypatch):
    """An account enrolled on a released build and then seen on a build under review (a reviewer's
    account) is neither held nor shown the arm there, and nothing stored is touched."""
    doc = {'active': True, 'rollout_percentage': 100, 'payload': LIMITED}
    stored = {'hard_position': {'arm': 'hard_start'}}
    for assign in (True, False):
        response, writes = _endpoint(
            doc, platform='ios', stored=stored, assign=assign, version='1.0.619+1898', monkeypatch=monkeypatch
        )
        assert response.model_dump(exclude_none=True) == {} and writes == []
    response, writes = _endpoint(
        doc, platform='ios', stored=stored, assign=False, version='1.0.618+1890', monkeypatch=monkeypatch
    )
    assert (response.hard_position, response.paywall_position, response.paywall_dismissible) == (
        'hard_start',
        'start',
        False,
    )
    assert writes == []


def test_above_the_limit_test_3_treats_the_reader_as_outside_the_hard_position_test(monkeypatch):
    doc = {'active': True, 'rollout_percentage': 100, 'payload': LIMITED}
    response, writes = _endpoint(
        doc, platform='ios', version='1.0.619+1898', also_active=(tests.PLACEMENT_KEY,), monkeypatch=monkeypatch
    )
    assert response.hard_position is None and response.placement in tests.PLACEMENT_ARMS
    assert writes == [('placement', response.placement)]
    response, writes = _endpoint(
        doc, platform='ios', version='1.0.618+1890', also_active=(tests.PLACEMENT_KEY,), monkeypatch=monkeypatch
    )
    assert response.hard_position == 'hard_start' and response.placement is None
    assert writes == [('hard_position', 'hard_start')]
