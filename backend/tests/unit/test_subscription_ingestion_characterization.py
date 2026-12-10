"""Golden behavior of payment.py at origin/main e52113704226, before extraction.

These assertions intentionally preserve uncomfortable behavior (trialing grants
paid access, past_due loses it). Changing those is a separate product/bug-fix
review, not a refactor. Old same-subscription events still overwrite newer ones
unless Stripe's live state proves the event late (#27851, tests below).
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import stripe
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from database.legal_holds import DestructiveOperationInProgress
from models.users import PlanLimits, PlanType, Subscription, SubscriptionStatus
from routers import payment
from utils import subscription as subscription_utils
from utils.observability import billing_webhook

STATUSES = ('active', 'trialing', 'past_due', 'unpaid', 'canceled', 'incomplete', 'incomplete_expired', 'paused')
EVENTS = ('customer.subscription.created', 'customer.subscription.updated', 'customer.subscription.deleted')
PAID_PLANS = (PlanType.plus, PlanType.unlimited_v2, PlanType.unlimited, PlanType.operator, PlanType.architect)
NOW = 1_900_000_000


class Request:
    async def body(self):
        return b'fixture'


@pytest.fixture
def lane(monkeypatch):
    state = SimpleNamespace(
        event=None,
        current=None,
        replacement=None,
        calls=[],
        error=None,
        owner=True,
        stripe_obj=None,
        deletion_blocked=False,
        invoices=[],
    )

    async def run_blocking(executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def effect(name):
        return lambda *args, **kwargs: state.calls.append((name, args))

    def write(uid, payload, *, expected_stripe_grace=None):
        if state.error:
            raise state.error
        if expected_stripe_grace is not None:
            assert state.current == expected_stripe_grace
        state.calls.append(('write', (uid, payload)))
        state.current = Subscription.model_validate(payload)
        return 'applied' if expected_stripe_grace is not None else None

    async def telemetry(*args, **kwargs):
        state.calls.append(('telemetry', ()))

    async def notify(uid):
        state.calls.append(('notification', (uid,)))

    monkeypatch.setattr(payment, 'run_blocking', run_blocking)
    monkeypatch.setattr(payment.time, 'time', lambda: NOW)
    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda *args: state.event)
    monkeypatch.setattr(payment, 'record_subscription_event', lambda **kwargs: None)
    monkeypatch.setattr(payment, 'account_deletion_blocks_user_work', lambda _uid: state.deletion_blocked)
    monkeypatch.setattr(payment, 'get_plan_type_from_price_id', lambda price: PlanType(price.removeprefix('price_')))
    monkeypatch.setattr(payment, 'get_plan_limits', lambda plan: PlanLimits(transcription_seconds=123))
    monkeypatch.setattr(payment, 'get_basic_plan_limits', lambda: PlanLimits(transcription_seconds=7))
    monkeypatch.setattr(payment.users_db, 'get_user_profile', lambda uid: {'uid': uid} if state.owner else None)
    monkeypatch.setattr(payment.users_db, 'get_existing_user_subscription', lambda uid: state.current)
    monkeypatch.setattr(payment.users_db, 'get_user_valid_subscription', lambda uid: state.current)
    monkeypatch.setattr(payment.users_db, 'get_user_subscription', lambda uid: state.current)
    monkeypatch.setattr(payment.users_db, 'update_user_subscription', write)
    monkeypatch.setattr(payment.users_db, 'clear_stripe_renewal_state', lambda uid, subscription_id: False)
    monkeypatch.setattr(payment.users_db, 'set_stripe_customer_id', effect('customer'))
    monkeypatch.setattr(payment, 'find_active_paid_subscription_for_user', lambda uid, **kwargs: state.replacement)
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', effect('credits'))
    monkeypatch.setattr(payment, 'clear_fair_use_on_upgrade', effect('fair_use'))
    for module, method, name in (
        (payment.conversations_db, 'unlock_all_conversations', 'conversations'),
        (payment.memories_db, 'unlock_all_memories', 'memories'),
        (payment.action_items_db, 'unlock_all_action_items', 'actions'),
    ):
        monkeypatch.setattr(module, method, effect(name))
    monkeypatch.setattr(billing_webhook, 'schedule_billing_webhook_events', telemetry)
    monkeypatch.setattr(payment, 'send_subscription_paid_personalized_notification', notify)
    monkeypatch.setattr(
        payment.stripe.Subscription,
        'retrieve',
        lambda *args: stripe.Subscription.construct_from(state.stripe_obj, 'fixture'),
    )
    # Paid invoices of the fixture subscription, each with its charge as Stripe expands it (#26365).
    monkeypatch.setattr(payment.stripe.Invoice, 'list', lambda **kwargs: SimpleNamespace(data=state.invoices))
    monkeypatch.setattr(payment.stripe.Subscription, 'modify', effect('stripe_metadata'))
    monkeypatch.setattr(payment.stripe.Subscription, 'cancel', effect('stripe_cancel'))
    monkeypatch.setattr(payment.stripe_utils, 'cancel_subscription_for_account_deletion', effect('deletion_cancel'))
    return state


def event(kind, status, plan=PlanType.plus, sub_id='sub-current', created=NOW):
    return {
        'id': 'evt-fixture',
        'type': kind,
        'created': created,
        'data': {
            'object': {
                'id': sub_id,
                'status': status,
                'customer': 'cus-fixture',
                'metadata': {'uid': 'fixture-user'},
                'items': {'data': [{'price': {'id': f'price_{plan.value}', 'currency': 'jpy', 'unit_amount': 4800}}]},
                'current_period_start': NOW - 100,
                'current_period_end': NOW + 100,
                'cancel_at_period_end': True,
                'latest_invoice': {'id': 'in-fixture', 'status': 'paid'},
            }
        },
    }


def run(lane):
    return asyncio.run(payment.stripe_webhook(Request(), 'fixture-signature'))


def wire(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


@pytest.mark.parametrize('kind', EVENTS)
@pytest.mark.parametrize('status', STATUSES)
@pytest.mark.parametrize('plan', PAID_PLANS)
def test_every_lifecycle_status_and_paid_plan_preserves_bytes_and_effect_order(lane, kind, status, plan):
    lane.event = event(kind, status, plan)
    assert run(lane) == {'status': 'success'}
    paid = status in ('active', 'trialing')
    # Portal "cancel immediately" fires canceled while the period is still live;
    # the paid-through grace (FC-early-terminal-strips-paid-period) keeps the paid
    # plan until period end instead of downgrading to Basic on the spot.
    keeps_paid = paid or status == 'canceled'
    expected = Subscription(
        plan=plan if keeps_paid else PlanType.basic,
        status=SubscriptionStatus.active,
        stripe_subscription_id='sub-current',
        current_period_start=NOW - 100,
        current_period_end=NOW + 100,
        cancel_at_period_end=keeps_paid,
        limits=PlanLimits(transcription_seconds=123 if keeps_paid else 7),
    )
    # Includes every model field and default, especially current_price_id=None.
    assert wire(lane.current.model_dump()) == wire(expected.model_dump())
    assert [name for name, _ in lane.calls] == (
        ['customer', 'conversations', 'memories', 'actions', 'write', 'telemetry', 'credits', 'fair_use']
        if keeps_paid
        else ['write', 'telemetry', 'credits']
    )


@pytest.mark.parametrize('kind', EVENTS)
@pytest.mark.parametrize('period_end', [None, 0, NOW - 1, NOW, NOW + 1])
def test_stale_different_subscription_only_shielded_by_valid_stored_paid_period(lane, kind, period_end):
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-new', current_period_end=period_end)
    before = lane.current.model_dump_json()
    lane.event = event(kind, 'canceled', sub_id='sub-old')
    assert run(lane) == {'status': 'success'}
    if period_end and period_end >= NOW:
        assert lane.current.model_dump_json() == before
        assert lane.calls == []
    else:
        assert lane.current.plan == PlanType.basic


def test_adoption_preserves_replacement_bytes_and_does_not_copy_stale_customer(lane):
    lane.replacement = Subscription(
        plan=PlanType.operator, stripe_subscription_id='sub-new', current_price_id='price-old'
    )
    lane.event = event(EVENTS[2], 'canceled', sub_id='sub-old')
    assert run(lane) == {'status': 'success'}
    assert lane.current.model_dump_json() == lane.replacement.model_dump_json()
    assert [name for name, _ in lane.calls] == [
        'conversations',
        'memories',
        'actions',
        'write',
        'credits',
        'fair_use',
    ]


def test_out_of_order_same_subscription_is_currently_last_delivery_wins(lane):
    lane.event = event(EVENTS[1], 'active', created=NOW)
    run(lane)
    assert lane.current.plan == PlanType.plus
    lane.event = event(EVENTS[0], 'incomplete', created=NOW - 50)
    run(lane)
    assert lane.current.plan == PlanType.basic


def _live_paid(sub_id='sub-current'):
    return Subscription(
        plan=PlanType.plus,
        stripe_subscription_id=sub_id,
        current_price_id='price_plus',
        current_period_end=NOW + 100,
        limits=PlanLimits(transcription_seconds=123),
    )


@pytest.mark.parametrize('status', ['past_due', 'unpaid', 'incomplete', 'canceled'])
def test_late_downgrade_of_a_subscription_stripe_lists_active_keeps_the_live_state(lane, monkeypatch, status):
    """#27851: Stripe retries and reorders deliveries. A past_due event that arrives after the owner
    paid must not write the paying owner back to Basic, nor send a declined-payment push."""
    pushes = []

    async def push(*args, **kwargs):
        pushes.append(args)

    monkeypatch.setattr(payment, '_schedule_payment_recovery_notification', push)
    lane.current = _live_paid()
    lane.replacement = _live_paid()
    lane.event = event(EVENTS[1], status, created=NOW - 50)
    assert run(lane) == {'status': 'success'}
    assert lane.current.model_dump_json() == _live_paid().model_dump_json()
    assert [name for name, _ in lane.calls] == ['conversations', 'memories', 'actions', 'write', 'credits', 'fair_use']
    assert pushes == []


def test_late_downgrade_kill_switch_restores_last_delivery_wins(lane, monkeypatch):
    monkeypatch.setenv(payment.late_subscription_event.GUARD, 'false')
    lane.current = _live_paid()
    lane.replacement = _live_paid()
    lane.event = event(EVENTS[1], 'past_due', created=NOW - 50)
    run(lane)
    assert lane.current.plan == PlanType.basic


@pytest.mark.parametrize('live_status', ['canceled', 'past_due', 'unpaid', 'incomplete_expired', 'paused'])
@pytest.mark.parametrize('status', ['active', 'trialing'])
def test_late_paid_event_for_a_subscription_stripe_reports_lapsed_is_ignored(lane, status, live_status):
    """#27851 in the other direction: an old active event delivered after the cancel or the
    declined renewal must not grant the plan again."""
    lane.current = Subscription(plan=PlanType.basic, stripe_subscription_id='sub-current')
    before = lane.current.model_dump_json()
    lane.stripe_obj = {'id': 'sub-current', 'status': live_status}
    lane.event = event(EVENTS[1], status, created=NOW - 50)
    assert run(lane) == {'status': 'success', 'message': 'Late subscription event ignored.'}
    assert lane.current.model_dump_json() == before
    assert lane.calls == []


@pytest.mark.parametrize('live_status', ['active', 'trialing'])
def test_paid_event_for_a_live_subscription_is_applied(lane, live_status):
    lane.stripe_obj = {'id': 'sub-current', 'status': live_status}
    lane.event = event(EVENTS[1], 'active')
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.plus


@pytest.mark.parametrize('kill_switch', [False, True])
def test_paid_event_is_applied_when_the_live_read_fails_or_the_guard_is_off(lane, monkeypatch, kill_switch):
    if kill_switch:
        monkeypatch.setenv(payment.late_subscription_event.GUARD, 'false')
        lane.stripe_obj = {'id': 'sub-current', 'status': 'canceled'}
    else:

        def unavailable(*args, **kwargs):
            raise stripe.error.APIConnectionError('down')

        monkeypatch.setattr(payment.late_subscription_event.stripe.Subscription, 'retrieve', unavailable)
    fallbacks = []
    monkeypatch.setattr(payment.late_subscription_event, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs))
    lane.event = event(EVENTS[1], 'active')
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.plus
    # A skipped guard is visible to ops, never silent.
    assert [f['from_mode'] for f in fallbacks] == ([] if kill_switch else ['late_subscription_event_guard'])


def test_retry_currently_repeats_writes_and_unlocks(lane):
    lane.event = event(EVENTS[1], 'active')
    run(lane)
    run(lane)
    assert [name for name, _ in lane.calls].count('write') == 2
    assert [name for name, _ in lane.calls].count('conversations') == 2


@pytest.mark.parametrize('kind', ['customer.subscription.created', 'customer.subscription.updated'])
def test_pending_deletion_cancels_late_subscription_webhook_without_entitlement_writes(lane, kind):
    lane.deletion_blocked = True
    lane.event = event(kind, 'active', sub_id='sub-late')

    assert run(lane) == {'status': 'success', 'message': 'Account deletion is in progress.'}

    assert lane.current is None
    assert lane.calls == [('deletion_cancel', ('sub-late',))]


def test_pending_deletion_cancels_late_checkout_without_entitlement_writes(lane):
    lane.deletion_blocked = True
    lane.event = {
        'id': 'evt-checkout',
        'type': 'checkout.session.completed',
        'data': {
            'object': {
                'id': 'cs-late',
                'client_reference_id': 'fixture-user',
                'subscription': 'sub-checkout-late',
                'metadata': {'sub_type': PlanType.plus.value},
            }
        },
    }

    assert run(lane) == {'status': 'success', 'message': 'Account deletion is in progress.'}

    assert lane.current is None
    assert lane.calls == [('deletion_cancel', ('sub-checkout-late',))]


def test_pending_deletion_authority_outage_retries_webhook_before_entitlement_mutation(lane, monkeypatch):
    lane.event = event('customer.subscription.created', 'active', sub_id='sub-late')

    def unavailable(_uid):
        raise RuntimeError('synthetic marker outage')

    monkeypatch.setattr(payment, 'account_deletion_blocks_user_work', unavailable)
    with pytest.raises(HTTPException) as error:
        run(lane)

    assert error.value.status_code == 503
    assert lane.current is None
    assert lane.calls == []


@pytest.mark.parametrize('status', ['active', 'trialing'])
def test_unknown_price_keeps_current_state(lane, status):
    lane.current = Subscription(plan=PlanType.operator)
    lane.event = event(EVENTS[1], status)
    lane.event['data']['object']['items']['data'][0]['price']['id'] = 'price_unknown'
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.operator
    assert lane.calls == []


def test_write_failure_propagates_after_customer_and_unlock_partial_effects(lane):
    lane.event = event(EVENTS[1], 'active')
    lane.error = RuntimeError('fixture write failure')
    with pytest.raises(RuntimeError, match='fixture write failure'):
        run(lane)
    assert [name for name, _ in lane.calls] == ['customer', 'conversations', 'memories', 'actions']


@pytest.mark.parametrize('kind', ['invoice.payment_failed', 'charge.dispute.created', 'unknown'])
def test_unhandled_event_has_no_entitlement_effect(lane, kind):
    lane.event = event(kind, 'active')
    assert run(lane) == {'status': 'success'}
    assert lane.calls == []


@pytest.mark.parametrize(
    'kind', ['subscription_schedule.completed', 'subscription_schedule.updated', 'subscription_schedule.canceled']
)
@pytest.mark.parametrize('status', STATUSES)
@pytest.mark.parametrize('schedule_status', ['active', 'completed', 'canceled'])
def test_schedule_event_status_matrix(lane, kind, status, schedule_status):
    lane.stripe_obj = event(EVENTS[1], status)['data']['object']
    lane.event = {
        'type': kind,
        'data': {
            'object': {
                'id': 'sched-fixture',
                'metadata': {'uid': 'fixture-user'},
                'status': schedule_status,
                'subscription': 'sub-current',
            }
        },
    }
    assert run(lane) == {'status': 'success'}
    if schedule_status == 'active':
        assert lane.calls == []
        return
    assert lane.current.plan == (PlanType.plus if status in ('active', 'trialing') else PlanType.basic)
    assert (
        lane.current.cancel_at_period_end is True
        if schedule_status == 'canceled'
        else lane.current.cancel_at_period_end == (status in ('active', 'trialing'))
    )
    assert [name for name, _ in lane.calls] == ['write', 'credits'] + (
        ['fair_use'] if schedule_status == 'completed' and status in ('active', 'trialing') else []
    )


def test_schedule_write_failure_is_currently_acknowledged(lane):
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    lane.event = {
        'type': 'subscription_schedule.completed',
        'data': {'object': {'metadata': {'uid': 'fixture-user'}, 'status': 'completed', 'subscription': 'sub-current'}},
    }
    lane.error = RuntimeError('fixture write failure')
    assert run(lane) == {'status': 'success'}
    assert lane.calls == []


@pytest.mark.parametrize(
    'stored_plan,same_id,duplicate',
    [(PlanType.basic, True, False), (PlanType.plus, True, True), (PlanType.plus, False, False)],
)
def test_checkout_created_before_completed_and_duplicate_paths(lane, monkeypatch, stored_plan, same_id, duplicate):
    if duplicate:

        def forbidden(*args, **kwargs):
            pytest.fail('discount-free duplicate added a Stripe dependency')

        monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', forbidden)
        monkeypatch.setattr(payment.stripe.Subscription, 'modify', forbidden)
        monkeypatch.setattr(payment.stripe.Subscription, 'cancel', forbidden)
        monkeypatch.setattr(payment.stripe.PromotionCode, 'retrieve', forbidden)
    lane.current = Subscription(plan=stored_plan, stripe_subscription_id='sub-current' if same_id else 'sub-old')
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    lane.event = {
        'type': 'checkout.session.completed',
        'data': {
            'object': stripe.checkout.Session.construct_from(
                {
                    'id': 'cs-fixture',
                    'client_reference_id': 'fixture-user',
                    'metadata': {},
                    'customer': 'cus-fixture',
                    'subscription': 'sub-current',
                },
                'fixture',
            )
        },
    }
    result = run(lane)
    if duplicate:
        assert result == {'status': 'success', 'message': 'Subscription already processed.'}
        assert [name for name, _ in lane.calls] == ['conversations', 'memories', 'actions', 'fair_use']
    else:
        assert lane.current.plan == PlanType.plus
        assert [name for name, _ in lane.calls] == (['stripe_cancel'] if stored_plan == PlanType.plus else []) + [
            'customer',
            'write',
            'credits',
            'conversations',
            'memories',
            'actions',
            'fair_use',
            'stripe_metadata',
            'notification',
        ]


def _checkout_event():
    return {
        'type': 'checkout.session.completed',
        'data': {
            'object': stripe.checkout.Session.construct_from(
                {
                    'id': 'cs-fixture',
                    'client_reference_id': 'fixture-user',
                    'metadata': {},
                    'customer': 'cus-fixture',
                    'subscription': 'sub-current',
                },
                'fixture',
            )
        },
    }


def _post_webhook():
    app = FastAPI()
    app.include_router(payment.router)
    client = TestClient(app, raise_server_exceptions=False)
    return client.post('/v1/stripe/webhook', content=b'{}', headers={'stripe-signature': 'fixture'})


def _call_names(lane):
    return [name for name, _ in lane.calls]


def test_checkout_session_completed_normal_path_unchanged(lane):
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    lane.event = _checkout_event()
    response = _post_webhook()
    assert response.status_code == 200
    assert response.json()['status'] == 'success'
    assert lane.current.plan == PlanType.plus
    assert _call_names(lane) == [
        'customer',
        'write',
        'credits',
        'conversations',
        'memories',
        'actions',
        'fair_use',
        'stripe_metadata',
        'notification',
    ]


@pytest.mark.parametrize('fence_type', ['deletion_gate', 'data_plane_read'])
def test_checkout_session_completed_retries_unlock_after_fence_clears(lane, monkeypatch, fence_type):
    blocked = {'on': True}

    def conversations(uid):
        lane.calls.append(('conversations', (uid,)))
        if blocked['on']:
            if fence_type == 'deletion_gate':
                raise DestructiveOperationInProgress('live deletion marker')
            raise RuntimeError('data-plane read failed')

    monkeypatch.setattr(payment.conversations_db, 'unlock_all_conversations', conversations)
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    lane.event = _checkout_event()

    first = _post_webhook()
    assert first.status_code == 500
    assert 'success' not in first.text
    assert lane.current.plan == PlanType.plus
    assert lane.current.stripe_subscription_id == 'sub-current'
    assert _call_names(lane).count('write') == 1
    assert _call_names(lane).count('conversations') == 1
    assert 'memories' not in _call_names(lane)

    # Stripe retries while the gate is still closed. duplicate_checkout must not ack.
    second = _post_webhook()
    assert second.status_code == 500
    assert 'success' not in second.text
    assert _call_names(lane).count('write') == 1
    assert _call_names(lane).count('conversations') == 2
    assert 'memories' not in _call_names(lane)

    assert 'fair_use' not in _call_names(lane)

    blocked['on'] = False
    third = _post_webhook()
    assert third.status_code == 200
    assert third.json()['status'] == 'success'
    assert third.json().get('message', 'Subscription already processed.') == 'Subscription already processed.'
    assert 'stripe_metadata' not in _call_names(lane)
    assert 'notification' not in _call_names(lane)
    assert _call_names(lane).count('write') == 1
    assert _call_names(lane).count('conversations') == 3
    assert 'memories' in _call_names(lane)
    assert 'actions' in _call_names(lane)
    assert _call_names(lane).count('fair_use') == 1
    assert _call_names(lane).index('fair_use') > _call_names(lane).index('actions')


def _arm_cross_plan_upgrade(lane, monkeypatch, current_price='price_plus'):
    prices = {'current': current_price}

    def stripe_sub(price_id):
        return {
            'id': 'sub-upgrade',
            'status': 'active',
            'cancel_at_period_end': False,
            'current_period_start': NOW - 100,
            'current_period_end': NOW + 100,
            'items': {'data': [{'id': 'si_1', 'price': {'id': price_id, 'currency': 'usd', 'unit_amount': 1000}}]},
        }

    def retrieve(sub_id):
        return stripe.Subscription.construct_from(stripe_sub(prices['current']), 'fixture')

    def modify(sub_id, **params):
        lane.calls.append(('modify', (sub_id,)))
        prices['current'] = params['items'][0]['price']
        return stripe.Subscription.construct_from(stripe_sub(prices['current']), 'fixture')

    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-upgrade')
    monkeypatch.setattr(payment, 'is_purchasable_price_id', lambda price_id: True)
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve)
    monkeypatch.setattr(payment.stripe.Subscription, 'modify', modify)
    monkeypatch.setattr(
        payment.stripe.Price,
        'retrieve',
        lambda price_id: SimpleNamespace(currency='usd', recurring=SimpleNamespace(interval='month')),
    )
    monkeypatch.setattr(payment, '_release_attached_schedules', lambda stripe_sub: None)


def test_upgrade_subscription_normal_path_unchanged(lane, monkeypatch):
    _arm_cross_plan_upgrade(lane, monkeypatch)
    result = payment.upgrade_subscription_endpoint(
        payment.UpgradeSubscriptionRequest(price_id='price_unlimited_v2'), uid='fixture-user'
    )
    assert result['status'] == 'success'
    assert 'upgraded' in result['message'].lower()
    assert lane.current.plan == PlanType.unlimited_v2
    assert _call_names(lane) == [
        'modify',
        'write',
        'credits',
        'conversations',
        'memories',
        'actions',
        'fair_use',
    ]


@pytest.mark.parametrize('fence_type', ['deletion_gate', 'data_plane_read'])
def test_upgrade_subscription_retries_unlock_after_fence_clears(lane, monkeypatch, fence_type):
    blocked = {'on': True}

    def conversations(uid):
        lane.calls.append(('conversations', (uid,)))
        if blocked['on']:
            if fence_type == 'deletion_gate':
                raise DestructiveOperationInProgress('live deletion marker')
            raise RuntimeError('data-plane read failed')

    _arm_cross_plan_upgrade(lane, monkeypatch)
    monkeypatch.setattr(payment.conversations_db, 'unlock_all_conversations', conversations)
    monkeypatch.setattr(payment, 'has_recoverable_locked_content', lambda uid: True)
    request = payment.UpgradeSubscriptionRequest(price_id='price_unlimited_v2')

    with pytest.raises(HTTPException) as first:
        payment.upgrade_subscription_endpoint(request, uid='fixture-user')
    assert first.value.status_code == 500
    assert lane.current.plan == PlanType.unlimited_v2
    assert _call_names(lane).count('write') == 1
    assert _call_names(lane).count('modify') == 1
    assert 'memories' not in _call_names(lane)

    with pytest.raises(HTTPException) as second:
        payment.upgrade_subscription_endpoint(request, uid='fixture-user')
    assert second.value.status_code == 500
    assert 'already subscribed' not in str(second.value.detail)
    assert _call_names(lane).count('write') == 1
    assert _call_names(lane).count('modify') == 1
    assert _call_names(lane).count('conversations') == 2
    assert 'memories' not in _call_names(lane)
    assert 'fair_use' not in _call_names(lane)

    blocked['on'] = False
    with pytest.raises(HTTPException) as third:
        payment.upgrade_subscription_endpoint(request, uid='fixture-user')
    assert third.value.status_code == 400
    assert 'already subscribed' in third.value.detail
    assert _call_names(lane).count('write') == 1
    assert _call_names(lane).count('modify') == 1
    assert _call_names(lane).count('conversations') == 3
    assert 'memories' in _call_names(lane)
    assert 'actions' in _call_names(lane)
    assert _call_names(lane).count('fair_use') == 1
    assert _call_names(lane).index('fair_use') > _call_names(lane).index('actions')


_ALREADY_SUBSCRIBED = "You are already subscribed to this plan. Please select a different plan to upgrade or downgrade."


def test_already_subscribed_replays_unlock_only_when_locked_content_remains(lane, monkeypatch):
    _arm_cross_plan_upgrade(lane, monkeypatch, current_price='price_unlimited_v2')
    locked = {'on': False}
    monkeypatch.setattr(payment, 'has_recoverable_locked_content', lambda uid: locked['on'])
    request = payment.UpgradeSubscriptionRequest(price_id='price_unlimited_v2')

    with pytest.raises(HTTPException) as first:
        payment.upgrade_subscription_endpoint(request, uid='fixture-user')
    assert first.value.status_code == 400
    assert first.value.detail == _ALREADY_SUBSCRIBED
    assert _call_names(lane) == ['fair_use']

    locked['on'] = True
    lane.calls.clear()
    with pytest.raises(HTTPException) as second:
        payment.upgrade_subscription_endpoint(request, uid='fixture-user')
    assert second.value.status_code == 400
    assert second.value.detail == _ALREADY_SUBSCRIBED
    assert _call_names(lane) == ['conversations', 'memories', 'actions', 'fair_use']


def test_checkout_duplicate_retry_does_not_ack_until_fair_use_clears(lane, monkeypatch):
    blocked = {'unlock': True, 'fair_use': True}

    def conversations(uid):
        lane.calls.append(('conversations', (uid,)))
        if blocked['unlock']:
            raise DestructiveOperationInProgress('live deletion marker')

    def fair_use(uid):
        lane.calls.append(('fair_use', (uid,)))
        if blocked['fair_use']:
            raise RuntimeError('fair-use clear failed')

    monkeypatch.setattr(payment.conversations_db, 'unlock_all_conversations', conversations)
    monkeypatch.setattr(payment, 'clear_fair_use_on_upgrade', fair_use)
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    lane.event = _checkout_event()

    first = _post_webhook()
    assert first.status_code == 500
    assert 'success' not in first.text
    assert 'fair_use' not in _call_names(lane)

    blocked['unlock'] = False
    second = _post_webhook()
    assert second.status_code == 500
    assert 'success' not in second.text
    assert _call_names(lane).count('fair_use') == 1
    assert 'memories' in _call_names(lane)
    assert 'actions' in _call_names(lane)

    blocked['fair_use'] = False
    third = _post_webhook()
    assert third.status_code == 200
    assert third.json()['status'] == 'success'
    assert third.json().get('message', 'Subscription already processed.') == 'Subscription already processed.'
    assert 'stripe_metadata' not in _call_names(lane)
    assert _call_names(lane).count('fair_use') == 2
    assert _call_names(lane).count('write') == 1


def test_stale_guard_decision_is_not_rechecked_after_stripe_lookup(lane, monkeypatch):
    # origin/main checks preservation once, before IO. A clock rollback during
    # lookup must not turn a previously failed preservation check into success.
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-new', current_period_end=NOW)
    lane.event = event(EVENTS[2], 'canceled', sub_id='sub-old')
    clock = iter((NOW + 1, NOW - 1))
    monkeypatch.setattr(payment.time, 'time', lambda: next(clock, NOW - 1))
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.basic


@pytest.mark.parametrize('status', ['active', 'trialing'])
def test_active_snapshot_preserves_false_cancel_flag(lane, status):
    lane.event = event(EVENTS[1], status)
    lane.event['data']['object']['cancel_at_period_end'] = False
    run(lane)
    assert lane.current.cancel_at_period_end is False


@pytest.mark.parametrize('schedule_status', ['completed', 'canceled'])
def test_schedule_currently_overwrites_different_valid_paid_subscription(lane, schedule_status):
    lane.current = Subscription(plan=PlanType.operator, stripe_subscription_id='sub-new', current_period_end=NOW + 100)
    lane.stripe_obj = event(EVENTS[1], 'canceled', sub_id='sub-old')['data']['object']
    lane.event = {
        'type': 'subscription_schedule.' + schedule_status,
        'data': {
            'object': {
                'metadata': {'uid': 'fixture-user'},
                'status': schedule_status,
                'subscription': 'sub-old',
            }
        },
    }
    run(lane)
    assert lane.current.plan == PlanType.basic
    assert lane.current.stripe_subscription_id == 'sub-old'


def test_checkout_cancel_failure_currently_still_activates(lane, monkeypatch):
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-old')
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    lane.event = {
        'type': 'checkout.session.completed',
        'data': {
            'object': stripe.checkout.Session.construct_from(
                {
                    'id': 'cs-fixture',
                    'client_reference_id': 'fixture-user',
                    'metadata': {},
                    'customer': 'cus-fixture',
                    'subscription': 'sub-current',
                },
                'fixture',
            )
        },
    }

    def fail(*args):
        raise RuntimeError('fixture cancellation failed')

    monkeypatch.setattr(payment.stripe.Subscription, 'cancel', fail)
    run(lane)
    assert lane.current.plan == PlanType.plus
    assert lane.current.stripe_subscription_id == 'sub-current'


def test_missing_profile_currently_does_not_block_subscription_mutation(lane):
    lane.owner = False
    lane.event = event(EVENTS[1], 'active')
    run(lane)
    assert lane.current.plan == PlanType.plus
    assert 'telemetry' not in [name for name, _ in lane.calls]


@pytest.mark.parametrize('kind', ['invoice.paid', 'invoice.payment_succeeded'])
def test_invoice_only_renews_creator_app(lane, monkeypatch, kind):
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    lane.stripe_obj['metadata']['app_id'] = 'creator-fixture'
    lane.event = {'type': kind, 'data': {'object': {'subscription': 'sub-current'}}}
    monkeypatch.setattr(payment, 'paid_app', lambda *args: lane.calls.append(('paid_app', args)))
    run(lane)
    assert [name for name, _ in lane.calls] == ['paid_app']
    assert lane.current is None


def test_invalid_signature_is_400_before_any_effect(lane, monkeypatch):
    from fastapi import HTTPException

    def invalid(*args):
        raise stripe.error.SignatureVerificationError('fixture invalid signature', 'fixture')

    monkeypatch.setattr(payment.stripe_utils, 'parse_event', invalid)
    with pytest.raises(HTTPException) as error:
        run(lane)
    assert error.value.status_code == 400
    assert lane.calls == []


def test_lifecycle_observation_precedes_entitlement_effects(lane, monkeypatch):
    lane.event = event(EVENTS[1], 'active')
    monkeypatch.setattr(payment, 'record_subscription_event', lambda **kw: lane.calls.append(('observation', ())))
    run(lane)
    assert [name for name, _ in lane.calls][:2] == ['observation', 'customer']


@pytest.mark.parametrize('ledger_enabled', [False, True])
@pytest.mark.parametrize('stored_plan', [PlanType.basic, PlanType.plus])
def test_unresolved_checkout_preserves_cache_and_valid_stored_plan_effects(
    lane, monkeypatch, ledger_enabled, stored_plan
):
    """#21372: retry admission must follow cache invalidation and valid-paid unlocks."""
    lane.current = Subscription(plan=stored_plan, current_period_end=NOW + 100)
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    lane.event = _checkout_event()
    monkeypatch.setattr(payment, '_update_subscription_from_session', lambda uid, session: False)
    monkeypatch.setattr(payment, 'webhook_ledger_enabled', lambda: ledger_enabled)
    result = asyncio.run(payment._handle_stripe_event(lane.event))
    expected = ['credits']
    if stored_plan == PlanType.plus:
        expected += ['conversations', 'memories', 'actions', 'fair_use']
    assert _call_names(lane)[: len(expected)] == expected
    assert 'write' not in _call_names(lane)
    assert lane.current.plan == stored_plan
    assert isinstance(result, payment.RetryableBillingSkip) == ledger_enabled
    if ledger_enabled:
        assert _call_names(lane) == expected


