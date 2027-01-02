"""Subscription schedule creation preserves active and upcoming promo discounts.

Regression coverage for the Dec 14 billing bug where a monthly Omi Pro subscriber
redeemed a prepaid 1-year Shopify Sky Pilot code (attaching ``omi_shopify_pro_year_20261102``
to the subscription) and then switched to Annual: ``SubscriptionSchedule.modify`` omitted
``discounts`` on Phase 0 and Phase 1, detaching the active discount from Stripe and
leaving Phase 1 scheduled to bill full price ($269.91).
"""

import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import stripe
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from models.users import PlanType, Subscription, SubscriptionStatus  # noqa: E402
from routers import payment  # noqa: E402
from tests.unit.fixtures.subscription_mutation import subscription_locks  # noqa: E402,F401

# Plan changes run under main's per-subscription Stripe lock.
pytestmark = pytest.mark.usefixtures('subscription_locks')

PRO_MONTH = 'price_unlimited_v2_month_fixture'
OLD_PRO_MONTH = 'price_1TuIa81F8wnoWYvw0iX0j5M8'  # recognized, no longer the configured monthly price
PRO_YEAR = 'price_unlimited_v2_year_fixture'
PLUS_MONTH = 'price_plus_month_fixture'
PLUS_YEAR = 'price_plus_year_fixture'
PREPAID_COUPON = 'omi_shopify_pro_year_20261102'


def _price(price_id: str, amount: int, interval: str, product: str = 'prod_unlimited_v2'):
    return stripe.Price.construct_from(
        {
            'id': price_id,
            'object': 'price',
            'active': True,
            'livemode': True,
            'currency': 'usd',
            'unit_amount': amount,
            'product': product,
            'recurring': {'interval': interval, 'interval_count': 1},
        },
        'fake',
    )


