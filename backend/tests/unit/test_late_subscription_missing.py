"""Verify paid subscription snapshots are ignored when Stripe reports resource_missing."""

import os

os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)
os.environ.setdefault('OPENAI_API_KEY', 'test-openai-key-not-real')
os.environ.setdefault('PINECONE_API_KEY', 'test-pinecone-key-not-real')

import asyncio
from types import SimpleNamespace

import pytest
import stripe

import routers.payment as payment
from models.users import PlanType
from utils import late_subscription_event

NOW = 1_800_000_000


def _counter_value(reason: str) -> float:
    return late_subscription_event.MISSING_SUBSCRIPTION_IGNORED.labels(reason=reason)._value.get()


def _paid_sub_obj(sub_id='sub_missing_123', status='active'):
    return {
        'id': sub_id,
        'status': status,
        'customer': 'cus_test_1',
        'current_period_start': NOW - 60,
        'current_period_end': NOW + 86_400 * 30,
        'cancel_at_period_end': False,
        'metadata': {'uid': 'uid-test-1'},
        'items': {'data': [{'price': {'id': 'price_pro_monthly'}}]},
    }


def _install_webhook_fakes(monkeypatch, *, retrieve_fn):
    writes = []
    fallbacks = []
    noop = lambda *a, **kw: None
    fake_users = SimpleNamespace(
        get_user_profile=lambda uid: {'uid': uid},
        get_existing_user_subscription=lambda uid: None,
        update_user_subscription=lambda uid, data, **kw: writes.append((uid, data)),
        set_stripe_customer_id=lambda uid, cid: writes.append(('customer', cid)),
        clear_stripe_renewal_state=noop,
        stripe_renewal_state=lambda uid: {},
    )
    fake_unlock = SimpleNamespace(
        unlock_all_conversations=lambda uid: writes.append(('unlock_conv', uid)),
        unlock_all_memories=lambda uid: writes.append(('unlock_mem', uid)),
        unlock_all_action_items=lambda uid: writes.append(('unlock_act', uid)),
    )

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve_fn)
    monkeypatch.setattr(payment.late_subscription_event, 'record_fallback', lambda **kw: fallbacks.append(kw))
    monkeypatch.setattr(payment, 'get_plan_type_from_price_id', lambda price_id: PlanType.unlimited_v2)
    monkeypatch.setattr(
        payment, 'get_plan_limits', lambda plan: {'daily_chat_message_limit': 100, 'daily_speech_hours_limit': 10}
    )
    monkeypatch.setattr(payment, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(payment, 'users_db', fake_users)
    monkeypatch.setattr(payment, 'conversations_db', fake_unlock)
    monkeypatch.setattr(payment, 'memories_db', fake_unlock)
    monkeypatch.setattr(payment, 'action_items_db', fake_unlock)
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', noop)
    monkeypatch.setattr(payment, 'clear_fair_use_on_upgrade', noop)
    monkeypatch.setattr(payment, 'funded_processing_enabled', lambda uid: False)
    return writes, fallbacks


def test_missing_subscription_counter_is_zero_initialized():
    for reason in ('resource_missing', 'missing_id'):
        assert _counter_value(reason) >= 0.0


@pytest.mark.parametrize('event_type', ['customer.subscription.created', 'customer.subscription.updated'])
@pytest.mark.parametrize('status', ['active', 'trialing'])
def test_resource_missing_refuses_paid_grant_and_increments_counter(monkeypatch, event_type, status):
    def _missing(sub_id):
        raise stripe.InvalidRequestError(
            f'No such subscription: {sub_id}', param='id', code='resource_missing', http_status=404
        )

    writes, fallbacks = _install_webhook_fakes(monkeypatch, retrieve_fn=_missing)
    before = _counter_value('resource_missing')
    event = {'id': 'evt_1', 'type': event_type, 'created': NOW, 'data': {'object': _paid_sub_obj(status=status)}}

    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success', 'message': 'Late subscription event ignored.'}
    assert writes == []
    assert fallbacks == []
    assert _counter_value('resource_missing') == before + 1


@pytest.mark.parametrize('bad_id', [None, '', '   ', 12345])
def test_missing_or_invalid_subscription_id_is_refused_without_stripe_read(monkeypatch, bad_id):
    called = []

    def _should_not_call(sub_id):
        called.append(sub_id)
        return SimpleNamespace(to_dict=lambda: _paid_sub_obj())

    monkeypatch.setattr(late_subscription_event.stripe.Subscription, 'retrieve', _should_not_call)
    before = _counter_value('missing_id')

    res = late_subscription_event.resolve_stale_paid_snapshot(_paid_sub_obj(sub_id=bad_id))

    assert res == {'id': bad_id if isinstance(bad_id, str) else '', 'status': 'resource_missing'}
    assert called == []
    assert _counter_value('missing_id') == before + 1


@pytest.mark.parametrize(
    'error',
    [
        stripe.APIConnectionError('connection timed out'),
        stripe.RateLimitError('rate limited'),
        stripe.APIError('stripe 503'),
        stripe.InvalidRequestError(
            'invalid expand parameter', param='expand', code='parameter_unknown', http_status=400
        ),
        stripe.InvalidRequestError('unexpected non-404 missing', param='id', code='resource_missing', http_status=400),
        TimeoutError('socket timeout'),
    ],
    ids=['connection', 'rate_limit', 'api_error', 'other_invalid_request', 'non_404_missing', 'timeout'],
)
def test_transient_or_non_404_stripe_errors_keep_fail_open_behavior(monkeypatch, error):
    def _raise(sub_id):
        raise error

    writes, fallbacks = _install_webhook_fakes(monkeypatch, retrieve_fn=_raise)
    before_missing = _counter_value('resource_missing')
    before_id = _counter_value('missing_id')
    event = {
        'id': 'evt_2',
        'type': 'customer.subscription.created',
        'created': NOW,
        'data': {'object': _paid_sub_obj(sub_id='sub_real_1')},
    }

    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success'}
    assert any(uid == 'uid-test-1' for uid, _ in writes)
    assert [f['reason'] for f in fallbacks] == ['unavailable']
    assert _counter_value('resource_missing') == before_missing
    assert _counter_value('missing_id') == before_id


@pytest.mark.parametrize('status', ['canceled', 'past_due', 'unpaid', 'incomplete'])
def test_non_live_statuses_bypass_guard_without_incrementing_missing_counter(monkeypatch, status):
    called = []
    monkeypatch.setattr(late_subscription_event.stripe.Subscription, 'retrieve', lambda sub_id: called.append(sub_id))
    before = _counter_value('resource_missing')

    assert late_subscription_event.resolve_stale_paid_snapshot(_paid_sub_obj(status=status)) is None
    assert called == []
    assert _counter_value('resource_missing') == before
