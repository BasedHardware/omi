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

from fastapi import HTTPException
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
    ('event_overrides', 'live_overrides'),
    [
        # 1. trial_end pushed out with a real $0 invoice (live trial already ended)
        (
            {'trial_end': YEAR_END, 'latest_invoice': 'in_zero'},
            {'trial_end': NOW - 60, 'latest_invoice': 'in_zero'},
        ),
        # 2. trial_end added where live has none
        (
            {'trial_end': YEAR_END, 'latest_invoice': 'in_zero'},
            {'trial_end': None, 'latest_invoice': 'in_zero'},
        ),
        # 3. Same discount ID, later end than live
        (
            {
                'discount': {
                    'id': 'di_1',
                    'coupon': {'id': 'omi_shopify_pro_year_20261102', 'duration': 'repeating', 'percent_off': 100.0},
                    'start': NOW - 2 * DAY,
                    'end': YEAR_END,
                },
                'latest_invoice': 'in_zero',
            },
            {
                'discount': {
                    'id': 'di_1',
                    'coupon': {'id': 'omi_shopify_pro_year_20261102', 'duration': 'repeating', 'percent_off': 100.0},
                    'start': NOW - 2 * DAY,
                    'end': NOW - 10,
                },
                'latest_invoice': 'in_zero',
            },
        ),
        # 4. Same discount ID, coupon swapped for shop-year coupon
        (
            {
                'discount': {
                    'id': 'di_1',
                    'coupon': {'id': 'omi_shopify_pro_year_20261102', 'duration': 'repeating', 'percent_off': 100.0},
                    'start': NOW - DAY,
                    'end': YEAR_END,
                },
                'latest_invoice': 'in_zero',
            },
            {
                'discount': {
                    'id': 'di_1',
                    'coupon': {'id': 'creator_three_months', 'duration': 'repeating', 'percent_off': 100.0},
                    'start': NOW - DAY,
                    'end': YEAR_END,
                },
                'latest_invoice': 'in_zero',
            },
        ),
        # 5. Real discount plus an extra shop-year discount
        (
            {
                'discounts': [
                    {
                        'id': 'di_real',
                        'coupon': {'id': 'creator_three_months', 'duration': 'repeating', 'percent_off': 100.0},
                        'start': NOW - DAY,
                        'end': FUTURE_END,
                    },
                    {
                        'id': 'di_extra',
                        'coupon': {
                            'id': 'omi_shopify_pro_year_20261102',
                            'duration': 'repeating',
                            'percent_off': 100.0,
                        },
                        'start': NOW - DAY,
                        'end': YEAR_END,
                    },
                ],
                'latest_invoice': 'in_zero',
            },
            {
                'discounts': [
                    {
                        'id': 'di_real',
                        'coupon': {'id': 'creator_three_months', 'duration': 'repeating', 'percent_off': 100.0},
                        'start': NOW - DAY,
                        'end': FUTURE_END,
                    }
                ],
                'latest_invoice': 'in_zero',
            },
        ),
        # 6. Real discount plus an extra shop-term coupon (once)
        (
            {
                'discounts': [
                    {
                        'id': 'di_real',
                        'coupon': {'id': 'creator_three_months', 'duration': 'repeating', 'percent_off': 100.0},
                        'start': NOW - DAY,
                        'end': FUTURE_END,
                    },
                    {
                        'id': 'di_shop',
                        'coupon': {'id': 'PchpQw20', 'duration': 'once', 'percent_off': 100.0},
                        'start': NOW - DAY,
                        'end': None,
                    },
                ],
                'latest_invoice': 'in_zero',
            },
            {
                'discounts': [
                    {
                        'id': 'di_real',
                        'coupon': {'id': 'creator_three_months', 'duration': 'repeating', 'percent_off': 100.0},
                        'start': NOW - DAY,
                        'end': FUTURE_END,
                    }
                ],
                'latest_invoice': 'in_zero',
            },
        ),
        # 7. Event names a paid invoice, live has no invoice
        (
            {'latest_invoice': 'in_paid'},
            {'latest_invoice': None},
        ),
        # 8. prepaid_code_redemption marker dropped from event while present on live
        (
            {'metadata': {'uid': 'uid_test_1'}, 'latest_invoice': 'in_paid'},
            {'metadata': {'uid': 'uid_test_1', 'prepaid_code_redemption': '1'}, 'latest_invoice': 'in_paid'},
        ),
        # 9. Real canceled sub with short grace, event inflates period_end / adds shop coupon
        (
            {
                'current_period_end': YEAR_END,
                'discount': {
                    'id': 'di_extra',
                    'coupon': {'id': 'omi_shopify_pro_year_20261102', 'duration': 'repeating', 'percent_off': 100.0},
                    'start': NOW - DAY,
                    'end': YEAR_END,
                },
                'latest_invoice': 'in_paid',
            },
            {'current_period_end': FUTURE_END, 'discount': None, 'latest_invoice': 'in_paid'},
        ),
        # 10. Shop term discount start moved later on running term
        (
            {
                'start_date': NOW - 3 * DAY,
                'discount': {
                    'id': 'di_term',
                    'coupon': {'id': '7Yu36kA7', 'percent_off': 100.0, 'duration': 'once'},
                    'start': NOW - DAY,
                    'end': None,
                },
                'latest_invoice': 'in_zero',
            },
            {
                'start_date': NOW - 3 * DAY,
                'discount': {
                    'id': 'di_term',
                    'coupon': {'id': '7Yu36kA7', 'percent_off': 100.0, 'duration': 'once'},
                    'start': NOW - 300 * DAY,
                    'end': None,
                },
                'latest_invoice': 'in_zero',
            },
        ),
        # 11. Expired 12-month shop term start moved later
        (
            {
                'start_date': NOW - 400 * DAY,
                'discount': {
                    'id': 'di_term',
                    'coupon': {'id': '7Yu36kA7', 'percent_off': 100.0, 'duration': 'once'},
                    'start': NOW - DAY,
                    'end': None,
                },
                'latest_invoice': 'in_open',
            },
            {
                'start_date': NOW - 400 * DAY,
                'discount': {
                    'id': 'di_term',
                    'coupon': {'id': '7Yu36kA7', 'percent_off': 100.0, 'duration': 'once'},
                    'start': NOW - 400 * DAY,
                    'end': None,
                },
                'latest_invoice': 'in_open',
            },
        ),
        # 12. 100%-off discount dropped during a $0 trial
        (
            {'trial_end': NOW + 5 * DAY, 'latest_invoice': 'in_zero'},
            {
                'trial_end': NOW + 5 * DAY,
                'discount': {
                    'id': 'di_creator',
                    'coupon': {'id': 'creator', 'percent_off': 100.0, 'duration': 'once'},
                    'start': NOW - DAY,
                    'end': None,
                },
                'latest_invoice': 'in_zero',
            },
        ),
        # 13. percent_off lowered from 100 to 50 during a $0 trial
        (
            {
                'trial_end': NOW + 5 * DAY,
                'discount': {
                    'id': 'di_creator',
                    'coupon': {'id': 'creator', 'percent_off': 50.0, 'duration': 'once'},
                    'start': NOW - DAY,
                    'end': None,
                },
                'latest_invoice': 'in_zero',
            },
            {
                'trial_end': NOW + 5 * DAY,
                'discount': {
                    'id': 'di_creator',
                    'coupon': {'id': 'creator', 'percent_off': 100.0, 'duration': 'once'},
                    'start': NOW - DAY,
                    'end': None,
                },
                'latest_invoice': 'in_zero',
            },
        ),
        # 14. current_period_start moved later to hide prorated refund
        (
            {'current_period_start': NOW - 60, 'latest_invoice': 'in_prorated'},
            {'current_period_start': NOW - 30 * DAY, 'latest_invoice': 'in_prorated'},
        ),
        # 15. Coupon given as string with source.coupon naming live coupon
        (
            {
                'discount': {
                    'coupon': '7Yu36kA7',
                    'source': {'coupon': 'creator'},
                    'start': NOW - DAY,
                    'end': None,
                },
                'latest_invoice': 'in_zero',
            },
            {
                'discount': {
                    'id': 'di_creator',
                    'coupon': {'id': 'creator', 'percent_off': 100.0, 'duration': 'once'},
                    'start': NOW - DAY,
                    'end': None,
                },
                'latest_invoice': 'in_zero',
            },
        ),
        # 16. Shop coupon placed in lines.data[].discounts on subscription
        (
            {
                'lines': {
                    'data': [
                        {
                            'discounts': [
                                {
                                    'id': 'di_line',
                                    'coupon': {'id': '7Yu36kA7', 'percent_off': 100.0, 'duration': 'once'},
                                    'start': NOW - DAY,
                                    'end': None,
                                }
                            ]
                        }
                    ]
                },
                'latest_invoice': 'in_zero',
            },
            {'latest_invoice': 'in_zero'},
        ),
        # 17. Inline forged latest_invoice dict against $0 live invoice
        (
            {
                'latest_invoice': {
                    'id': 'in_zero',
                    'status': 'paid',
                    'total': 1999,
                    'amount_paid': 1999,
                    'charge': None,
                }
            },
            {'latest_invoice': 'in_zero'},
        ),
    ],
    ids=[
        'trial_end_pushed_out',
        'trial_end_added',
        'discount_end_extended',
        'discount_coupon_swapped',
        'extra_shop_year_discount',
        'extra_shop_term_coupon',
        'invoice_absent_on_live',
        'prepaid_marker_dropped',
        'short_grace_inflated',
        'discount_start_moved_running_term',
        'discount_start_moved_expired_term',
        'full_discount_dropped_trial',
        'percent_off_lowered_trial',
        'period_start_moved_prorated_refund',
        'coupon_string_plus_source',
        'lines_discount_injected',
        'inline_forged_invoice_dict',
    ],
)
def test_altered_canceled_snapshot_against_live_canceled_sub_is_refused(monkeypatch, event_overrides, live_overrides):
    before = _counter_value('canceled_mismatch')
    invoices = {
        'in_zero': {'id': 'in_zero', 'status': 'paid', 'total': 0, 'amount_paid': 0, 'charge': None},
        'in_paid': {'id': 'in_paid', 'status': 'paid', 'total': 1999, 'amount_paid': 1999, 'charge': None},
        'in_open': {'id': 'in_open', 'status': 'open', 'total': 1999, 'amount_paid': 0, 'charge': None},
        'in_prorated': {
            'id': 'in_prorated',
            'status': 'paid',
            'total': 3000,
            'amount_paid': 3000,
            'charge': {'amount_refunded': 1500},
        },
    }
    base = _paid_sub_obj(
        sub_id='sub_real_canceled_2',
        status='canceled',
        ended_at=NOW - 10,
        canceled_at=NOW - 10,
        start_date=NOW - 10 * DAY,
    )
    incoming = {**base, **event_overrides}
    live = {**base, **live_overrides}
    state = _install_webhook_harness(
        monkeypatch,
        lambda sid, **kw: _LiveSubObj(live),
        invoice_fn=lambda inv_id, **kw: invoices[inv_id],
    )

    event = {'type': 'customer.subscription.deleted', 'data': {'object': incoming}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success'}
    assert _counter_value('canceled_mismatch') == before + 1
    assert len(state['writes']) == 1
    written = state['writes'][0][1]
    # Live canceled state is projected: never grants the inflated event grace.
    # For live subs with no grace, projects Basic; for live subs with real shorter grace
    # (short_grace_inflated, discount_start_moved_running_term), caps end at Stripe's live grace.
    if written['plan'] == PlanType.basic.value:
        assert written['status'] == SubscriptionStatus.active.value
        assert state['unlocked'] == []
        assert state['fair_use_cleared'] == []
    else:
        live_kept = payment.cancel_grace_reads.grace_end(live, NOW)
        event_kept = payment.cancel_grace_reads.grace_end(incoming, NOW)
        assert live_kept is not None and event_kept is not None
        assert written['plan'] == PlanType.unlimited_v2.value
        assert written['current_period_end'] == live_kept
        assert written['current_period_end'] < event_kept


def test_canceled_annual_plan_with_live_mismatch_ends_paid_access(monkeypatch):
    """A canceled annual plan whose live Stripe state no longer qualifies for grace downgrades to Basic."""
    before = _counter_value('canceled_mismatch')
    annual_end = NOW + 365 * DAY
    invoices = {
        'in_refunded_annual': {
            'id': 'in_refunded_annual',
            'status': 'paid',
            'total': 19999,
            'amount_paid': 19999,
            'charge': {'amount_refunded': 19999},
        }
    }
    incoming = _paid_sub_obj(
        sub_id='sub_annual_1',
        status='canceled',
        period_end=annual_end,
        ended_at=NOW - 10,
        canceled_at=NOW - 10,
        latest_invoice={
            'id': 'in_refunded_annual',
            'status': 'paid',
            'total': 19999,
            'amount_paid': 19999,
            'charge': None,
        },
    )
    live = _paid_sub_obj(
        sub_id='sub_annual_1',
        status='canceled',
        period_end=annual_end,
        ended_at=NOW - 10,
        canceled_at=NOW - 10,
        latest_invoice='in_refunded_annual',
    )
    existing = Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id='sub_annual_1',
        current_period_end=annual_end,
    )
    state = _install_webhook_harness(
        monkeypatch,
        lambda sid, **kw: _LiveSubObj(live),
        invoice_fn=lambda inv_id, **kw: invoices[inv_id],
        existing_sub=existing,
    )

    event = {'type': 'customer.subscription.deleted', 'data': {'object': incoming}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success'}
    assert _counter_value('canceled_mismatch') == before + 1
    assert len(state['writes']) == 1
    assert state['writes'][0][1]['plan'] == PlanType.basic.value
    assert state['writes'][0][1]['status'] == SubscriptionStatus.active.value
    assert state['unlocked'] == []
    assert state['fair_use_cleared'] == []


@pytest.mark.parametrize('binding_guard', [False, True], ids=['binding_guard_off', 'binding_guard_on'])
def test_late_canceled_event_of_old_sub_does_not_end_new_active_sub(monkeypatch, binding_guard):
    """Projecting live canceled state for an old subscription never downgrades a newer active subscription."""
    before = _counter_value('canceled_mismatch')
    annual_end = NOW + 365 * DAY
    invoices = {
        'in_old_zero': {'id': 'in_old_zero', 'status': 'paid', 'total': 0, 'amount_paid': 0, 'charge': None},
    }
    incoming = _paid_sub_obj(
        sub_id='sub_old_1',
        status='canceled',
        period_end=annual_end,
        ended_at=NOW - 10,
        canceled_at=NOW - 10,
        trial_end=annual_end,
        latest_invoice='in_old_zero',
    )
    live = _paid_sub_obj(
        sub_id='sub_old_1',
        status='canceled',
        period_end=annual_end,
        ended_at=NOW - 10,
        canceled_at=NOW - 10,
        trial_end=NOW - 60,
        latest_invoice='in_old_zero',
    )
    existing_new = Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id='sub_new_2',
        current_period_end=annual_end,
    )
    state = _install_webhook_harness(
        monkeypatch,
        lambda sid, **kw: _LiveSubObj(live),
        binding_guard=binding_guard,
        invoice_fn=lambda inv_id, **kw: invoices[inv_id],
        existing_sub=existing_new,
    )

    event = {'type': 'customer.subscription.deleted', 'data': {'object': incoming}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success'}
    assert _counter_value('canceled_mismatch') == before + 1
    assert state['writes'] == []
    assert state['unlocked'] == []
    assert state['fair_use_cleared'] == []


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
def test_canceled_event_with_unreadable_stripe_returns_503_without_change(monkeypatch, error):
    """When Stripe is unreadable for a canceled paid-through snapshot, return 503 and leave Firestore unchanged."""

    def _boom(sub_id, **kw):
        raise error

    existing = Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id='sub_annual_unreadable',
        current_period_end=YEAR_END,
    )
    state = _install_webhook_harness(monkeypatch, _boom, existing_sub=existing)
    incoming = _paid_sub_obj(
        sub_id='sub_annual_unreadable',
        status='canceled',
        period_end=YEAR_END,
        ended_at=NOW - 10,
        canceled_at=NOW - 10,
        latest_invoice={'id': 'in_inline', 'status': 'paid', 'total': 19999, 'amount_paid': 19999, 'charge': None},
    )

    event = {'type': 'customer.subscription.deleted', 'data': {'object': incoming}}
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(payment._handle_stripe_event(event))

    assert exc_info.value.status_code == 503
    assert state['writes'] == []
    assert state['customers'] == []
    assert state['unlocked'] == []
    assert state['fair_use_cleared'] == []


