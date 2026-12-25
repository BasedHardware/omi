"""Unit tests for live Stripe verification of paid subscription webhook snapshots.

Covers ``resource_missing`` 404 refusals (including canceled paid-through-grace
snapshots), invalid/missing IDs, live owner/id mismatches, canceled snapshot
mismatches, and preservation of fail-open behavior on transient Stripe outages.
"""

import os

os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)
os.environ.setdefault('OPENAI_API_KEY', 'test-openai-key-not-real')
os.environ.setdefault('PINECONE_API_KEY', 'test-pinecone-key-not-real')

import asyncio
import time

import pytest
import stripe

import routers.payment as payment
from models.users import PlanType, Subscription, SubscriptionStatus
from utils import late_subscription_event

NOW = int(time.time())
DAY = 86400
FUTURE_END = NOW + 30 * DAY
YEAR_END = NOW + 360 * DAY
PAID_PRICE_ID = 'price_test_paid_monthly'


class _LiveSubObj:
    def __init__(self, payload: dict):
        self._payload = payload

    def to_dict(self) -> dict:
        return dict(self._payload)


class _FakeUsersDb:
    def __init__(self, state: dict, existing_sub=None):
        self._state = state
        self._existing_sub = existing_sub

    def get_user_profile(self, uid):
        return {'uid': uid, 'stripe_customer_id': 'cus_test_1'}

    def get_existing_user_subscription(self, uid):
        return self._existing_sub

    def get_existing_user_subscription_and_fields(self, uid, fields=()):
        return (
            self._existing_sub,
            {'stripe_customer_id': 'cus_test_1'},
        )

    def get_user_subscription(self, uid):
        return self._existing_sub or Subscription(plan=PlanType.basic, status=SubscriptionStatus.inactive)

    def stripe_renewal_state(self, uid):
        return {}

    def clear_stripe_renewal_state(self, uid, subscription_id=None):
        return None

    def set_stripe_customer_id(self, uid, customer_id):
        self._state['customers'].append((uid, customer_id))

    def update_user_subscription_and_customer_id(self, uid, sub_dict, customer_id):
        self._state['writes'].append((uid, sub_dict, customer_id))

    def update_user_stripe_customer_id(self, uid, customer_id):
        self._state['customers'].append((uid, customer_id))

    def update_user_subscription(self, uid, sub_dict):
        self._state['writes'].append((uid, sub_dict, None))


def _paid_sub_obj(
    sub_id='sub_missing_123',
    status='active',
    customer='cus_test_1',
    uid='uid_test_1',
    period_end=FUTURE_END,
    **extra,
):
    obj = {
        'id': sub_id,
        'status': status,
        'customer': customer,
        'metadata': {'uid': uid},
        'current_period_start': NOW - 60,
        'current_period_end': period_end,
        'cancel_at_period_end': False,
        'cancel_at': None,
        'items': {'data': [{'price': {'id': PAID_PRICE_ID}}]},
    }
    obj.update(extra)
    return obj


def _counter_value(reason: str) -> float:
    return late_subscription_event.MISSING_SUBSCRIPTION_IGNORED.labels(reason=reason)._value.get()


def _install_webhook_harness(monkeypatch, retrieve_fn, *, binding_guard=False, invoice_fn=None, existing_sub=None):
    state = {
        'writes': [],
        'customers': [],
        'unlocked': [],
        'fair_use_cleared': [],
        'fallbacks': [],
    }

    async def _no_deletion(uid, sub_id=None):
        return False

    monkeypatch.setattr(stripe.Subscription, 'retrieve', staticmethod(retrieve_fn))
    if invoice_fn is not None:
        monkeypatch.setattr(stripe.Invoice, 'retrieve', staticmethod(invoice_fn))
    monkeypatch.setattr(payment, 'get_plan_type_from_price_id', lambda price_id: PlanType.unlimited_v2)
    monkeypatch.setattr(payment, '_deletion_webhook_blocks_entitlement', _no_deletion)
    monkeypatch.setattr(payment, 'record_subscription_event', lambda **kw: None)
    monkeypatch.setattr(payment, 'observe_verified_event', lambda *a, **kw: None)
    monkeypatch.setattr(payment, 'clear_fair_use_on_upgrade', lambda uid: state['fair_use_cleared'].append(uid))
    monkeypatch.setattr(
        payment.conversations_db, 'unlock_all_conversations', lambda uid: state['unlocked'].append(('conv', uid))
    )
    monkeypatch.setattr(payment.memories_db, 'unlock_all_memories', lambda uid: state['unlocked'].append(('mem', uid)))
    monkeypatch.setattr(
        payment.action_items_db, 'unlock_all_action_items', lambda uid: state['unlocked'].append(('act', uid))
    )
    monkeypatch.setattr(payment, 'users_db', _FakeUsersDb(state, existing_sub=existing_sub))
    monkeypatch.setattr(payment, 'find_active_paid_subscription_for_user', lambda uid: None)
    monkeypatch.setattr(payment, 'stripe_binding_guard', lambda uid: binding_guard)
    monkeypatch.setattr(late_subscription_event, 'record_fallback', lambda **kw: state['fallbacks'].append(kw))
    return state


