"""Permanent self-serve cancellation contract for active Stripe subscribers.

Active or trialing card-backed subscribers can cancel self-serve regardless of schedule
discounts. If Stripe cannot return the schedule after a retry, return 503 without changes
so the subscriber can retry safely.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import routers.payment as payment  # noqa: E402
from config import prepaid_year  # noqa: E402

DAY = 86400
NOW = int(time.time())
STARTED = NOW - 5 * DAY
PERIOD_END = NOW + 25 * DAY
YEAR_END = NOW + 360 * DAY
PREPAID_YEAR_COUPON = next(iter(prepaid_year.COUPON_IDS))


def _base_sub(**overrides):
    sub = {
        'id': 'sub_active_1',
        'object': 'subscription',
        'status': 'active',
        'customer': 'cus_1',
        'metadata': {'uid': 'uid_contract'},
        'current_period_start': STARTED,
        'current_period_end': PERIOD_END,
        'cancel_at': None,
        'cancel_at_period_end': False,
        'discount': None,
        'discounts': [],
        'schedule': None,
        'items': {'data': [{'price': {'id': 'price_pro_month', 'recurring': {'interval': 'month'}}}]},
    }
    sub.update(overrides)
    return sub


def _future_schedule(discounts) -> dict:
    return {
        'id': 'sub_sched_1',
        'phases': [
            {'start_date': STARTED, 'end_date': PERIOD_END, 'items': [{'price': 'price_pro_month'}]},
            {
                'start_date': PERIOD_END,
                'end_date': YEAR_END,
                'items': [{'price': 'price_pro_year'}],
                'discounts': discounts,
            },
        ],
    }


@pytest.fixture
def cancel_world(monkeypatch):
    app = FastAPI()
    app.include_router(payment.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: 'uid_contract'
    mocks = SimpleNamespace(
        client=TestClient(app),
        retrieve=Mock(),
        discovery=Mock(return_value=(set(), True)),
        schedule_retrieve=Mock(),
        schedule_release=Mock(),
        schedule_modify=Mock(),
        schedule_create=Mock(return_value=SimpleNamespace(id='sched_restored')),
        modify=Mock(),
        update=Mock(return_value=True),
        clear=Mock(return_value=True),
    )
    monkeypatch.setattr(
        payment.users_db,
        'get_user_subscription',
        Mock(return_value=payment.Subscription(stripe_subscription_id='sub_active_1')),
    )
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: 'cus_1')
    monkeypatch.setattr(payment.stripe_utils, 'plan_cancellation_ids', mocks.discovery)
    monkeypatch.setattr(payment.users_db, 'stripe_renewal_state', Mock(return_value={'revision': 'rev_1'}))
    monkeypatch.setattr(payment.users_db, 'set_stripe_renewal_state', mocks.update)
    monkeypatch.setattr(payment.users_db, 'clear_stripe_renewal_state', mocks.clear)
    monkeypatch.setattr(payment.users_db, 'set_user_cancellation_feedback', Mock())
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', mocks.retrieve)
    monkeypatch.setattr(payment.stripe.Subscription, 'modify', mocks.modify)
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'retrieve', mocks.schedule_retrieve)
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'release', mocks.schedule_release)
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'modify', mocks.schedule_modify)
    monkeypatch.setattr(payment.stripe.SubscriptionSchedule, 'create', mocks.schedule_create)
    return mocks


@pytest.mark.parametrize(
    ('label', 'sub', 'schedule_result', 'expect_forfeiture_warning'),
    [
        ('active_monthly_plain', _base_sub(), None, False),
        ('trialing_plain', _base_sub(status='trialing', trial_end=PERIOD_END), None, False),
        (
            'active_with_undiscounted_schedule',
            _base_sub(schedule='sub_sched_1'),
            _future_schedule([]),
            False,
        ),
        (
            'active_with_partial_promo_schedule',
            _base_sub(schedule='sub_sched_1'),
            _future_schedule([{'coupon': {'id': 'SAVE20', 'percent_off': 20}}]),
            True,
        ),
        (
            'active_with_discount_reference',
            _base_sub(schedule='sub_sched_1'),
            _future_schedule([{'discount': {'id': 'di_promo', 'source': {'coupon': 'SAVE20'}}}]),
            True,
        ),
        (
            'active_with_promo_code_schedule',
            _base_sub(schedule='sub_sched_1'),
            _future_schedule([{'promotion_code': 'promo_annual_switch'}]),
            True,
        ),
        (
            'trialing_with_prepaid_year_on_subscription',
            _base_sub(
                status='trialing',
                trial_end=PERIOD_END,
                discount={
                    'id': 'di_1',
                    'coupon': {'id': PREPAID_YEAR_COUPON, 'percent_off': 100.0},
                    'start': STARTED,
                    'end': YEAR_END,
                },
            ),
            None,
            False,
        ),
    ],
)
def test_active_subscriber_in_app_cancel_never_blocked_with_4xx(
    cancel_world, label, sub, schedule_result, expect_forfeiture_warning
):
    cancel_world.retrieve.return_value = sub
    cancel_world.schedule_retrieve.return_value = schedule_result
    if schedule_result:
        cancel_world.schedule_modify.return_value = {'end_behavior': 'cancel', 'phases': schedule_result['phases'][:1]}

    if sub.get('discount') and sub['discount']['coupon']['id'] == PREPAID_YEAR_COUPON:
        cancel_world.modify.return_value = {**sub, 'cancel_at': YEAR_END, 'cancel_at_period_end': False}
    else:
        cancel_world.modify.return_value = {**sub, 'cancel_at_period_end': True}

    response = cancel_world.client.delete('/v1/payments/subscription')

    assert response.status_code == 200, f'{label}: expected 200, got {response.status_code} ({response.text})'
    body = response.json()
    assert body['status'] == 'ok'
    assert 'contact support' not in body['message'].lower()
    assert 'Cancelling would remove your upcoming discount' not in body['message']
    cancel_world.schedule_release.assert_not_called()
    if sub.get('schedule'):
        cancel_world.modify.assert_not_called()
        cancel_world.schedule_modify.assert_called_once_with(
            'sub_sched_1', end_behavior='cancel', phases=schedule_result['phases'][:1], proration_behavior='none'
        )
    else:
        cancel_world.modify.assert_called_once()
    if expect_forfeiture_warning:
        assert 'forfeited' in body['message'].lower()
        assert response.headers.get('X-Omi-Cancel-Warning') == 'upcoming_discount_forfeited'
    else:
        assert 'X-Omi-Cancel-Warning' not in response.headers


def test_active_with_schedule_metadata_read_error(cancel_world):
    cancel_world.retrieve.return_value = _base_sub(schedule='sub_sched_1')
    cancel_world.schedule_retrieve.side_effect = payment.stripe.APIConnectionError('schedule unavailable')

    response = cancel_world.client.delete('/v1/payments/subscription')

    assert response.status_code == 503
    assert 'try again' in response.json()['detail'].lower()
    assert cancel_world.schedule_retrieve.call_count == 2
    cancel_world.schedule_release.assert_not_called()
    cancel_world.schedule_modify.assert_not_called()
    cancel_world.schedule_create.assert_not_called()
    cancel_world.modify.assert_not_called()
    cancel_world.update.assert_not_called()
    cancel_world.clear.assert_not_called()


@pytest.mark.parametrize('reference', ['di_year', {'id': 'di_year'}])
def test_unresolved_discount_reference_leaves_schedule_untouched(cancel_world, reference):
    cancel_world.retrieve.return_value = _base_sub(schedule='sub_sched_1')
    cancel_world.schedule_retrieve.return_value = _future_schedule([{'discount': reference}])

    response = cancel_world.client.delete('/v1/payments/subscription')

    assert response.status_code == 503
    assert 'phases.discounts.discount' in cancel_world.schedule_retrieve.call_args.kwargs['expand']
    cancel_world.schedule_modify.assert_not_called()
    cancel_world.schedule_release.assert_not_called()
    cancel_world.modify.assert_not_called()
    cancel_world.update.assert_not_called()
    cancel_world.clear.assert_not_called()


@pytest.mark.parametrize('paid_followup', [False, True])
def test_cancel_preserves_current_prepaid_phase_with_bare_subscription_discount(cancel_world, paid_followup):
    cancel_world.retrieve.return_value = _base_sub(schedule='sub_sched_1', discounts=['di_year'])
    current = {
        'start_date': STARTED,
        'end_date': YEAR_END,
        'items': [{'price': 'price_pro_month'}],
        'discounts': [{'discount': {'id': 'di_year', 'coupon': PREPAID_YEAR_COUPON}}],
    }
    phases = [current]
    if paid_followup:
        phases.append({'start_date': YEAR_END, 'end_date': YEAR_END + 30 * DAY, 'items': [{'price': 'price_paid'}]})
    cancel_world.schedule_retrieve.return_value = {'phases': phases}
    cancel_world.schedule_modify.return_value = {'end_behavior': 'cancel', 'phases': [current]}

    response = cancel_world.client.delete('/v1/payments/subscription')

    assert response.status_code == 200
    assert 'prepaid year' in response.json()['message']
    cancel_world.schedule_modify.assert_called_once()
    params = cancel_world.schedule_modify.call_args.kwargs
    assert params['end_behavior'] == 'cancel'
    if paid_followup:
        assert params['phases'] == [{**current, 'discounts': [{'discount': 'di_year'}]}]
    else:
        assert 'phases' not in params
    cancel_world.schedule_release.assert_not_called()
    cancel_world.modify.assert_not_called()
    cancel_world.update.assert_called_once_with(
        'uid_contract', 'sub_active_1', cancel_at_period_end=True, expected_revision='rev_1'
    )


@pytest.mark.parametrize('retry', [False, True])
@pytest.mark.parametrize('status', ['active', 'trialing'])
@pytest.mark.parametrize(
    'discount',
    [
        {'coupon': {'id': PREPAID_YEAR_COUPON}},
        {'discount': {'id': 'di_year', 'coupon': {'id': PREPAID_YEAR_COUPON}}},
        {'discount': {'id': 'di_year', 'source': {'coupon': PREPAID_YEAR_COUPON}}},
        {'promotion_code': {'id': 'promo_year', 'coupon': {'id': PREPAID_YEAR_COUPON}}},
    ],
)
def test_self_serve_cancel_keeps_scheduled_prepaid_year(cancel_world, status, discount, retry):
    cancel_world.retrieve.return_value = _base_sub(status=status, schedule='sub_sched_1')
    reads = [payment.stripe.APIConnectionError('transient failure')] if retry else []
    schedule = _future_schedule([discount])
    cancel_world.schedule_retrieve.side_effect = [*reads, schedule]
    cancel_world.schedule_modify.return_value = {**schedule, 'end_behavior': 'cancel'}

    response = cancel_world.client.delete('/v1/payments/subscription')

    assert response.status_code == 200
    assert 'forfeited' not in response.json()['message']
    assert 'contact support' not in response.json()['message'].lower()
    assert 'Cancelling would remove your upcoming discount' not in response.json()['message']
    assert 'X-Omi-Cancel-Warning' not in response.headers
    cancel_world.schedule_modify.assert_called_once_with(
        'sub_sched_1',
        end_behavior='cancel',
        expand=payment.stripe_utils._SCHEDULE_EXPAND,
    )
    cancel_world.schedule_release.assert_not_called()
    cancel_world.modify.assert_not_called()
    cancel_world.update.assert_called_once_with(
        'uid_contract', 'sub_active_1', cancel_at_period_end=True, expected_revision='rev_1'
    )


@pytest.mark.parametrize('status', ['active', 'trialing'])
@pytest.mark.parametrize('promo', [False, True])
def test_cancel_moves_prepaid_year_ahead_of_paid_gap(cancel_world, status, promo):
    # Moving the year from March to January must include February 29.
    start = int(datetime(2032, 1, 1, tzinfo=timezone.utc).timestamp())
    end = int(datetime(2033, 1, 1, tzinfo=timezone.utc).timestamp())
    cancel_world.retrieve.return_value = _base_sub(
        status=status,
        schedule='sub_sched_1',
        current_period_end=start,
        trial_end=start if status == 'trialing' else None,
    )
    current = {'start_date': STARTED, 'end_date': start, 'items': [{'price': 'price_current'}]}
    if status == 'trialing':
        current['trial_end'] = start
    gap: dict = {'start_date': start, 'end_date': start + 60 * DAY, 'items': [{'price': 'price_paid'}]}
    if promo:
        gap['discounts'] = [{'coupon': 'SAVE20'}]
    prepaid = {
        'start_date': gap['end_date'],
        'end_date': gap['end_date'] + 365 * DAY,
        'items': [{'price': 'price_year'}],
        'discounts': [{'coupon': PREPAID_YEAR_COUPON}],
    }
    cancel_world.schedule_retrieve.return_value = {'phases': [current, gap, prepaid]}
    cancel_world.schedule_modify.return_value = {
        'end_behavior': 'cancel',
        'phases': [current, {**prepaid, 'start_date': start, 'end_date': end}],
    }

    response = cancel_world.client.delete('/v1/payments/subscription')

    assert response.status_code == 200
    assert 'prepaid year' in response.json()['message']
    if promo:
        assert 'promotion was forfeited' in response.json()['message']
        assert response.headers['X-Omi-Cancel-Warning'] == 'upcoming_discount_forfeited'
    else:
        assert 'X-Omi-Cancel-Warning' not in response.headers
    cancel_world.schedule_modify.assert_called_once()
    params = cancel_world.schedule_modify.call_args.kwargs
    assert params['end_behavior'] == 'cancel'
    assert params['proration_behavior'] == 'none'
    first, last = params['phases']
    assert first['end_date'] == start
    assert first.get('trial', False) == (status == 'trialing')
    assert last == {'items': prepaid['items'], 'discounts': prepaid['discounts'], 'end_date': end}
    cancel_world.schedule_release.assert_not_called()
    cancel_world.modify.assert_not_called()
    cancel_world.update.assert_called_once_with(
        'uid_contract', 'sub_active_1', cancel_at_period_end=True, expected_revision='rev_1'
    )


@pytest.mark.parametrize(
    ('discount', 'serialized'),
    [
        ({'coupon': PREPAID_YEAR_COUPON}, {'coupon': PREPAID_YEAR_COUPON}),
        ({'discount': {'id': 'di_year', 'coupon': PREPAID_YEAR_COUPON}}, {'discount': 'di_year'}),
        ({'promotion_code': {'id': 'promo_year', 'coupon': PREPAID_YEAR_COUPON}}, {'promotion_code': 'promo_year'}),
    ],
)
@pytest.mark.parametrize('outcome', ['kept', 'missing', 'moved'])
def test_cancel_keeps_prepaid_discount_on_annual_item(cancel_world, discount, serialized, outcome):
    cancel_world.retrieve.return_value = _base_sub(schedule='sub_sched_1')
    schedule = _future_schedule([])
    current, annual = schedule['phases']
    annual['items'][0]['discounts'] = [discount]
    schedule['phases'].append(
        {'start_date': YEAR_END, 'end_date': YEAR_END + 365 * DAY, 'items': [{'price': 'price_full'}]}
    )
    cancel_world.schedule_retrieve.return_value = schedule
    returned = annual
    if outcome != 'kept':
        returned = {**annual, 'items': [{'price': 'price_pro_year'}]}
        if outcome == 'moved':
            returned['discounts'] = [discount]
    cancel_world.schedule_modify.return_value = {'end_behavior': 'cancel', 'phases': [current, returned]}

    response = cancel_world.client.delete('/v1/payments/subscription')

    assert response.status_code == (200 if outcome == 'kept' else 503)
    for call in (cancel_world.schedule_retrieve, cancel_world.schedule_modify):
        assert {
            'phases.discounts.coupon',
            'phases.discounts.promotion_code.coupon',
            'phases.discounts.discount',
            'phases.items.discounts.coupon',
            'phases.items.discounts.promotion_code',
            'phases.items.discounts.discount',
        } <= set(call.call_args.kwargs['expand'])
    assert cancel_world.schedule_modify.call_args.kwargs['phases'][-1] == {
        'end_date': YEAR_END,
        'items': [{'price': 'price_pro_year', 'discounts': [serialized]}],
    }
    cancel_world.schedule_release.assert_not_called()
    assert cancel_world.update.called == (outcome == 'kept')


@pytest.mark.parametrize('outcome', ['confirmed', 'paid_phase_remains', 'coupon_missing', 'still_renewing'])
@pytest.mark.parametrize(
    ('discount', 'serialized'),
    [
        ({'coupon': {'id': PREPAID_YEAR_COUPON}}, {'coupon': PREPAID_YEAR_COUPON}),
        ({'discount': {'id': 'di_year', 'coupon': PREPAID_YEAR_COUPON}}, {'discount': 'di_year'}),
    ],
)
def test_cancel_truncates_paid_phase_after_prepaid_year(cancel_world, outcome, discount, serialized):
    cancel_world.retrieve.return_value = _base_sub(schedule='sub_sched_1')
    schedule = _future_schedule([discount])
    schedule['phases'].append(
        {'start_date': YEAR_END, 'end_date': YEAR_END + 365 * DAY, 'items': [{'price': 'price_full'}]}
    )
    cancel_world.schedule_retrieve.return_value = schedule
    result = schedule['phases'][:2]
    if outcome == 'paid_phase_remains':
        result = schedule['phases']
    elif outcome == 'coupon_missing':
        result[1] = {**result[1], 'discounts': []}
    confirmed = outcome == 'confirmed'
    cancel_world.schedule_modify.return_value = {
        'end_behavior': 'release' if outcome == 'still_renewing' else 'cancel',
        'phases': result,
    }

    response = cancel_world.client.delete('/v1/payments/subscription')

    assert response.status_code == (200 if confirmed else 503)
    cancel_world.schedule_modify.assert_called_once_with(
        'sub_sched_1',
        end_behavior='cancel',
        expand=payment.stripe_utils._SCHEDULE_EXPAND,
        proration_behavior='none',
        phases=[
            schedule['phases'][0],
            {
                'end_date': YEAR_END,
                'items': [{'price': 'price_pro_year'}],
                'discounts': [serialized],
            },
        ],
    )
    cancel_world.schedule_release.assert_not_called()
    cancel_world.modify.assert_not_called()
    assert cancel_world.update.called == confirmed


@pytest.mark.parametrize('outcome', ['confirmed', 'renewing', 'unreadable'])
def test_lost_cancel_response_never_detaches_schedule(cancel_world, outcome):
    cancel_world.retrieve.return_value = _base_sub(schedule='sub_sched_1')
    schedule = _future_schedule([{'promotion_code': 'promo_annual_switch'}])
    confirmation = {
        'confirmed': {'end_behavior': 'cancel', 'phases': schedule['phases'][:1]},
        'renewing': schedule,
        'unreadable': payment.stripe.APIConnectionError('read failed'),
    }
    cancel_world.schedule_retrieve.side_effect = [schedule, confirmation[outcome]]
    cancel_world.schedule_modify.side_effect = payment.stripe.APIConnectionError('connection lost')

    response = cancel_world.client.delete('/v1/payments/subscription')

    cancel_world.schedule_modify.assert_called_once()
    assert cancel_world.schedule_retrieve.call_count == 2
    cancel_world.schedule_release.assert_not_called()
    cancel_world.schedule_create.assert_not_called()
    cancel_world.modify.assert_not_called()
    if outcome == 'confirmed':
        assert response.status_code == 200
        assert response.headers['X-Omi-Cancel-Warning'] == 'upcoming_discount_forfeited'
        cancel_world.update.assert_called_once()
    else:
        assert response.status_code == 503
        cancel_world.update.assert_not_called()


@pytest.mark.parametrize('prepaid', [False, True])
def test_discovered_schedule_is_protected_before_stored_cancellation(cancel_world, prepaid):
    stored = _base_sub()
    extra = _base_sub(id='sub_extra', schedule='sub_sched_1')
    cancel_world.discovery.return_value = ({'sub_active_1', 'sub_extra'}, True)
    cancel_world.retrieve.side_effect = [stored, extra, stored]
    coupon = PREPAID_YEAR_COUPON if prepaid else 'SAVE20'
    schedule = _future_schedule([{'discount': {'id': 'di_extra', 'coupon': coupon}}])
    cancel_world.schedule_retrieve.return_value = schedule
    retained = schedule['phases'] if prepaid else schedule['phases'][:1]
    cancel_world.schedule_modify.return_value = {'end_behavior': 'cancel', 'phases': retained}

    def cancel_stored(sid, **params):
        cancel_world.schedule_modify.assert_called_once()
        return {**stored, **params}

    cancel_world.modify.side_effect = cancel_stored
    response = cancel_world.client.delete('/v1/payments/subscription')

    assert response.status_code == 200
    assert cancel_world.schedule_modify.call_args.args == ('sub_sched_1',)
    assert cancel_world.schedule_modify.call_args.kwargs['end_behavior'] == 'cancel'
    cancel_world.schedule_release.assert_not_called()
    cancel_world.modify.assert_called_once_with(stored['id'], cancel_at_period_end=True, proration_behavior='none')
    cancel_world.update.assert_called_once_with(
        'uid_contract', stored['id'], cancel_at_period_end=True, expected_revision='rev_1'
    )
    if prepaid:
        assert 'prepaid year' in response.json()['message']
        assert 'X-Omi-Cancel-Warning' not in response.headers
    else:
        assert response.headers['X-Omi-Cancel-Warning'] == 'upcoming_discount_forfeited'