# ── Paid-through grace requires a paid period (voided / unpaid renewals) ─────


def _stored_paid(plan=PlanType.unlimited_v2, sub_id='sub-current'):
    return Subscription(
        plan=plan,
        status=SubscriptionStatus.active,
        stripe_subscription_id=sub_id,
        current_period_start=NOW - 100,
        current_period_end=NOW + 100,
        cancel_at_period_end=True,
        limits=PlanLimits(transcription_seconds=123),
    )


@pytest.mark.parametrize('invoice_status', ['void', 'uncollectible', 'open', 'draft'])
def test_canceled_with_unpaid_latest_invoice_gets_no_grace(lane, invoice_status):
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)
    lane.event['data']['object']['latest_invoice'] = {'id': 'in-renewal', 'status': invoice_status}
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.basic
    assert lane.current.cancel_at_period_end is False
    assert 'conversations' not in [name for name, _ in lane.calls]


def test_canceled_without_latest_invoice_gets_no_grace(lane):
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)
    lane.event['data']['object']['latest_invoice'] = None
    run(lane)
    assert lane.current.plan == PlanType.basic


@pytest.mark.parametrize('invoice_status,keeps_paid', [('paid', True), ('void', False), ('open', False)])
def test_canceled_latest_invoice_id_is_read_from_stripe(lane, monkeypatch, invoice_status, keeps_paid):
    reads = []

    def retrieve(invoice_id):
        reads.append(invoice_id)
        return stripe.Invoice.construct_from({'id': invoice_id, 'status': invoice_status}, 'fixture')

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', retrieve)
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)
    lane.event['data']['object']['latest_invoice'] = 'in-renewal'
    run(lane)
    assert reads == ['in-renewal']
    assert lane.current.plan == (PlanType.unlimited_v2 if keeps_paid else PlanType.basic)
    assert lane.current.cancel_at_period_end is keeps_paid