def _build_env(
    monkeypatch,
    *,
    plan: PlanType = PlanType.unlimited_v2,
    current_price_id: str = PRO_MONTH,
    sub_extra: dict | None = None,
    expanded_discounts: list | None = None,
    existing_schedules: list | None = None,
    promos: dict | None = None,
):
    now = int(time.time())
    period_start = now - 5 * 86400
    period_end = now + 25 * 86400
    prices = {
        PRO_MONTH: _price(PRO_MONTH, 2999, 'month', 'prod_unlimited_v2'),
        OLD_PRO_MONTH: _price(OLD_PRO_MONTH, 1999, 'month', 'prod_unlimited_v2'),
        PRO_YEAR: _price(PRO_YEAR, 26991, 'year', 'prod_unlimited_v2'),
        PLUS_MONTH: _price(PLUS_MONTH, 1999, 'month', 'prod_plus'),
        PLUS_YEAR: _price(PLUS_YEAR, 19999, 'year', 'prod_plus'),
    }
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', PRO_MONTH)
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', PRO_YEAR)
    monkeypatch.setenv('STRIPE_PLUS_MONTHLY_PRICE_ID', PLUS_MONTH)
    monkeypatch.setenv('STRIPE_PLUS_ANNUAL_PRICE_ID', PLUS_YEAR)

    obj = {
        'id': 'sub_fixture',
        'customer': 'cus_fixture',
        'status': 'active',
        'currency': 'usd',
        'items': {'data': [{'id': 'si_fixture', 'price': prices[current_price_id].to_dict_recursive()}]},
        'current_period_start': period_start,
        'current_period_end': period_end,
        'cancel_at_period_end': False,
        'discount': None,
        'discounts': [],
        'metadata': {'uid': 'fixture'},
        **(sub_extra or {}),
    }
    sub = Subscription(
        plan=plan,
        status=SubscriptionStatus.active,
        stripe_subscription_id=obj['id'],
        current_price_id=current_price_id,
        current_period_start=period_start,
        current_period_end=period_end,
    )

    retrieve_calls = []

    def fake_sub_retrieve(sid, **kw):
        retrieve_calls.append((sid, kw))
        payload = dict(obj)
        if kw.get('expand') == ['discounts'] and expanded_discounts is not None:
            payload['discounts'] = expanded_discounts
        return stripe.Subscription.construct_from(payload, 'fake')

    schedule_list = list(existing_schedules or [])
    schedule_release = Mock()
    schedule_create = Mock(return_value=SimpleNamespace(id='sched_new'))
    schedule_modify = Mock(return_value=SimpleNamespace(id='sched_new'))

    def fake_sub_modify(sid, **kw):
        new_price = kw['items'][0]['price']
        updated = {**obj, 'items': {'data': [{'id': 'si_fixture', 'price': prices[new_price].to_dict_recursive()}]}}
        return stripe.Subscription.construct_from(updated, 'fake')

    sub_modify = Mock(side_effect=fake_sub_modify)
    promo_map = promos or {}

    fakes = [
        (payment.users_db, 'get_user_subscription', lambda uid: sub),
        (payment.users_db, 'get_stripe_customer_id', lambda uid: obj.get('customer')),
        (payment.users_db, 'get_user_valid_subscription', lambda uid: sub),
        (payment.users_db, 'update_user_subscription', Mock()),
        (payment.users_db, 'set_stripe_renewal_state', Mock(return_value=True)),
        (stripe.Subscription, 'retrieve', fake_sub_retrieve),
        (stripe.Subscription, 'modify', sub_modify),
        (stripe.Price, 'retrieve', lambda pid, **kw: prices[pid]),
        (stripe.SubscriptionSchedule, 'list', lambda **kw: SimpleNamespace(data=schedule_list)),
        (stripe.SubscriptionSchedule, 'release', schedule_release),
        (stripe.SubscriptionSchedule, 'create', schedule_create),
        (stripe.SubscriptionSchedule, 'modify', schedule_modify),
        (
            stripe.PromotionCode,
            'list',
            lambda **kw: SimpleNamespace(
                data=[SimpleNamespace(id=promo_map[kw['code']])] if kw['code'] in promo_map else []
            ),
        ),
    ]
    for owner, name, fake in fakes:
        monkeypatch.setattr(owner, name, fake)
    for owner, name in [
        (payment, 'set_credits_invalidation_signal'),
        (payment, 'clear_fair_use_on_upgrade'),
        (payment.conversations_db, 'unlock_all_conversations'),
        (payment.memories_db, 'unlock_all_memories'),
        (payment.action_items_db, 'unlock_all_action_items'),
    ]:
        monkeypatch.setattr(owner, name, Mock())
    redemption_claims = {}
    monkeypatch.setattr(payment.redemptions_db, 'get', lambda promo_id: redemption_claims.get(promo_id))
    monkeypatch.setattr(payment, 'funded_processing_enabled', lambda uid: False)
    monkeypatch.setattr(payment.paywall_tests, 'monthly_trial_refused', lambda *a, **kw: False)

    app = FastAPI()
    app.include_router(payment.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: 'fixture'
    app.dependency_overrides[payment.auth.get_current_user_uid_no_byok_validation] = lambda: 'fixture'
    client = TestClient(app)

    return SimpleNamespace(
        client=client,
        obj=obj,
        redemption_claims=redemption_claims,
        period_start=period_start,
        period_end=period_end,
        retrieve_calls=retrieve_calls,
        sub_modify=sub_modify,
        schedule_create=schedule_create,
        schedule_modify=schedule_modify,
        schedule_release=schedule_release,
    )


def test_monthly_with_active_prepaid_year_discount_preserves_discount_on_both_phases(monkeypatch):
    now = int(time.time())
    prepaid_discount = {
        'id': 'di_prepaid_year',
        'object': 'discount',
        'coupon': {'id': PREPAID_COUPON, 'duration': 'repeating', 'duration_in_months': 12, 'percent_off': 100.0},
        'start': now - 22,
        'end': now + 365 * 86400,
    }
    env = _build_env(
        monkeypatch,
        sub_extra={'discount': prepaid_discount, 'discounts': ['di_prepaid_year']},
    )

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 200, response.text
    assert response.json()['schedule_id'] == 'sched_new'
    # Single active discount is already expanded on `discount`; no extra Stripe round-trip needed.
    assert [kw for _, kw in env.retrieve_calls] == [{}]
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert phases[0]['discounts'] == [{'discount': 'di_prepaid_year'}]
    assert phases[1]['discounts'] == [{'discount': 'di_prepaid_year'}]
    assert phases[0]['items'] == [{'price': PRO_MONTH, 'quantity': 1}]
    assert phases[1]['items'] == [{'price': PRO_YEAR}]


@pytest.mark.parametrize('current,target', [(PRO_MONTH, PRO_YEAR), (PRO_YEAR, PRO_MONTH)])
def test_scheduled_interval_change_is_invoiced_at_the_switch(monkeypatch, current, target):
    env = _build_env(monkeypatch, current_price_id=current)

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': target})

    assert response.status_code == 200, response.text
    phases = env.schedule_modify.call_args.kwargs['phases']
    # Only the new phase restarts billing: the period already paid for must not be invoiced again.
    assert 'billing_cycle_anchor' not in phases[0]
    assert phases[0]['end_date'] == env.period_end
    assert phases[1]['billing_cycle_anchor'] == 'phase_start'


def test_moving_to_the_current_price_at_the_same_interval_stays_a_normal_renewal(monkeypatch):
    # With a billing restart Stripe labels the charge a plan change, and a declined card loses its retry grace.
    env = _build_env(monkeypatch, current_price_id=OLD_PRO_MONTH)

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_MONTH})

    assert response.status_code == 200, response.text
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert phases[1]['items'] == [{'price': PRO_MONTH}]
    assert all('billing_cycle_anchor' not in phase for phase in phases)