def test_real_canceled_sub_with_credit_latest_invoice_keeps_grace(monkeypatch):
    invoices = {
        'in_paid': {'id': 'in_paid', 'status': 'paid', 'total': 1999, 'amount_paid': 1999, 'charge': None},
        'in_credit': {
            'id': 'in_credit',
            'status': 'paid',
            'total': -900,
            'amount_paid': 0,
            'charge': None,
            'billing_reason': 'subscription_update',
        },
    }
    base = _paid_sub_obj(
        sub_id='sub_real_canceled_credit',
        status='canceled',
        ended_at=NOW - 10,
        canceled_at=NOW - 10,
        start_date=NOW - 10 * DAY,
    )
    incoming = {**base, 'latest_invoice': 'in_paid'}
    live = {**base, 'latest_invoice': 'in_credit'}
    existing = Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id='sub_real_canceled_credit',
        current_period_end=FUTURE_END,
    )
    state = _install_webhook_harness(
        monkeypatch,
        lambda sid, **kw: _LiveSubObj(live),
        invoice_fn=lambda inv_id, **kw: invoices[inv_id],
        existing_sub=existing,
    )

    event = {'type': 'customer.subscription.deleted', 'data': {'object': incoming}}
    result = asyncio.run(payment._handle_stripe_event(event))

    assert result == {'status': 'success'}
    assert len(state['writes']) == 1
    assert state['writes'][0][1]['plan'] == PlanType.unlimited_v2.value