def test_invoice_read_failure_retries_instead_of_guessing(lane, monkeypatch):
    def retrieve(invoice_id):
        raise stripe.error.APIConnectionError('fixture outage')

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', retrieve)
    lane.current = _stored_paid()
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)
    lane.event['data']['object']['latest_invoice'] = 'in-renewal'
    with pytest.raises(stripe.error.APIConnectionError):
        run(lane)
    assert lane.current == _stored_paid()
    assert lane.calls == []


def test_active_or_expired_period_never_reads_the_invoice(lane, monkeypatch):
    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', lambda *_: pytest.fail('no invoice read expected'))
    lane.event = event('customer.subscription.updated', 'active', PlanType.unlimited_v2)
    lane.event['data']['object']['latest_invoice'] = 'in-renewal'
    run(lane)
    assert lane.current.plan == PlanType.unlimited_v2
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)
    lane.event['data']['object']['current_period_end'] = NOW - 1
    lane.event['data']['object']['latest_invoice'] = 'in-renewal'
    run(lane)
    assert lane.current.plan == PlanType.basic


def _invoice_event(kind, invoice_id='in-renewal', sub_id='sub-current'):
    return {'id': 'evt-invoice', 'type': kind, 'data': {'object': {'id': invoice_id, 'subscription': sub_id}}}