def _missing_404(sub_id):
    raise stripe.InvalidRequestError(
        f'No such subscription: {sub_id!r}',
        param='id',
        code='resource_missing',
        http_status=404,
    )


@pytest.mark.parametrize('event_type', ['customer.subscription.created', 'customer.subscription.updated'])
@pytest.mark.parametrize('status', ['active', 'trialing'])
def test_resource_missing_404_live_paid_event_is_ignored_without_grant(monkeypatch, event_type, status):
    before = _counter_value('resource_missing')
    state = _install_webhook_harness(monkeypatch, _missing_404)

    event = {'type': event_type, 'data': {'object': _paid_sub_obj(status=status)}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success', 'message': 'Late subscription event ignored.'}
    assert state['writes'] == []
    assert state['customers'] == []
    assert state['unlocked'] == []
    assert state['fair_use_cleared'] == []
    assert state['fallbacks'] == []
    assert _counter_value('resource_missing') == before + 1


@pytest.mark.parametrize('event_type', ['customer.subscription.updated', 'customer.subscription.deleted'])
@pytest.mark.parametrize('binding_guard', [False, True], ids=['binding_guard_off', 'binding_guard_on'])
@pytest.mark.parametrize(
    'shape_fields',
    [
        {'trial_end': FUTURE_END, 'latest_invoice': {'id': 'in_1', 'status': 'paid', 'total': 0, 'amount_paid': 0}},
        {'latest_invoice': {'id': 'in_2', 'status': 'paid', 'total': 1999, 'amount_paid': 1999}},
        {
            'discount': {
                'id': 'di_1',
                'coupon': {'id': 'omi_shopify_pro_year_20261102', 'duration': 'repeating', 'percent_off': 100.0},
                'start': NOW - DAY,
                'end': YEAR_END,
            },
            'latest_invoice': {'id': 'in_3', 'status': 'paid', 'total': 0, 'amount_paid': 0},
        },
    ],
    ids=['inline_trial_invoice', 'inline_paid_invoice', 'inline_shop_coupon'],
)
def test_resource_missing_404_canceled_grace_event_is_ignored(monkeypatch, event_type, binding_guard, shape_fields):
    before = _counter_value('resource_missing')
    state = _install_webhook_harness(
        monkeypatch,
        _missing_404,
        binding_guard=binding_guard,
        invoice_fn=lambda inv_id, **kw: _missing_404(inv_id),
    )

    sub = _paid_sub_obj(status='canceled', ended_at=NOW - 10, canceled_at=NOW - 10, **shape_fields)
    event = {'type': event_type, 'data': {'object': sub}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success', 'message': 'Late subscription event ignored.'}
    assert state['writes'] == []
    assert state['customers'] == []
    assert state['unlocked'] == []
    assert state['fair_use_cleared'] == []
    assert _counter_value('resource_missing') == before + 1


def test_real_canceled_subscription_keeps_paid_through_grace(monkeypatch):
    sub = _paid_sub_obj(
        sub_id='sub_real_canceled',
        status='canceled',
        ended_at=NOW - 10,
        canceled_at=NOW - 10,
        latest_invoice='in_paid_real',
    )
    live_inv = {'id': 'in_paid_real', 'status': 'paid', 'total': 1999, 'amount_paid': 1999, 'charge': None}
    state = _install_webhook_harness(
        monkeypatch,
        lambda sid: _LiveSubObj(sub),
        invoice_fn=lambda inv_id, **kw: live_inv,
        existing_sub=Subscription(
            plan=PlanType.unlimited_v2,
            status=SubscriptionStatus.active,
            stripe_subscription_id='sub_real_canceled',
            current_period_end=FUTURE_END,
        ),
    )

    event = {'type': 'customer.subscription.deleted', 'data': {'object': sub}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success'}
    assert len(state['writes']) == 1
    assert state['writes'][0][1]['plan'] == PlanType.unlimited_v2.value


@pytest.mark.parametrize(
    'live_overrides',
    [
        {'current_period_end': NOW - 5},
        {'latest_invoice': 'in_real_zero_trial'},
        {'discount': None, 'discounts': []},
    ],
    ids=['period_end_mismatch', 'inline_invoice_mismatch', 'discount_mismatch'],
)
def test_canceled_snapshot_disagreeing_with_live_canceled_sub_is_refused(monkeypatch, live_overrides):
    before = _counter_value('canceled_mismatch')
    shop_disc = {
        'id': 'di_1',
        'coupon': {'id': 'omi_shopify_pro_year_20261102', 'duration': 'repeating', 'percent_off': 100.0},
        'start': NOW - DAY,
        'end': YEAR_END,
    }
    incoming = _paid_sub_obj(
        sub_id='sub_real_canceled_2',
        status='canceled',
        ended_at=NOW - 10,
        canceled_at=NOW - 10,
        discount=shop_disc,
        latest_invoice={'id': 'in_fake', 'status': 'paid', 'total': 1999, 'amount_paid': 1999},
    )
    live = {**incoming, **live_overrides}
    state = _install_webhook_harness(monkeypatch, lambda sid: _LiveSubObj(live))

    event = {'type': 'customer.subscription.deleted', 'data': {'object': incoming}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success', 'message': 'Late subscription event ignored.'}
    assert state['writes'] == []
    assert state['unlocked'] == []
    assert state['fair_use_cleared'] == []
    assert _counter_value('canceled_mismatch') == before + 1


@pytest.mark.parametrize(
    ('event_overrides', 'live_overrides'),
    [
        ({'customer': 'cus_test_1'}, {'customer': 'cus_other'}),
        ({'customer': None}, {'customer': 'cus_real_owner'}),
        ({'id': 'sub_expected'}, {'id': 'sub_different'}),
    ],
    ids=['customer_mismatch', 'event_customer_missing', 'id_mismatch'],
)
def test_owner_mismatch_is_refused_without_grant(monkeypatch, event_overrides, live_overrides):
    before = _counter_value('owner_mismatch')
    incoming = _paid_sub_obj(**event_overrides)
    live = _paid_sub_obj(**live_overrides)
    state = _install_webhook_harness(monkeypatch, lambda sid: _LiveSubObj(live))

    event = {'type': 'customer.subscription.updated', 'data': {'object': incoming}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success', 'message': 'Late subscription event ignored.'}
    assert state['writes'] == []
    assert state['customers'] == []
    assert state['unlocked'] == []
    assert state['fair_use_cleared'] == []
    assert _counter_value('owner_mismatch') == before + 1


@pytest.mark.parametrize('bad_id', [None, '', '   '])
def test_missing_or_blank_subscription_id_is_refused_through_webhook(monkeypatch, bad_id):
    before = _counter_value('missing_id')
    called = []
    state = _install_webhook_harness(monkeypatch, lambda sid: called.append(sid))

    event = {'type': 'customer.subscription.updated', 'data': {'object': _paid_sub_obj(sub_id=bad_id)}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success', 'message': 'Late subscription event ignored.'}
    assert called == []
    assert state['writes'] == []
    assert state['unlocked'] == []
    assert state['fair_use_cleared'] == []
    assert _counter_value('missing_id') == before + 1


def test_guard_disabled_preserves_opt_out_on_404(monkeypatch):
    monkeypatch.setenv(late_subscription_event.GUARD, 'false')
    state = _install_webhook_harness(monkeypatch, _missing_404)

    event = {'type': 'customer.subscription.created', 'data': {'object': _paid_sub_obj()}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success'}
    assert len(state['writes']) == 1


@pytest.mark.parametrize(
    'error',
    [
        stripe.APIConnectionError('connection reset'),
        stripe.RateLimitError('rate limited', http_status=429),
        stripe.APIError('stripe 500', http_status=500),
        stripe.InvalidRequestError('invalid request', param='id', code='invalid_request', http_status=400),
        TimeoutError('socket timeout'),
    ],
)
def test_transient_or_non_404_stripe_errors_keep_fail_open_behavior(monkeypatch, error):
    before_missing = _counter_value('resource_missing')

    def _boom(sub_id):
        raise error

    state = _install_webhook_harness(monkeypatch, _boom)

    event = {'type': 'customer.subscription.created', 'data': {'object': _paid_sub_obj()}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success'}
    assert len(state['writes']) == 1
    assert state['writes'][0][1]['plan'] == PlanType.unlimited_v2.value
    assert len(state['fallbacks']) == 1
    assert state['fallbacks'][0]['reason'] == 'unavailable'
    assert _counter_value('resource_missing') == before_missing


@pytest.mark.parametrize('status', ['incomplete', 'incomplete_expired', 'unpaid', 'paused'])
def test_non_guarded_statuses_bypass_guard_without_calling_stripe(monkeypatch, status):
    called = []
    monkeypatch.setattr(stripe.Subscription, 'retrieve', staticmethod(lambda sid: called.append(sid)))

    assert late_subscription_event.resolve_stale_paid_snapshot(_paid_sub_obj(status=status)) is None
    assert called == []