def test_repeated_switch_request_replaces_the_schedule_with_one_equal_schedule(monkeypatch):
    schedules = []
    env = _build_env(monkeypatch, existing_schedules=schedules)
    monkeypatch.setattr(stripe.SubscriptionSchedule, 'list', lambda **kw: SimpleNamespace(data=list(schedules)))

    first = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})
    first_phases = env.schedule_modify.call_args.kwargs['phases']
    schedules.append(
        SimpleNamespace(
            id='sched_new',
            status='active',
            subscription='sub_fixture',
            current_phase={'start_date': env.period_start, 'end_date': env.period_end},
            phases=first_phases,
        )
    )
    second = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert (first.status_code, second.status_code) == (200, 200)
    env.schedule_release.assert_called_once_with('sched_new')
    assert env.schedule_modify.call_args.kwargs['phases'] == first_phases
    assert first_phases[1]['billing_cycle_anchor'] == 'phase_start'
    env.sub_modify.assert_not_called()


def test_unexpanded_multi_discounts_expand_and_carry_only_discounts_still_active_in_phase_1(monkeypatch):
    now = int(time.time())
    period_end = now + 25 * 86400
    expiring = {
        'id': 'di_expiring',
        'coupon': {'id': 'short_coupon', 'duration': 'repeating', 'duration_in_months': 1},
        'start': now - 10 * 86400,
        'end': period_end - 60,
    }
    active_year = {
        'id': 'di_year',
        'coupon': {'id': PREPAID_COUPON, 'duration': 'repeating', 'duration_in_months': 12},
        'start': now - 20,
        'end': period_end + 340 * 86400,
    }
    env = _build_env(
        monkeypatch,
        sub_extra={'discount': None, 'discounts': ['di_expiring', 'di_year']},
        expanded_discounts=[expiring, active_year],
    )

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 200, response.text
    assert any(kw == {'expand': ['discounts']} for _, kw in env.retrieve_calls)
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert phases[0]['discounts'] == [{'discount': 'di_expiring'}, {'discount': 'di_year'}]
    assert phases[1]['discounts'] == [{'discount': 'di_year'}]


def test_unconsumed_once_or_forever_discount_with_no_end_carries_to_phase_1(monkeypatch):
    once_discount = {
        'id': 'di_once_unconsumed',
        'coupon': {'id': 'one_time_100', 'duration': 'once', 'percent_off': 100.0},
        'start': int(time.time()) - 10,
        'end': None,
    }
    env = _build_env(
        monkeypatch,
        sub_extra={'discount': once_discount, 'discounts': ['di_once_unconsumed']},
    )

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 200, response.text
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert phases[0]['discounts'] == [{'discount': 'di_once_unconsumed'}]
    assert phases[1]['discounts'] == [{'discount': 'di_once_unconsumed'}]


def _assert_no_stripe_writes(env):
    env.sub_modify.assert_not_called()
    env.schedule_create.assert_not_called()
    env.schedule_modify.assert_not_called()
    env.schedule_release.assert_not_called()