def test_non_string_subscription_id_is_refused_by_resolver(monkeypatch):
    before = _counter_value('missing_id')
    called = []
    _install_webhook_harness(monkeypatch, lambda sid: called.append(sid))

    res = late_subscription_event.resolve_stale_paid_snapshot(_paid_sub_obj(sub_id=12345))

    assert res == {'id': '', 'refusal_reason': 'missing_id'}
    assert called == []
    assert _counter_value('missing_id') == before + 1


@pytest.mark.parametrize(
    ('event_overrides', 'live_overrides'),
    [
        ({'customer': 'cus_test_1'}, {'customer': 'cus_other'}),
        ({'customer': None}, {'customer': 'cus_real_owner'}),
        ({'id': 'sub_expected'}, {'id': 'sub_different'}),
        ({'metadata': {'uid': 'uid_other'}}, {'metadata': {'uid': 'uid_real_owner'}}),
        (
            {'status': 'canceled', 'latest_invoice': 'in_paid', 'metadata': {'uid': 'uid_other'}},
            {'status': 'canceled', 'latest_invoice': 'in_paid', 'metadata': {'uid': 'uid_real_owner'}},
        ),
    ],
    ids=['customer_mismatch', 'event_customer_missing', 'id_mismatch', 'uid_mismatch_active', 'uid_mismatch_canceled'],
)
def test_owner_mismatch_is_refused_without_grant(monkeypatch, event_overrides, live_overrides):
    before = _counter_value('owner_mismatch')
    incoming = _paid_sub_obj(**event_overrides)
    live = _paid_sub_obj(**live_overrides)
    invoices = {'in_paid': {'id': 'in_paid', 'status': 'paid', 'total': 1999, 'amount_paid': 1999, 'charge': None}}
    state = _install_webhook_harness(
        monkeypatch,
        lambda sid, **kw: _LiveSubObj(live),
        invoice_fn=lambda inv_id, **kw: invoices[inv_id],
    )

    event_type = (
        'customer.subscription.deleted' if incoming.get('status') == 'canceled' else 'customer.subscription.updated'
    )
    event = {'type': event_type, 'data': {'object': incoming}}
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
    _install_webhook_harness(monkeypatch, lambda sid: called.append(sid))

    assert late_subscription_event.resolve_stale_paid_snapshot(_paid_sub_obj(status=status)) is None
    assert called == []