def _canceled_snapshot(latest_invoice='in-renewal', status='canceled'):
    obj = event('customer.subscription.deleted', status, PlanType.unlimited_v2)['data']['object']
    obj['latest_invoice'] = latest_invoice
    return obj


@pytest.mark.parametrize('kind', ['invoice.voided', 'invoice.marked_uncollectible'])
def test_voided_renewal_ends_an_existing_grace(lane, kind):
    lane.current = _stored_paid()
    lane.stripe_obj = _canceled_snapshot()
    lane.event = _invoice_event(kind)
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.basic
    assert lane.current.stripe_subscription_id == 'sub-current'
    assert lane.current.cancel_at_period_end is False
    assert lane.current.limits == PlanLimits(transcription_seconds=7)
    assert [name for name, _ in lane.calls] == ['write', 'credits']


def test_voided_invoice_on_newer_api_shape_ends_grace(lane):
    lane.current = _stored_paid()
    lane.stripe_obj = _canceled_snapshot()
    lane.event = {
        'id': 'evt-invoice',
        'type': 'invoice.voided',
        'data': {'object': {'id': 'in-renewal', 'parent': {'subscription_details': {'subscription': 'sub-current'}}}},
    }
    run(lane)
    assert lane.current.plan == PlanType.basic


@pytest.mark.parametrize(
    'snapshot,stored',
    [
        # A live subscription voiding a superseded invoice (monthly switch) keeps its plan.
        (lambda: _canceled_snapshot(status='active'), _stored_paid),
        # The voided invoice is not the canceled subscription's latest invoice.
        (lambda: _canceled_snapshot(latest_invoice='in-newer'), _stored_paid),
        # The user's stored subscription is a different (replacement) subscription.
        (_canceled_snapshot, lambda: _stored_paid(sub_id='sub-replacement')),
        # Already Basic: nothing to end.
        (_canceled_snapshot, lambda: _stored_paid(plan=PlanType.basic)),
        # No stored subscription.
        (_canceled_snapshot, lambda: None),
    ],
)
def test_voided_invoice_without_a_matching_grace_has_no_entitlement_effect(lane, snapshot, stored):
    lane.current = stored()
    before = lane.current
    lane.stripe_obj = snapshot()
    lane.event = _invoice_event('invoice.voided')
    assert run(lane) == {'status': 'success'}
    assert lane.current == before
    assert lane.calls == []