def test_new_promotion_code_with_existing_discount_is_refused_on_interval_schedule(monkeypatch):
    now = int(time.time())
    existing = {
        'id': 'di_existing',
        'coupon': {'id': PREPAID_COUPON, 'duration': 'repeating', 'duration_in_months': 12},
        'start': now - 60,
        'end': now + 365 * 86400,
    }
    env = _build_env(
        monkeypatch,
        sub_extra={'discount': existing, 'discounts': ['di_existing']},
        promos={'EXTRA10': 'promo_extra_10'},
    )

    response = env.client.post(
        '/v1/payments/upgrade-subscription',
        json={'price_id': PRO_YEAR, 'promotion_code': 'EXTRA10'},
    )

    assert response.status_code == 409, response.text
    assert response.json()['detail'] == 'A discount is already applied to your plan.'
    _assert_no_stripe_writes(env)


def test_schedule_modify_failure_releases_newly_created_schedule(monkeypatch):
    env = _build_env(monkeypatch)
    env.schedule_modify.side_effect = stripe.error.InvalidRequestError('phase rejected', None)

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 400
    env.schedule_release.assert_called_once_with('sched_new')


def test_releasing_prior_schedule_preserves_unstarted_phase_1_coupon_on_reschedule(monkeypatch):
    now = int(time.time())
    period_start = now - 5 * 86400
    period_end = now + 25 * 86400
    prior_schedule = SimpleNamespace(
        id='sched_old',
        status='active',
        subscription='sub_fixture',
        current_phase={'start_date': period_start, 'end_date': period_end},
        phases=[
            {'start_date': period_start, 'end_date': period_end, 'discounts': []},
            {
                'start_date': period_end,
                'end_date': period_end + 365 * 86400,
                'coupon': PREPAID_COUPON,
                'discounts': [{'coupon': PREPAID_COUPON, 'discount': None, 'promotion_code': None}],
            },
        ],
    )
    env = _build_env(monkeypatch, existing_schedules=[prior_schedule])

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 200, response.text
    env.schedule_release.assert_called_once_with('sched_old')
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert 'discounts' not in phases[0]
    assert phases[1]['discounts'] == [{'coupon': PREPAID_COUPON}]


def test_releasing_prior_schedule_preserves_phase_1_coupon_on_trial_interval_swap(monkeypatch):
    now = int(time.time())
    period_start = now - 2 * 86400
    trial_end = now + 5 * 86400
    prior_schedule = SimpleNamespace(
        id='sched_old',
        status='active',
        subscription='sub_fixture',
        current_phase={'start_date': period_start, 'end_date': trial_end},
        phases=[
            {'start_date': period_start, 'end_date': trial_end, 'discounts': []},
            {
                'start_date': trial_end,
                'end_date': trial_end + 365 * 86400,
                'discounts': [{'coupon': PREPAID_COUPON, 'discount': None, 'promotion_code': None}],
            },
        ],
    )
    env = _build_env(
        monkeypatch,
        sub_extra={'status': 'trialing', 'trial_end': trial_end, 'current_period_end': trial_end},
        existing_schedules=[prior_schedule],
    )

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 200, response.text
    env.schedule_release.assert_called_once_with('sched_old')
    assert env.sub_modify.call_args.kwargs['discounts'] == [{'coupon': PREPAID_COUPON}]


def test_cross_plan_immediate_upgrade_does_not_force_old_plan_phase_1_coupon(monkeypatch):
    now = int(time.time())
    period_start = now - 5 * 86400
    period_end = now + 25 * 86400
    prior_schedule = SimpleNamespace(
        id='sched_old_plus',
        status='active',
        subscription='sub_fixture',
        current_phase={'start_date': period_start, 'end_date': period_end},
        phases=[
            {'start_date': period_start, 'end_date': period_end, 'discounts': []},
            {
                'start_date': period_end,
                'end_date': period_end + 365 * 86400,
                'discounts': [{'coupon': 'plus_only_coupon', 'discount': None, 'promotion_code': None}],
            },
        ],
    )
    env = _build_env(
        monkeypatch,
        plan=PlanType.plus,
        current_price_id=PLUS_MONTH,
        existing_schedules=[prior_schedule],
    )

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_MONTH})

    assert response.status_code == 200, response.text
    env.schedule_release.assert_called_once_with('sched_old_plus')
    assert 'discounts' not in env.sub_modify.call_args.kwargs


