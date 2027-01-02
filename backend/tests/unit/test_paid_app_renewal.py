"""A paid app's entitlement must follow the Stripe subscription, not a 30-day timer.

Renewals follow the Stripe period plus grace, with a fixed fallback window.
These tests drive the real webhook handler and the real subscription routes with Stripe
faked at the boundary.
"""

import os

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key-not-real")
os.environ.setdefault("PINECONE_API_KEY", "test-pinecone-key-not-real")

import asyncio
import time

import pytest
from fastapi import HTTPException

import routers.payment as payment
from utils import apps as apps_utils

_DAY = 60 * 60 * 24


class _Request:
    @staticmethod
    async def body():
        return b'{}'


def _invoice_event(event_type, subscription_id):
    return {'type': event_type, 'created': int(time.time()), 'data': {'object': {'subscription': subscription_id}}}


@pytest.fixture
def webhook(monkeypatch):
    """Drive stripe_webhook with a chosen event; record paid_app re-arms."""
    rearmed = []

    def _install(event, subscription_metadata):
        monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda payload, sig: event)
        monkeypatch.setattr(
            payment.stripe.Subscription,
            'retrieve',
            staticmethod(lambda sub_id: {'id': sub_id, 'metadata': subscription_metadata}),
        )
        monkeypatch.setattr(
            payment,
            'paid_app',
            lambda app_id, uid, current_period_end=None, paid_at=None: rearmed.append((app_id, uid)),
        )
        return rearmed

    return _install


def _run_webhook():
    return asyncio.run(payment.stripe_webhook(_Request(), 'sig'))


def test_a_renewal_invoice_re_arms_the_paid_app_entitlement(webhook):
    rearmed = webhook(_invoice_event('invoice.paid', 'sub_1'), {'uid': 'user-1', 'app_id': 'app-1'})

    assert _run_webhook() == {"status": "success"}
    assert rearmed == [('app-1', 'user-1')]


def test_the_payment_succeeded_alias_re_arms_it_too(webhook):
    rearmed = webhook(_invoice_event('invoice.payment_succeeded', 'sub_1'), {'uid': 'user-1', 'app_id': 'app-1'})

    assert _run_webhook() == {"status": "success"}
    assert rearmed == [('app-1', 'user-1')]


def test_an_invoice_for_a_plan_subscription_is_left_alone(webhook):
    rearmed = webhook(_invoice_event('invoice.paid', 'sub_1'), {'uid': 'user-1'})

    assert _run_webhook() == {"status": "success"}
    assert rearmed == []


def test_an_invoice_with_no_subscription_is_left_alone(webhook):
    rearmed = webhook(_invoice_event('invoice.paid', None), {'uid': 'user-1', 'app_id': 'app-1'})

    assert _run_webhook() == {"status": "success"}
    assert rearmed == []


def test_an_unreadable_subscription_retries_the_webhook(webhook, monkeypatch):
    rearmed = webhook(_invoice_event('invoice.paid', 'sub_1'), {'uid': 'user-1', 'app_id': 'app-1'})

    def _boom(sub_id):
        raise RuntimeError('stripe unavailable')

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', staticmethod(_boom))

    with pytest.raises(HTTPException) as error:
        _run_webhook()
    assert error.value.status_code == 503
    assert rearmed == []


def _record_entitlement_expiries(monkeypatch):
    expiries = []
    monkeypatch.setattr(
        apps_utils, 'set_user_paid_app', lambda app_id, uid, expires_at: expiries.append((app_id, uid, expires_at))
    )
    return expiries


def test_a_renewal_keeps_the_entitlement_through_a_31_day_period(monkeypatch):
    period_end = int(time.time()) + 31 * _DAY
    monkeypatch.setattr(
        payment.stripe_utils, 'parse_event', lambda payload, sig: _invoice_event('invoice.paid', 'sub_1')
    )
    monkeypatch.setattr(
        payment.stripe.Subscription,
        'retrieve',
        staticmethod(
            lambda sub_id: {
                'id': sub_id,
                'metadata': {'uid': 'user-1', 'app_id': 'app-1'},
                'current_period_end': period_end,
            }
        ),
    )
    expiries = _record_entitlement_expiries(monkeypatch)

    assert _run_webhook() == {"status": "success"}
    [(app_id, uid, expires_at)] = expiries
    assert (app_id, uid) == ('app-1', 'user-1')
    assert expires_at == period_end + _DAY


def test_a_purchase_keeps_the_entitlement_through_a_31_day_first_period(monkeypatch):
    period_end = int(time.time()) + 31 * _DAY
    session = {
        'id': 'cs_1',
        'client_reference_id': 'uid_user-1',
        'metadata': {'app_id': 'app-1'},
        'subscription': 'sub_1',
        'customer': 'cus_1',
    }
    monkeypatch.setattr(
        payment.stripe_utils,
        'parse_event',
        lambda payload, sig: {'type': 'checkout.session.completed', 'data': {'object': session}},
    )
    monkeypatch.setattr(
        payment.stripe_utils,
        'modify_subscription',
        lambda sub_id, **kwargs: {'id': sub_id, 'metadata': kwargs['metadata'], 'current_period_end': period_end},
    )
    monkeypatch.setattr(payment, 'set_user_app_sub_customer_id', lambda app_id, uid, customer_id: None)
    monkeypatch.setattr(payment.apps_db, 'record_paid_app_subscription_id', lambda uid, app_id, subscription_id: None)
    expiries = _record_entitlement_expiries(monkeypatch)

    assert _run_webhook() == {"status": "success"}
    [(app_id, uid, expires_at)] = expiries
    assert (app_id, uid) == ('app-1', 'user-1')
    assert expires_at == period_end + _DAY


