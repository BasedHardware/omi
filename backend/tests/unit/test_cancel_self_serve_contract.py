"""Permanent self-serve cancellation contract for active Stripe subscribers.

Active or trialing card-backed subscribers can cancel self-serve regardless of schedule
discounts. If Stripe cannot return the schedule after a retry, return 503 without changes
so the subscriber can retry safely.
"""

from __future__ import annotations

import os
import time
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


def _future_schedule(discounts):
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
    cancel_world.modify.assert_called_once()
    if sub.get('schedule'):
        cancel_world.schedule_release.assert_called_once_with('sub_sched_1')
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


@pytest.mark.parametrize('retry', [False, True])
@pytest.mark.parametrize('status', ['active', 'trialing'])
@pytest.mark.parametrize(
    'discount',
    [
        {'coupon': {'id': PREPAID_YEAR_COUPON}},
        {'promotion_code': {'coupon': {'id': PREPAID_YEAR_COUPON}}},
    ],
)
def test_self_serve_cancel_keeps_scheduled_prepaid_year(cancel_world, status, discount, retry):
    cancel_world.retrieve.return_value = _base_sub(status=status, schedule='sub_sched_1')
    reads = [payment.stripe.APIConnectionError('transient failure')] if retry else []
    cancel_world.schedule_retrieve.side_effect = [*reads, _future_schedule([discount])]

    response = cancel_world.client.delete('/v1/payments/subscription')

    assert response.status_code == 200
    assert 'forfeited' not in response.json()['message']
    assert 'contact support' not in response.json()['message'].lower()
    assert 'Cancelling would remove your upcoming discount' not in response.json()['message']
    assert 'X-Omi-Cancel-Warning' not in response.headers
    cancel_world.schedule_modify.assert_called_once_with('sub_sched_1', end_behavior='cancel')
    cancel_world.schedule_release.assert_not_called()
    cancel_world.modify.assert_not_called()
    cancel_world.update.assert_called_once_with(
        'uid_contract', 'sub_active_1', cancel_at_period_end=True, expected_revision='rev_1'
    )


@pytest.mark.parametrize('landed', [False, True])
def test_cancel_connection_failure_restores_schedule_only_if_still_renewing(cancel_world, landed):
    cancel_world.retrieve.side_effect = [
        _base_sub(schedule='sub_sched_1'),
        _base_sub(cancel_at_period_end=landed),
    ]
    promo = {'promotion_code': 'promo_annual_switch'}
    cancel_world.schedule_retrieve.return_value = _future_schedule([promo])
    cancel_world.modify.side_effect = payment.stripe.APIConnectionError('connection lost')

    response = cancel_world.client.delete('/v1/payments/subscription')

    cancel_world.schedule_release.assert_called_once_with('sub_sched_1')
    if landed:
        assert response.status_code == 200
        assert response.headers['X-Omi-Cancel-Warning'] == 'upcoming_discount_forfeited'
        cancel_world.schedule_create.assert_not_called()
    else:
        assert response.status_code == 500
        cancel_world.update.assert_not_called()
        cancel_world.schedule_create.assert_called_once_with(from_subscription='sub_active_1')
        assert cancel_world.schedule_modify.call_args.args == ('sched_restored',)
        assert cancel_world.schedule_modify.call_args.kwargs['phases'][1]['discounts'] == [promo]