def test_concurrent_redemption_after_sub_retrieve_captured_via_created_schedule_phase0(monkeypatch):
    now = int(time.time())
    concurrent_discount = {
        'id': 'di_concurrent',
        'coupon': {'id': PREPAID_COUPON, 'duration': 'repeating', 'duration_in_months': 12},
        'start': now - 2,
        'end': now + 365 * 86400,
    }
    env = _build_env(monkeypatch, expanded_discounts=[concurrent_discount])
    env.schedule_create.return_value = SimpleNamespace(
        id='sched_new',
        phases=[
            {
                'start_date': env.period_start,
                'end_date': env.period_end,
                'coupon': PREPAID_COUPON,
                'discounts': [{'coupon': PREPAID_COUPON, 'discount': None, 'promotion_code': None}],
            }
        ],
    )

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 200, response.text
    assert any(kw == {'expand': ['discounts']} for _, kw in env.retrieve_calls)
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert phases[0]['discounts'] == [{'discount': 'di_concurrent'}]
    assert phases[1]['discounts'] == [{'discount': 'di_concurrent'}]


def test_schedule_modify_dropping_phase1_discount_on_readback_triggers_rollback(monkeypatch):
    now = int(time.time())
    prepaid = {
        'id': 'di_prepaid',
        'coupon': {'id': PREPAID_COUPON, 'duration': 'repeating', 'duration_in_months': 12},
        'start': now - 10,
        'end': now + 365 * 86400,
    }
    env = _build_env(monkeypatch, sub_extra={'discount': prepaid, 'discounts': ['di_prepaid']})
    env.schedule_modify.return_value = SimpleNamespace(
        id='sched_new',
        phases=[
            {'discounts': [{'discount': 'di_prepaid'}]},
            {'discounts': []},
        ],
    )

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 500
    env.schedule_release.assert_called_once_with('sched_new')


def test_schedule_modify_failure_restores_prior_schedule_carrying_prepaid_coupon(monkeypatch):
    now = int(time.time())
    period_start = now - 5 * 86400
    period_end = now + 25 * 86400
    prior_schedule = SimpleNamespace(
        id='sched_old',
        status='active',
        subscription='sub_fixture',
        metadata={'uid': 'fixture', 'upgrade_type': 'unlimited_v2_year'},
        current_phase={'start_date': period_start, 'end_date': period_end},
        phases=[
            {
                'start_date': period_start,
                'end_date': period_end,
                'discounts': [],
                'items': [{'price': PRO_MONTH, 'quantity': 1}],
            },
            {
                'start_date': period_end,
                'end_date': period_end + 365 * 86400,
                'coupon': PREPAID_COUPON,
                'discounts': [{'coupon': PREPAID_COUPON, 'discount': None, 'promotion_code': None}],
                'items': [{'price': PRO_YEAR, 'quantity': 1}],
            },
        ],
    )
    env = _build_env(monkeypatch, existing_schedules=[prior_schedule])
    env.schedule_modify.side_effect = [
        stripe.error.InvalidRequestError('new promo rejected', None),
        SimpleNamespace(id='sched_new'),
    ]

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 400
    # Prior schedule was released once, and sched_new was reused to restore prior phases (not released).
    env.schedule_release.assert_called_once_with('sched_old')
    assert env.schedule_modify.call_count == 2
    restored_phases = env.schedule_modify.call_args_list[1].kwargs['phases']
    assert restored_phases[0]['start_date'] == period_start
    assert 'start_date' not in restored_phases[1]
    assert restored_phases[1]['discounts'] == [{'coupon': PREPAID_COUPON}]