def test_voided_creator_app_invoice_has_no_entitlement_effect(lane):
    lane.current = _stored_paid()
    lane.stripe_obj = _canceled_snapshot()
    lane.stripe_obj['metadata']['app_id'] = 'creator-fixture'
    lane.event = _invoice_event('invoice.voided')
    run(lane)
    assert lane.current == _stored_paid()
    assert lane.calls == []


def test_voided_invoice_respects_pending_account_deletion(lane):
    lane.current = _stored_paid()
    lane.stripe_obj = _canceled_snapshot()
    lane.deletion_blocked = True
    lane.event = _invoice_event('invoice.voided')
    run(lane)
    assert lane.current == _stored_paid()
    assert 'write' not in [name for name, _ in lane.calls]


def test_stored_paid_row_of_the_same_sub_loses_grace_when_renewal_unpaid(lane):
    lane.current = _stored_paid()
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)
    lane.event['data']['object']['latest_invoice'] = {'id': 'in-renewal', 'status': 'open'}
    run(lane)
    assert lane.current.plan == PlanType.basic
    assert lane.current.stripe_subscription_id == 'sub-current'


def test_missing_latest_invoice_object_means_unpaid_not_retry(lane, monkeypatch):
    def retrieve(invoice_id):
        raise stripe.error.InvalidRequestError('No such invoice', 'id', code='resource_missing')

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', retrieve)
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)
    lane.event['data']['object']['latest_invoice'] = 'in-gone'
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.basic