def test_an_elapsed_period_still_gets_the_renewal_grace(monkeypatch):
    expiries = _record_entitlement_expiries(monkeypatch)

    now = int(time.time())
    apps_utils.paid_app('app-1', 'user-1', now - 2 * _DAY, paid_at=now)

    assert expiries == [('app-1', 'user-1', now + apps_utils._PAID_APP_RENEWAL_GRACE_SECONDS)]


def test_a_live_subscription_can_be_cancelled_when_the_entitlement_cache_is_cold(monkeypatch):
    cancelled = []

    def _modify(sub_id, **kwargs):
        cancelled.append((sub_id, kwargs))
        return {'status': 'active', 'cancel_at_period_end': True, 'current_period_end': 1800000000}

    monkeypatch.setattr(
        payment, 'find_app_subscription', lambda app_id, uid, status_filter='all': {'id': 'sub_1', 'status': 'active'}
    )
    monkeypatch.setattr(payment.stripe_utils, 'find_app_subscription_ids', lambda app_id, uid: [])
    monkeypatch.setattr(
        payment.stripe.Subscription,
        'retrieve',
        lambda sub_id: {'status': 'active', 'metadata': {'uid': 'user-1', 'app_id': 'app-1'}},
    )
    monkeypatch.setattr(payment.stripe.Subscription, 'modify', _modify)
    monkeypatch.setattr(payment.apps_db, 'get_paid_app_subscription_ids', lambda uid, app_id: [])

    result = payment.cancel_app_subscription('app-1', uid='user-1')

    assert cancelled == [('sub_1', {'cancel_at_period_end': True, 'proration_behavior': 'none'})]
    assert result['status'] == 'success'
    assert result['cancel_at_period_end'] is True


def test_a_live_subscription_is_reported_when_the_entitlement_cache_is_cold(monkeypatch):
    monkeypatch.setattr(
        payment,
        'find_app_subscription',
        lambda app_id, uid, status_filter='all': {
            'id': 'sub_1',
            'status': 'active',
            'current_period_end': 1800000000,
            'cancel_at_period_end': False,
            'items': {'data': [{'price': {'id': 'price_1'}}]},
        },
    )

    result = payment.get_app_subscription('app-1', uid='user-1')

    assert result['subscription'] is not None
    assert result['subscription']['id'] == 'sub_1'
    assert result['subscription']['status'] == 'active'


@pytest.mark.parametrize('kind', ['invoice.paid', 'invoice.payment_succeeded'])
@pytest.mark.parametrize('failure', ['resource_missing', 'invalid_request', 'storage'])
def test_only_a_confirmed_missing_subscription_is_acknowledged(webhook, monkeypatch, caplog, kind, failure):
    webhook(_invoice_event(kind, 'sub_1'), {'uid': 'user-1', 'app_id': 'app-1'})

    def fail(*args):
        if failure == 'storage':
            raise RuntimeError('private provider detail')
        raise payment.stripe.error.InvalidRequestError('private provider detail', 'id', code=failure)

    if failure == 'storage':
        monkeypatch.setattr(payment, 'paid_app', fail)
    else:
        monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', fail)
    if failure == 'resource_missing':
        assert _run_webhook() == {'status': 'success'}
    else:
        with pytest.raises(HTTPException) as error:
            _run_webhook()
        assert error.value.status_code == 503
        assert error.value.detail == 'Invoice paid handling must be retried'
    assert 'private provider detail' not in caplog.text


@pytest.mark.parametrize('kind', ['invoice.paid', 'invoice.payment_succeeded'])
@pytest.mark.parametrize('period_offset,window', [(31 * _DAY, 32 * _DAY), (None, 30 * _DAY), (-1, _DAY)])
def test_invoice_retry_preserves_expiry(monkeypatch, kind, period_offset, window):
    from datetime import datetime
    from types import SimpleNamespace

    from database import redis_db

    paid_at = 1900000000
    event = _invoice_event(kind, 'sub_1')
    event.update(id='evt_1', created=paid_at)
    if kind == 'invoice.paid':
        event['data']['object']['status_transitions'] = {'paid_at': paid_at}
        event['created'] += 5
    subscription = {'metadata': {'uid': 'user-1', 'app_id': 'app-1'}}
    if period_offset is not None:
        subscription['current_period_end'] = paid_at + period_offset
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda payload, sig: event)
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', staticmethod(lambda sub_id: subscription))
    monkeypatch.setattr(payment, 'observe_verified_event', lambda event: asyncio.sleep(0))
    monkeypatch.setattr(payment, '_deletion_webhook_blocks_entitlement', lambda *args: asyncio.sleep(0, result=False))
    now = paid_at + 5
    monkeypatch.setattr(apps_utils, 'datetime', SimpleNamespace(now=lambda tz: datetime.fromtimestamp(now, tz)))
    writes = []

    def store(key, value, **options):
        writes.append((key, value, options))
        if len(writes) == 1:
            raise ConnectionError('lost acknowledgement')

    monkeypatch.setattr(redis_db, 'r', SimpleNamespace(set=store))
    with pytest.raises(HTTPException) as error:
        _run_webhook()
    assert error.value.status_code == 503
    for delay in (60, 120, window):
        now = paid_at + delay
        assert _run_webhook() == {'status': 'success'}
    # The delivery at expiry must leave any newer entitlement alone.
    assert writes == [('users:user-1:paid_apps:app-1', 'app-1', {'exat': paid_at + window})] * 3