def test_cross_plan_card_decline_restores_prior_schedule_carrying_prepaid_coupon(monkeypatch):
    now = int(time.time())
    period_start = now - 5 * 86400
    period_end = now + 25 * 86400
    prior_schedule = SimpleNamespace(
        id='sched_old',
        status='active',
        subscription='sub_fixture',
        current_phase={'start_date': period_start, 'end_date': period_end},
        phases=[
            {
                'start_date': period_start,
                'end_date': period_end,
                'discounts': [],
                'items': [{'price': PLUS_MONTH, 'quantity': 1}],
            },
            {
                'start_date': period_end,
                'end_date': period_end + 365 * 86400,
                'discounts': [{'coupon': PREPAID_COUPON, 'discount': None, 'promotion_code': None}],
                'items': [{'price': PLUS_YEAR, 'quantity': 1}],
            },
        ],
    )
    env = _build_env(monkeypatch, plan=PlanType.plus, current_price_id=PLUS_MONTH, existing_schedules=[prior_schedule])
    env.sub_modify.side_effect = stripe.error.CardError('declined', param=None, code='card_declined')

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_MONTH})

    assert response.status_code == 402
    env.schedule_release.assert_called_once_with('sched_old')
    env.schedule_create.assert_called_once_with(from_subscription='sub_fixture')
    restored_phases = env.schedule_modify.call_args.kwargs['phases']
    assert restored_phases[1]['discounts'] == [{'coupon': PREPAID_COUPON}]


def test_releasing_prior_schedule_preserves_phase1_promotion_code_and_not_started_phase0(monkeypatch):
    now = int(time.time())
    period_start = now - 5 * 86400
    period_end = now + 25 * 86400
    active_with_promo = SimpleNamespace(
        id='sched_promo',
        status='active',
        subscription='sub_fixture',
        current_phase={'start_date': period_start, 'end_date': period_end},
        phases=[
            {'start_date': period_start, 'end_date': period_end, 'discounts': []},
            {
                'start_date': period_end,
                'end_date': period_end + 365 * 86400,
                'discounts': [{'promotion_code': 'promo_prior_phase1', 'coupon': None, 'discount': None}],
            },
        ],
    )
    not_started = SimpleNamespace(
        id='sched_future',
        status='not_started',
        subscription='sub_fixture',
        current_phase=None,
        phases=[
            {
                'start_date': period_end - 100,
                'end_date': period_end + 365 * 86400,
                'discounts': [{'coupon': PREPAID_COUPON, 'discount': None, 'promotion_code': None}],
            }
        ],
    )
    env = _build_env(monkeypatch, existing_schedules=[active_with_promo, not_started])

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 200, response.text
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert phases[1]['discounts'] == [{'promotion_code': 'promo_prior_phase1'}, {'coupon': PREPAID_COUPON}]


def test_annual_to_monthly_downgrade_does_not_carry_prior_phase1_coupon(monkeypatch):
    now = int(time.time())
    period_start = now - 5 * 86400
    period_end = now + 360 * 86400
    prior_schedule = SimpleNamespace(
        id='sched_old_year',
        status='active',
        subscription='sub_fixture',
        current_phase={'start_date': period_start, 'end_date': period_end},
        phases=[
            {'start_date': period_start, 'end_date': period_end, 'discounts': []},
            {
                'start_date': period_end,
                'end_date': period_end + 365 * 86400,
                'discounts': [{'coupon': PREPAID_COUPON, 'discount': None, 'promotion_code': None}],
            },
        ],
    )
    env = _build_env(monkeypatch, current_price_id=PRO_YEAR, existing_schedules=[prior_schedule])

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_MONTH})

    assert response.status_code == 200, response.text
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert 'discounts' not in phases[1]


def test_new_promotion_code_with_existing_discount_is_refused_on_trial_interval_swap(monkeypatch):
    now = int(time.time())
    trial_end = now + 5 * 86400
    active_disc = {
        'id': 'di_active_1',
        'coupon': {'id': PREPAID_COUPON, 'duration': 'repeating', 'duration_in_months': 12},
        'start': now - 60,
        'end': now + 365 * 86400,
    }
    env = _build_env(
        monkeypatch,
        sub_extra={
            'status': 'trialing',
            'trial_end': trial_end,
            'current_period_end': trial_end,
            'discount': active_disc,
            'discounts': ['di_active_1'],
        },
        promos={'EXTRA10': 'promo_extra_10'},
    )

    response = env.client.post(
        '/v1/payments/upgrade-subscription',
        json={'price_id': PRO_YEAR, 'promotion_code': 'EXTRA10'},
    )

    assert response.status_code == 409, response.text
    _assert_no_stripe_writes(env)