def _stored_basic(sub_id='sub-current'):
    return Subscription(
        plan=PlanType.basic,
        status=SubscriptionStatus.active,
        stripe_subscription_id=sub_id,
        current_period_start=NOW - 100,
        current_period_end=NOW + 100,
        limits=PlanLimits(transcription_seconds=7),
    )


@pytest.mark.parametrize('kind', ['invoice.paid', 'invoice.payment_succeeded'])
def test_renewal_paid_after_dunning_cancel_restores_grace(lane, kind):
    lane.current = _stored_basic()
    lane.stripe_obj = _canceled_snapshot()
    lane.event = {
        'id': 'evt-invoice',
        'type': kind,
        'data': {'object': {'id': 'in-renewal', 'subscription': 'sub-current', 'status': 'paid'}},
    }
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.cancel_at_period_end is True
    assert lane.current.current_period_end == NOW + 100
    assert [name for name, _ in lane.calls] == ['conversations', 'memories', 'actions', 'write', 'credits']


def test_cancel_then_late_payment_sequence_ends_on_paid_grace(lane):
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)
    lane.event['data']['object']['latest_invoice'] = {'id': 'in-renewal', 'status': 'open'}
    run(lane)
    assert lane.current.plan == PlanType.basic
    lane.stripe_obj = _canceled_snapshot()
    lane.event = _invoice_event('invoice.paid')
    run(lane)
    assert lane.current.plan == PlanType.unlimited_v2


@pytest.mark.parametrize(
    'snapshot,stored',
    [
        (lambda: _canceled_snapshot(status='active'), _stored_basic),
        (lambda: _canceled_snapshot(latest_invoice='in-newer'), _stored_basic),
        (_canceled_snapshot, lambda: _stored_basic(sub_id='sub-replacement')),
        (_canceled_snapshot, _stored_paid),
        (_canceled_snapshot, lambda: None),
    ],
)
def test_late_paid_invoice_without_a_matching_withheld_grace_changes_nothing(lane, snapshot, stored):
    lane.current = stored()
    before = lane.current
    lane.stripe_obj = snapshot()
    lane.event = _invoice_event('invoice.paid')
    run(lane)
    assert lane.current == before
    assert lane.calls == []


def test_late_paid_restore_failure_is_retried(lane):
    lane.current = _stored_basic()
    lane.stripe_obj = _canceled_snapshot()
    lane.error = RuntimeError('fixture write failure')
    lane.event = _invoice_event('invoice.paid')
    with pytest.raises(HTTPException) as raised:
        run(lane)
    assert raised.value.status_code == 503


