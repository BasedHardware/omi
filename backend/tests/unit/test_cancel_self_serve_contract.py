"""Permanent self-serve cancellation contract for active Stripe subscribers.

Active or trialing card-backed subscribers calling ``DELETE /v1/payments/subscription`` must
ALWAYS be able to cancel self-serve (HTTP 200). An attached SubscriptionSchedule — with or
without an upcoming coupon or promotion code, and even if Stripe fails to return schedule
metadata — must never produce an HTTP 4xx response or tell the user to contact Support.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import routers.payment as payment  # noqa: E402
from config import prepaid_year  # noqa: E402

PAYMENT_SOURCE = Path(__file__).resolve().parents[2] / 'routers' / 'payment.py'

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
            {'start_date': STARTED, 'end_date': PERIOD_END},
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
            'active_with_prepaid_coupon_schedule',
            _base_sub(schedule='sub_sched_1'),
            _future_schedule([{'coupon': {'id': PREPAID_YEAR_COUPON, 'percent_off': 100.0}}]),
            True,
        ),
        (
            'active_with_schedule_metadata_read_error',
            _base_sub(schedule='sub_sched_1'),
            payment.stripe.APIConnectionError('transient schedule read failure'),
            False,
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
    if isinstance(schedule_result, Exception):
        cancel_world.schedule_retrieve.side_effect = schedule_result
    elif schedule_result is not None:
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
    cancel_world.modify.assert_called_once()
    if sub.get('schedule'):
        cancel_world.schedule_release.assert_called_once_with('sub_sched_1')
    if expect_forfeiture_warning:
        assert 'forfeited' in body['message'].lower()
        assert response.headers.get('X-Omi-Cancel-Warning') == 'upcoming_discount_forfeited'
    else:
        assert 'X-Omi-Cancel-Warning' not in response.headers


def test_cancel_subscription_endpoint_never_blocks_cancel_with_support_contact_message():
    source = PAYMENT_SOURCE.read_text(encoding='utf-8')
    start = source.index('def cancel_subscription_endpoint(')
    end = source.index('\nasync def ', start + 1)
    func_source = source[start:end]

    assert 'contact support' not in func_source.lower()
    assert 'Cancelling would remove your upcoming discount' not in func_source