def test_new_promotion_code_with_existing_discount_is_refused_on_cross_plan_change(monkeypatch):
    now = int(time.time())
    active_disc = {
        'id': 'di_active_plus',
        'coupon': {'id': 'loyalty_20', 'duration': 'forever'},
        'start': now - 60,
        'end': None,
    }
    env = _build_env(
        monkeypatch,
        plan=PlanType.plus,
        current_price_id=PLUS_MONTH,
        sub_extra={'discount': active_disc, 'discounts': ['di_active_plus']},
        promos={'EXTRA10': 'promo_extra_10'},
    )

    response = env.client.post(
        '/v1/payments/upgrade-subscription',
        json={'price_id': PRO_MONTH, 'promotion_code': 'EXTRA10'},
    )

    assert response.status_code == 409, response.text
    _assert_no_stripe_writes(env)


def test_new_promotion_code_with_discount_only_on_attached_schedule_is_refused(monkeypatch):
    now = int(time.time())
    period_start = now - 5 * 86400
    period_end = now + 25 * 86400
    prior_schedule = SimpleNamespace(
        id='sched_old',
        status='active',
        subscription='sub_fixture',
        current_phase={'start_date': period_start, 'end_date': period_end},
        phases=[
            {'start_date': period_start, 'end_date': period_end, 'discounts': [], 'items': []},
            {
                'start_date': period_end,
                'end_date': period_end + 365 * 86400,
                'discounts': [{'coupon': PREPAID_COUPON, 'discount': None, 'promotion_code': None}],
                'items': [],
            },
        ],
    )
    env = _build_env(monkeypatch, existing_schedules=[prior_schedule], promos={'EXTRA10': 'promo_extra_10'})

    response = env.client.post(
        '/v1/payments/upgrade-subscription',
        json={'price_id': PRO_YEAR, 'promotion_code': 'EXTRA10'},
    )

    assert response.status_code == 409, response.text
    _assert_no_stripe_writes(env)


def test_new_promotion_code_without_existing_discount_is_applied(monkeypatch):
    env = _build_env(
        monkeypatch,
        plan=PlanType.plus,
        current_price_id=PLUS_MONTH,
        promos={'EXTRA10': 'promo_extra_10'},
    )

    response = env.client.post(
        '/v1/payments/upgrade-subscription',
        json={'price_id': PRO_MONTH, 'promotion_code': 'EXTRA10'},
    )

    assert response.status_code == 200, response.text
    assert env.sub_modify.call_args.kwargs['discounts'] == [{'promotion_code': 'promo_extra_10'}]


def test_new_promotion_code_on_scheduled_interval_switch_lands_on_upcoming_phase(monkeypatch):
    # SCA-9621 rule kept (David, 2026-12-19): a code sent with a same-plan interval switch goes on the upcoming phase.
    env = _build_env(monkeypatch, promos={'EXTRA10': 'promo_extra_10'})

    response = env.client.post(
        '/v1/payments/upgrade-subscription',
        json={'price_id': PRO_YEAR, 'promotion_code': 'EXTRA10'},
    )

    assert response.status_code == 200, response.text
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert 'discounts' not in phases[0]
    assert phases[1]['discounts'] == [{'promotion_code': 'promo_extra_10'}]
    env.sub_modify.assert_not_called()


def test_scheduled_interval_switch_without_code_is_unchanged(monkeypatch):
    env = _build_env(monkeypatch)

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 200, response.text
    assert response.json()['schedule_id'] == 'sched_new'
    env.schedule_create.assert_called_once_with(from_subscription='sub_fixture')
    phases = env.schedule_modify.call_args.kwargs['phases']
    assert 'discounts' not in phases[0]
    assert 'discounts' not in phases[1]
    env.sub_modify.assert_not_called()