def test_late_paid_subscription_read_outage_is_retried(lane, monkeypatch):
    def retrieve(*args):
        raise stripe.error.APIConnectionError('fixture outage')

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve)
    lane.current = _stored_basic()
    lane.event = _invoice_event('invoice.paid')
    with pytest.raises(HTTPException) as raised:
        run(lane)
    assert raised.value.status_code == 503
    assert lane.current == _stored_basic()


def test_late_paid_restore_uses_customer_lookup_and_newer_invoice_shape(lane, monkeypatch):
    monkeypatch.setattr(payment.users_db, 'get_user_by_stripe_customer_id', lambda customer: {'uid': 'fixture-user'})
    lane.current = _stored_basic()
    lane.stripe_obj = _canceled_snapshot()
    lane.stripe_obj['metadata'] = {}
    lane.event = {
        'id': 'evt-invoice',
        'type': 'invoice.paid',
        'data': {
            'object': {
                'id': 'in-renewal',
                'status': 'paid',
                'parent': {'subscription_details': {'subscription': 'sub-current'}},
            }
        },
    }
    run(lane)
    assert lane.current.plan == PlanType.unlimited_v2


# Full refund and cancel (#26365). Ruling 2026-12-09: a full refund plus a cancellation ends the plan
# at once unless something else covers the owner. An ordinary cancel keeps its paid-through access, a
# partial refund ends nothing, and a different subscription, a prepaid code or a Play row keeps Pro.

AMOUNT = 26991


def _period_invoice(refunded=0, invoice_id='in-renewal', period_end=NOW + 100):
    return {
        'id': invoice_id,
        'status': 'paid',
        'amount_paid': AMOUNT,
        'subscription': 'sub-current',
        'lines': {'data': [{'period': {'start': NOW - 100, 'end': period_end}}]},
        'charge': {'id': f'ch-{invoice_id}', 'amount': AMOUNT, 'amount_refunded': refunded},
    }


def _refund_event(refunded=AMOUNT, charge_id='ch-in-renewal'):
    charge = {'id': charge_id, 'amount': AMOUNT, 'amount_refunded': refunded}
    return {'id': 'evt-refund', 'type': 'charge.refunded', 'data': {'object': charge}}


def _cancel_event():
    canceled = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)
    canceled['data']['object']['latest_invoice'] = {'id': 'in-renewal', 'status': 'paid'}
    return canceled


@pytest.fixture
def refunds(lane, monkeypatch):
    """Charge reads for ``lane.invoices``: the live charge with its invoice expanded."""

    def retrieve(charge_id, **kwargs):
        for invoice in lane.invoices:
            if invoice['charge']['id'] == charge_id:
                return {**invoice['charge'], 'invoice': invoice}
        raise stripe.error.InvalidRequestError('No such charge', 'id', code='resource_missing')

    monkeypatch.setattr(payment.stripe.Charge, 'retrieve', retrieve)
    lane.current = _stored_paid()
    lane.invoices = [_period_invoice()]
    return lane


def _names(lane):
    return [name for name, _ in lane.calls]


def test_full_refund_before_cancel_gets_no_grace(refunds):
    refunds.invoices = [_period_invoice(refunded=AMOUNT)]
    # The refund's own event arrives while the subscription still runs: nothing to end yet.
    refunds.stripe_obj = _canceled_snapshot(status='active')
    refunds.event = _refund_event()
    assert run(refunds) == {'status': 'success'}
    assert refunds.current == _stored_paid()
    assert refunds.calls == []
    refunds.event = _cancel_event()
    assert run(refunds) == {'status': 'success'}
    assert refunds.current.plan == PlanType.basic
    assert refunds.current.cancel_at_period_end is False
    assert refunds.current.limits == PlanLimits(transcription_seconds=7)
    assert _names(refunds) == ['write', 'telemetry', 'credits']


def test_full_refund_after_cancel_ends_the_grace(refunds):
    refunds.event = _cancel_event()
    run(refunds)
    assert refunds.current.plan == PlanType.unlimited_v2
    refunds.calls.clear()
    refunds.invoices = [_period_invoice(refunded=AMOUNT)]
    refunds.stripe_obj = _canceled_snapshot()
    refunds.event = _refund_event()
    assert run(refunds) == {'status': 'success'}
    assert refunds.current.plan == PlanType.basic
    assert refunds.current.stripe_subscription_id == 'sub-current'
    assert refunds.current.cancel_at_period_end is False
    assert _names(refunds) == ['write', 'credits']


def test_ordinary_cancel_without_a_refund_keeps_paid_through_access(refunds):
    refunds.event = _cancel_event()
    run(refunds)
    assert refunds.current.plan == PlanType.unlimited_v2
    assert refunds.current.cancel_at_period_end is True
    assert refunds.current.current_period_end == NOW + 100


@pytest.mark.parametrize('refunded', [1, AMOUNT - 1])
def test_partial_refund_keeps_paid_through_access_in_either_order(refunds, refunded):
    refunds.invoices = [_period_invoice(refunded=refunded)]
    refunds.event = _cancel_event()
    run(refunds)
    assert refunds.current.plan == PlanType.unlimited_v2
    refunds.calls.clear()
    refunds.stripe_obj = _canceled_snapshot()
    # A partial snapshot is skipped unread; a snapshot that claims more than Stripe holds now is
    # judged by the live charge.
    for snapshot in (refunded, AMOUNT):
        refunds.event = _refund_event(refunded=snapshot)
        assert run(refunds) == {'status': 'success'}
        assert refunds.current.plan == PlanType.unlimited_v2
        assert refunds.calls == []


def test_refund_of_one_of_two_payments_for_the_period_is_partial(refunds):
    # A mid-period upgrade bills the same period twice. Refunding only the upgrade is a partial refund.
    refunds.invoices = [_period_invoice(), _period_invoice(refunded=AMOUNT, invoice_id='in-upgrade')]
    refunds.event = _cancel_event()
    run(refunds)
    assert refunds.current.plan == PlanType.unlimited_v2
    refunds.stripe_obj = _canceled_snapshot()
    refunds.event = _refund_event(charge_id='ch-in-upgrade')
    run(refunds)
    assert refunds.current.plan == PlanType.unlimited_v2
    refunds.invoices = [_period_invoice(refunded=AMOUNT), _period_invoice(refunded=AMOUNT, invoice_id='in-upgrade')]
    refunds.event = _refund_event()
    run(refunds)
    assert refunds.current.plan == PlanType.basic


def test_refund_of_an_earlier_period_keeps_the_current_grace(refunds):
    refunds.invoices = [_period_invoice(), _period_invoice(refunded=AMOUNT, invoice_id='in-old', period_end=NOW - 100)]
    refunds.event = _cancel_event()
    run(refunds)
    refunds.stripe_obj = _canceled_snapshot()
    refunds.event = _refund_event(charge_id='ch-in-old')
    run(refunds)
    assert refunds.current.plan == PlanType.unlimited_v2


def _other_paid(**fields):
    return Subscription(
        plan=PlanType.operator,
        stripe_subscription_id='sub-other',
        current_price_id='price_operator',
        current_period_end=NOW + 500,
        limits=PlanLimits(transcription_seconds=123),
        **fields,
    )


@pytest.mark.parametrize(
    'other',
    [
        _other_paid,
        # A prepaid code is a no-card subscription of its own.
        lambda: _other_paid(prepaid=True, cancel_at_period_end=True),
    ],
)
@pytest.mark.parametrize('order', ['refund_first', 'cancel_first'])
def test_another_active_subscription_or_prepaid_code_keeps_pro(refunds, other, order):
    refunds.replacement = other()
    if order == 'cancel_first':
        # The grace row for the refunded subscription is stored when the refund arrives.
        refunds.invoices = [_period_invoice(refunded=AMOUNT)]
        refunds.stripe_obj = _canceled_snapshot()
        refunds.event = _refund_event()
    else:
        refunds.invoices = [_period_invoice(refunded=AMOUNT)]
        refunds.event = _cancel_event()
    assert run(refunds) == {'status': 'success'}
    assert refunds.current.model_dump_json() == other().model_dump_json()


@pytest.mark.parametrize(
    'stored',
    [
        # The row already belongs to a different subscription.
        lambda: _stored_paid(sub_id='sub-other'),
        # Google Play bills this owner.
        lambda: Subscription(plan=PlanType.unlimited_v2, provider='play', current_period_end=NOW + 500),
        # Already Basic, or no row at all.
        _stored_basic,
        lambda: None,
    ],
)
def test_refund_changes_only_a_stored_grace_of_the_refunded_subscription(refunds, stored):
    refunds.current = stored()
    before = refunds.current
    refunds.invoices = [_period_invoice(refunded=AMOUNT)]
    refunds.stripe_obj = _canceled_snapshot()
    refunds.event = _refund_event()
    assert run(refunds) == {'status': 'success'}
    assert refunds.current == before
    assert refunds.calls == []


def test_late_and_repeated_events_do_not_restore_a_refunded_period(refunds, monkeypatch):
    refunds.invoices = [_period_invoice(refunded=AMOUNT)]
    refunds.stripe_obj = _canceled_snapshot()
    refunds.event = _refund_event()
    run(refunds)
    assert refunds.current.plan == PlanType.basic
    ended = refunds.current.model_dump_json()
    refunds.calls.clear()
    # The same refund again, a paid invoice delivered late, and an old active snapshot (#27851).
    paid = {'id': 'in-renewal', 'subscription': 'sub-current', 'status': 'paid'}
    for replay in (
        _refund_event(),
        {'id': 'evt-invoice', 'type': 'invoice.paid', 'data': {'object': paid}},
        event('customer.subscription.updated', 'active', PlanType.unlimited_v2, created=NOW - 50),
    ):
        refunds.event = replay
        run(refunds)
        assert refunds.current.model_dump_json() == ended
        assert refunds.calls == []
    # The cancel delivered again still projects Basic.
    refunds.event = _cancel_event()
    run(refunds)
    assert refunds.current.plan == PlanType.basic


def test_refund_between_the_grace_decision_and_its_write_still_ends_the_plan(refunds, monkeypatch):
    # Cancel first, refund a moment later: the refund's own event can run against the older row
    # before the cancel writes its grace, so the cancel checks once more after the write.
    reads = iter([[_period_invoice()], [_period_invoice(refunded=AMOUNT)]])
    monkeypatch.setattr(payment.stripe.Invoice, 'list', lambda **kwargs: SimpleNamespace(data=next(reads)))
    refunds.event = _cancel_event()
    assert run(refunds) == {'status': 'success'}
    assert refunds.current.plan == PlanType.basic
    assert _names(refunds)[-2:] == ['write', 'credits']


@pytest.mark.parametrize('retry_after_stripe_error', [False, True])
def test_late_payment_rechecks_refund_after_restoring_grace(refunds, monkeypatch, retry_after_stripe_error):
    refunds.current = _stored_basic()
    refunds.stripe_obj = _canceled_snapshot()
    refunds.event = _invoice_event('invoice.paid')
    reads = [SimpleNamespace(data=[_period_invoice()])]
    if retry_after_stripe_error:
        reads.append(stripe.APIConnectionError('fixture'))
    reads.append(SimpleNamespace(data=[_period_invoice(refunded=AMOUNT)]))
    monkeypatch.setattr(payment.stripe.Invoice, 'list', Mock(side_effect=reads))
    if retry_after_stripe_error:
        with pytest.raises(HTTPException) as exc:
            run(refunds)
        assert exc.value.status_code == 503
        assert refunds.current.plan == PlanType.unlimited_v2
    assert run(refunds) == {'status': 'success'}
    assert refunds.current.plan == PlanType.basic


@pytest.mark.parametrize('event_factory', [_cancel_event, _refund_event])
def test_stripe_lookup_failure_preserves_other_paid_coverage(refunds, monkeypatch, event_factory):
    refunds.invoices = [_period_invoice(refunded=AMOUNT)]
    refunds.stripe_obj = _canceled_snapshot()
    refunds.event = event_factory()
    monkeypatch.setattr(
        payment, 'find_active_paid_subscription_for_user', subscription_utils.find_active_paid_subscription_for_user
    )
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: 'cus-fixture')

    def unavailable(**kwargs):
        raise stripe.APIConnectionError('fixture')

    monkeypatch.setattr(payment.stripe.Subscription, 'list', unavailable)
    with pytest.raises(stripe.APIConnectionError):
        run(refunds)
    assert refunds.current == _stored_paid()
    assert 'write' not in _names(refunds)


def test_refund_kill_switch_restores_paid_through_access_after_a_refund(refunds, monkeypatch):
    monkeypatch.setenv(payment.refunded_period.GUARD, 'false')
    refunds.invoices = [_period_invoice(refunded=AMOUNT)]
    refunds.event = _cancel_event()
    run(refunds)
    assert refunds.current.plan == PlanType.unlimited_v2
    refunds.calls.clear()
    refunds.stripe_obj = _canceled_snapshot()
    refunds.event = _refund_event()
    run(refunds)
    assert refunds.current.plan == PlanType.unlimited_v2
    assert refunds.calls == []


@pytest.mark.parametrize(
    'arrange',
    [
        # A one-off charge with no invoice, and a charge Stripe no longer has.
        lambda lane: lane.invoices[0]['charge'].update(id='ch-other'),
        # A creator app subscription.
        lambda lane: lane.stripe_obj['metadata'].update(app_id='creator-fixture'),
        # Account deletion in progress.
        lambda lane: setattr(lane, 'deletion_blocked', True),
    ],
)
def test_refund_outside_a_first_party_grace_has_no_entitlement_effect(refunds, arrange):
    refunds.invoices = [_period_invoice(refunded=AMOUNT)]
    refunds.stripe_obj = _canceled_snapshot()
    arrange(refunds)
    refunds.event = _refund_event()
    run(refunds)
    assert refunds.current == _stored_paid()
    assert 'write' not in _names(refunds)


def test_refund_read_failure_is_retried_instead_of_guessing(refunds, monkeypatch):
    def unavailable(**kwargs):
        raise stripe.error.APIConnectionError('fixture outage')

    monkeypatch.setattr(payment.stripe.Invoice, 'list', unavailable)
    refunds.invoices = [_period_invoice(refunded=AMOUNT)]
    refunds.stripe_obj = _canceled_snapshot()
    for attempt in (_cancel_event(), _refund_event()):
        refunds.event = attempt
        with pytest.raises(stripe.error.APIConnectionError):
            run(refunds)
        assert refunds.current == _stored_paid()
        assert refunds.calls == []