def test_schedule_create_failure_restores_prior_schedule_and_preserves_end_behavior(monkeypatch):
    now = int(time.time())
    period_start = now - 5 * 86400
    period_end = now + 25 * 86400
    prior_schedule = SimpleNamespace(
        id='sched_old',
        status='active',
        subscription='sub_fixture',
        end_behavior='cancel',
        current_phase={'start_date': period_start, 'end_date': period_end},
        phases=[
            {
                'start_date': period_start,
                'end_date': period_end,
                'discounts': [],
                'items': [{'price': PRO_MONTH, 'quantity': 1}],
            },
            {
                'start_date': period_end,
                'end_date': period_end + 365 * 86400,
                'discounts': [{'coupon': PREPAID_COUPON, 'discount': None, 'promotion_code': None}],
                'items': [{'price': PRO_YEAR, 'quantity': 1}],
            },
        ],
    )
    env = _build_env(monkeypatch, existing_schedules=[prior_schedule])
    env.schedule_create.side_effect = [
        stripe.error.APIConnectionError('transient create failure'),
        SimpleNamespace(id='sched_restored'),
    ]

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 500
    assert env.schedule_create.call_count == 2
    assert env.schedule_modify.call_args.args[0] == 'sched_restored'
    assert env.schedule_modify.call_args.kwargs['end_behavior'] == 'cancel'
    assert env.schedule_modify.call_args.kwargs['phases'][1]['discounts'] == [{'coupon': PREPAID_COUPON}]


def test_restore_released_schedule_releases_orphan_when_restore_modify_fails(monkeypatch):
    now = int(time.time())
    period_start = now - 5 * 86400
    period_end = now + 25 * 86400
    prior_schedule = SimpleNamespace(
        id='sched_old',
        status='active',
        subscription='sub_fixture',
        current_phase={'start_date': period_start, 'end_date': period_end},
        phases=[
            {
                'start_date': period_start,
                'end_date': period_end,
                'discounts': [],
                'items': [{'price': PLUS_MONTH, 'quantity': 1}],
            },
            {
                'start_date': period_end,
                'end_date': period_end + 365 * 86400,
                'discounts': [{'coupon': PREPAID_COUPON, 'discount': None, 'promotion_code': None}],
                'items': [{'price': PLUS_YEAR, 'quantity': 1}],
            },
        ],
    )
    env = _build_env(monkeypatch, plan=PlanType.plus, current_price_id=PLUS_MONTH, existing_schedules=[prior_schedule])
    env.sub_modify.side_effect = stripe.error.CardError('declined', param=None, code='card_declined')
    env.schedule_create.return_value = SimpleNamespace(id='sched_orphan_restore')
    env.schedule_modify.side_effect = stripe.error.APIConnectionError('restore modify down')

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_MONTH})

    assert response.status_code == 402
    released_ids = [c.args[0] for c in env.schedule_release.call_args_list]
    assert released_ids == ['sched_old', 'sched_orphan_restore']


def test_verify_schedule_phase1_discounts_catches_dropped_phase_1_discount(monkeypatch):
    now = int(time.time())
    existing = {
        'id': 'di_existing',
        'coupon': {'id': PREPAID_COUPON, 'duration': 'repeating', 'duration_in_months': 12},
        'start': now - 60,
        'end': now + 365 * 86400,
    }
    env = _build_env(monkeypatch, sub_extra={'discount': existing, 'discounts': ['di_existing']})
    # 1 discount expected on Phase 1, Stripe returns none -> fail closed & rollback.
    env.schedule_modify.return_value = SimpleNamespace(
        id='sched_new',
        phases=[{'discounts': [{'discount': 'di_existing'}]}, {'discounts': []}],
    )

    response = env.client.post('/v1/payments/upgrade-subscription', json={'price_id': PRO_YEAR})

    assert response.status_code == 500
    env.schedule_release.assert_called_once_with('sched_new')


def test_plan_switch_refuses_a_code_omi_already_redeemed(monkeypatch):
    env = _build_env(
        monkeypatch,
        plan=PlanType.plus,
        current_price_id=PLUS_MONTH,
        promos={'EXTRA10': 'promo_extra_10'},
    )
    env.redemption_claims['promo_extra_10'] = {'uid': 'someone', 'subscription_id': 'sub_other'}

    response = env.client.post(
        '/v1/payments/upgrade-subscription',
        json={'price_id': PRO_MONTH, 'promotion_code': 'EXTRA10'},
    )

    assert response.status_code == 409
    assert response.json()['detail'] == 'This code has already been used.'
    env.sub_modify.assert_not_called()
    env.schedule_release.assert_not_called()
