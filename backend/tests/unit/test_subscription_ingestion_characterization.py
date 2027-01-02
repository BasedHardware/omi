"""Golden behavior of payment.py at origin/main e52113704226, before extraction.

These assertions intentionally preserve uncomfortable behavior (trialing grants
paid access, past_due loses it). Changing those is a separate product/bug-fix
review, not a refactor. Old same-subscription events still overwrite newer ones
unless Stripe's live state proves the event late (#27851, tests below).
"""

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import stripe
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from tests.unit.fixtures.subscription_mutation import subscription_locks  # noqa: F401
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from database import stripe_checkout
from database.legal_holds import DestructiveOperationInProgress
from models.users import PlanLimits, PlanType, Subscription, SubscriptionStatus
from routers import payment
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
    )

    async def run_blocking(executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def effect(name):
        return lambda *args, **kwargs: state.calls.append((name, args))

    def write(
        uid, payload, *, expected_stripe_grace=None, checkout_token=None, checkout_customer=None, stripe_write=None
    ):
        if state.error:
            raise state.error
        if stripe_write:
            if stripe_write.previous != state.current:
                return 'changed'
            if stripe_write.customer:
                payment.users_db.set_stripe_customer_id(uid, stripe_write.customer)
        if checkout_token:
            stripe_checkout.require_owner(state.checkout_store.rows[('users', uid)], checkout_token)
            if checkout_customer:
                effect('customer')(uid, checkout_customer)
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
    state.checkout_store = StrictFirestore({('users', 'fixture-user'): {}})
    monkeypatch.setattr(stripe_checkout, 'get_firestore_client', lambda: state.checkout_store)
    monkeypatch.setattr(stripe_checkout, 'get_data_plane_firestore_client', lambda: state.checkout_store)
    monkeypatch.setattr(payment.users_db, 'get_user_profile', lambda uid: {'uid': uid} if state.owner else None)
    monkeypatch.setattr(
        payment.users_db,
        'get_existing_user_subscription_and_fields',
        lambda uid, fields: (payment.users_db.get_existing_user_subscription(uid), {}),
    )
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: 'cus-fixture')
    monkeypatch.setattr(payment.users_db, 'get_existing_user_subscription', lambda uid: state.current)
    monkeypatch.setattr(payment.users_db, 'get_user_valid_subscription', lambda uid: state.current)
    monkeypatch.setattr(payment.users_db, 'get_user_subscription', lambda uid: state.current)
    monkeypatch.setattr(payment.users_db, 'get_user_subscription_promo', lambda uid: None)
    monkeypatch.setattr(payment.users_db, 'update_user_subscription', write)
    monkeypatch.setattr(payment.users_db, 'clear_stripe_renewal_state', lambda uid, subscription_id: False)
    monkeypatch.setattr(payment.users_db, 'set_stripe_customer_id', effect('customer'))
    monkeypatch.setattr(payment, 'find_active_paid_subscription_for_user', lambda uid, **kw: state.replacement)
    monkeypatch.setattr(payment.stripe.Subscription, 'search', lambda **kwargs: SimpleNamespace(data=[]))
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', effect('credits'))
    monkeypatch.setattr(payment, 'clear_fair_use_on_upgrade', effect('fair_use'))
    monkeypatch.setattr(payment, 'has_recoverable_locked_content', lambda uid: False)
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
    monkeypatch.setattr(payment.stripe.Subscription, 'modify', effect('stripe_metadata'))
    monkeypatch.setattr(
        payment.stripe.Subscription, 'cancel', lambda sid: effect('stripe_cancel')(sid) or {'status': 'canceled'}
    )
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
        ['customer', 'write', 'conversations', 'memories', 'actions', 'telemetry', 'credits', 'fair_use']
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
        'write',
        'conversations',
        'memories',
        'actions',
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
    assert [name for name, _ in lane.calls] == ['write', 'conversations', 'memories', 'actions', 'credits', 'fair_use']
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


def _count_retrieves(monkeypatch, lane):
    """Replace the lane's live read with one that records each Stripe retrieve."""
    reads = []

    def retrieve(subscription_id):
        reads.append(subscription_id)
        return stripe.Subscription.construct_from(lane.stripe_obj, 'fixture')

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve)
    return reads


def _capture_applied_snapshots(monkeypatch, lane):
    """Record the Stripe subscription object each webhook delivery was applied from.

    The telemetry call receives the same `subscription_obj` as the write and every other effect, so
    it shows which snapshot (the delivered event or the live read) the handler actually used, even for
    fields the stored Subscription row does not keep (such as `cancel_at`).
    """
    seen = []

    async def telemetry(*args, **kwargs):
        lane.calls.append(('telemetry', ()))
        seen.append(kwargs['subscription_obj'])

    monkeypatch.setattr(billing_webhook, 'schedule_billing_webhook_events', telemetry)
    return seen


@pytest.mark.parametrize('live_status', ['active', 'trialing'])
def test_paid_event_for_a_live_subscription_is_applied(lane, monkeypatch, live_status):
    # The live stub carries the event's full paid shape: a status-only stub would now differ from the
    # event on price / period end / cancel flags and take the #27886 "project live state" branch.
    lane.stripe_obj = event(EVENTS[1], live_status)['data']['object']
    reads = _count_retrieves(monkeypatch, lane)
    lane.event = event(EVENTS[1], 'active')
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.plus
    assert lane.current.current_period_end == NOW + 100
    assert lane.current.cancel_at_period_end is True
    assert reads == ['sub-current']
    assert [name for name, _ in lane.calls] == [
        'customer',
        'write',
        'conversations',
        'memories',
        'actions',
        'telemetry',
        'credits',
        'fair_use',
    ]


# ── #27886: two paid snapshots of one live subscription delivered out of order ───────────────────


def _paid_snapshot(plan=PlanType.unlimited_v2, source='event', **overrides):
    """A full paid subscription object. `metadata.source` tells the delivered event from the live read."""
    snapshot = event(EVENTS[1], 'active', plan)['data']['object']
    snapshot['metadata']['source'] = source
    snapshot.update(overrides)
    return snapshot


def _delivery(snapshot, created=NOW):
    delivered = event(EVENTS[1], 'active', created=created)
    delivered['data']['object'] = snapshot
    return delivered


# Each case changes exactly one of the four compared fields between the stale t1 snapshot Stripe
# delivers late and the live t2 state, so no case can pass because a different field also differs.
DIVERGENCES = ('price', 'current_period_end', 'cancel_at_period_end', 'cancel_at')


def _divergent_pair(field):
    """Fresh (stale t1, live t2) snapshots that differ only in `field`."""
    if field == 'price':
        return _paid_snapshot(PlanType.plus), _paid_snapshot(PlanType.unlimited_v2, 'live')
    stale_value, live_value = {
        'current_period_end': (NOW + 100, NOW + 200),
        'cancel_at_period_end': (False, True),
        'cancel_at': (None, NOW + 100),
    }[field]
    return (
        _paid_snapshot(**{field: stale_value}),
        _paid_snapshot(source='live', **{field: live_value}),
    )


@pytest.mark.parametrize('field', DIVERGENCES)
def test_out_of_order_paid_snapshot_whose_shape_differs_from_live_projects_live_state(lane, monkeypatch, field):
    """#27886: t2 is applied, then the older t1 snapshot of the same live subscription arrives. The
    stale t1 must not move plan, price, period end or the scheduled cancel backwards."""
    stale, live = _divergent_pair(field)
    seen = _capture_applied_snapshots(monkeypatch, lane)
    reads = _count_retrieves(monkeypatch, lane)
    lane.stripe_obj = live

    lane.event = _delivery(live, created=NOW)
    assert run(lane) == {'status': 'success'}
    stored_after_t2 = lane.current.model_dump_json()
    t2_effects = [name for name, _ in lane.calls]
    lane.calls.clear()
    seen.clear()

    lane.event = _delivery(stale, created=NOW - 50)
    assert run(lane) == {'status': 'success'}

    # Stored state is the live subscription, not the delivered t1 snapshot.
    assert lane.current.model_dump_json() == stored_after_t2
    # Every effect of this delivery read the live object (this is also what carries `cancel_at`).
    assert [obj['metadata']['source'] for obj in seen] == ['live']
    assert seen[0].get('cancel_at') == live.get('cancel_at')
    assert seen[0]['current_period_end'] == live['current_period_end']
    assert seen[0]['cancel_at_period_end'] == live['cancel_at_period_end']
    # Applying live is not ignoring: the full effect chain still runs, as for any paid delivery.
    assert [name for name, _ in lane.calls] == t2_effects
    # One live read per delivery; the shape check adds no Stripe call.
    assert reads == ['sub-current', 'sub-current']


def test_stale_price_snapshot_does_not_downgrade_the_stored_plan(lane):
    """The headline case from the issue, stated on the stored row: an upgrade t1 delivered after the
    cancel-at-period-end t2 must leave the upgraded plan and its scheduled cancel in place."""
    stale, live = _divergent_pair('price')
    live['cancel_at_period_end'] = True
    stale['cancel_at_period_end'] = False
    lane.stripe_obj = live
    lane.event = _delivery(live, created=NOW)
    run(lane)
    lane.event = _delivery(stale, created=NOW - 50)
    run(lane)
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.cancel_at_period_end is True
    assert lane.current.current_period_end == live['current_period_end']


def test_differing_live_trialing_subscription_is_projected_too(lane, monkeypatch):
    seen = _capture_applied_snapshots(monkeypatch, lane)
    lane.stripe_obj = _paid_snapshot(PlanType.unlimited_v2, 'live')
    lane.stripe_obj['status'] = 'trialing'
    lane.event = _delivery(_paid_snapshot(PlanType.plus), created=NOW - 50)
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.unlimited_v2
    assert [obj['metadata']['source'] for obj in seen] == ['live']


def test_matching_live_subscription_applies_the_delivered_event_unchanged(lane, monkeypatch):
    """A duplicate or in-order delivery: event and live agree on all four fields, so the event object
    itself is applied. Fields outside the compared shape never trigger a projection."""
    seen = _capture_applied_snapshots(monkeypatch, lane)
    reads = _count_retrieves(monkeypatch, lane)
    delivered = _paid_snapshot(source='event')
    live = _paid_snapshot(source='live', latest_invoice={'id': 'in-newer', 'status': 'paid'})
    lane.stripe_obj = live
    lane.event = _delivery(delivered)
    assert run(lane) == {'status': 'success'}
    assert [obj['metadata']['source'] for obj in seen] == ['event']
    assert reads == ['sub-current']
    assert [name for name, _ in lane.calls].count('write') == 1


@pytest.mark.parametrize('live_cancel_at_key', ['null', 'absent'])
def test_absent_and_null_cancel_at_are_the_same_value(lane, monkeypatch, live_cancel_at_key):
    seen = _capture_applied_snapshots(monkeypatch, lane)
    lane.stripe_obj = _paid_snapshot(source='live')
    if live_cancel_at_key == 'null':
        lane.stripe_obj['cancel_at'] = None
    lane.event = _delivery(_paid_snapshot(source='event'))
    assert run(lane) == {'status': 'success'}
    assert [obj['metadata']['source'] for obj in seen] == ['event']


@pytest.mark.parametrize('event_cancel_at,live_cancel_at', [(NOW + 100, None), (None, NOW + 100)])
def test_cancel_at_set_on_only_one_side_is_a_difference_and_live_wins(
    lane, monkeypatch, event_cancel_at, live_cancel_at
):
    seen = _capture_applied_snapshots(monkeypatch, lane)
    lane.stripe_obj = _paid_snapshot(source='live', cancel_at=live_cancel_at)
    lane.event = _delivery(_paid_snapshot(source='event', cancel_at=event_cancel_at), created=NOW - 50)
    assert run(lane) == {'status': 'success'}
    assert [obj['metadata']['source'] for obj in seen] == ['live']
    assert seen[0]['cancel_at'] == live_cancel_at


def test_only_the_first_subscription_item_is_compared(lane, monkeypatch):
    """The issue compares items[0].price.id: an add-on item that differs elsewhere is not a difference."""
    seen = _capture_applied_snapshots(monkeypatch, lane)
    lane.stripe_obj = _paid_snapshot(source='live')
    lane.stripe_obj['items']['data'].append({'price': {'id': 'price_addon', 'currency': 'jpy', 'unit_amount': 100}})
    lane.event = _delivery(_paid_snapshot(source='event'))
    assert run(lane) == {'status': 'success'}
    assert [obj['metadata']['source'] for obj in seen] == ['event']


def test_live_subscription_without_items_skips_the_write_instead_of_crashing(lane):
    """A live read with no price cannot be projected (same as an unknown price today): the stored
    state is kept and the delivery is acknowledged, not crashed and not overwritten by the stale event.
    A wholly missing `items` key is not tested: stripe.Subscription.retrieve always returns one."""
    lane.current = Subscription(plan=PlanType.operator)
    before = lane.current.model_dump_json()
    lane.stripe_obj = _paid_snapshot(source='live', items={'data': []})
    lane.event = _delivery(_paid_snapshot(PlanType.plus), created=NOW - 50)
    assert run(lane) == {'status': 'success'}
    assert lane.current.model_dump_json() == before
    assert lane.calls == []


def test_event_without_items_is_skipped_before_any_live_read(lane, monkeypatch):
    """No price on the delivered snapshot means nothing to project: the existing unknown-price skip
    runs before the guard, so no Stripe read happens and nothing is written."""
    reads = _count_retrieves(monkeypatch, lane)
    lane.stripe_obj = _paid_snapshot(source='live')
    lane.event = _delivery(_paid_snapshot(source='event', items={'data': []}))
    assert run(lane) == {'status': 'success'}
    assert reads == []
    assert lane.calls == []


def test_kill_switch_keeps_last_delivery_wins_for_a_snapshot_that_differs_from_live(lane, monkeypatch):
    monkeypatch.setenv(payment.late_subscription_event.GUARD, 'false')
    seen = _capture_applied_snapshots(monkeypatch, lane)
    reads = _count_retrieves(monkeypatch, lane)
    stale, live = _divergent_pair('price')
    lane.stripe_obj = live
    lane.event = _delivery(stale, created=NOW - 50)
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.plus
    assert [obj['metadata']['source'] for obj in seen] == ['event']
    assert reads == []


def test_failed_live_read_keeps_the_delivered_snapshot_for_a_shape_that_would_differ(lane, monkeypatch):
    fallbacks = []
    monkeypatch.setattr(payment.late_subscription_event, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs))
    seen = _capture_applied_snapshots(monkeypatch, lane)

    def unavailable(*args, **kwargs):
        raise stripe.error.APIConnectionError('down')

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', unavailable)
    lane.event = _delivery(_paid_snapshot(PlanType.plus), created=NOW - 50)
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.plus
    assert [obj['metadata']['source'] for obj in seen] == ['event']
    assert [f['from_mode'] for f in fallbacks] == ['late_subscription_event_guard']


def _spy_fallbacks(monkeypatch):
    """Record every `record_fallback` call the late-event guard makes (the ops-visible skip signal)."""
    fallbacks = []
    monkeypatch.setattr(payment.late_subscription_event, 'record_fallback', lambda **kwargs: fallbacks.append(kwargs))
    return fallbacks


@pytest.mark.parametrize('mismatch', [{'customer': 'cus-other'}, {'id': 'sub-other'}], ids=['customer', 'id'])
def test_live_object_of_another_owner_is_never_projected(lane, monkeypatch, caplog, mismatch):
    """Defence in depth: the live object is fetched by the verified event's subscription id, but if it
    names a different customer or subscription it must not be written under the event's user. The
    event is applied as delivered, one retrieve, no projection, and the skip is visible to ops."""
    caplog.set_level('INFO')
    seen = _capture_applied_snapshots(monkeypatch, lane)
    reads = _count_retrieves(monkeypatch, lane)
    fallbacks = _spy_fallbacks(monkeypatch)
    # Differs from the event in price too, so only the owner check keeps it from being projected.
    lane.stripe_obj = _paid_snapshot(PlanType.unlimited_v2, 'live', **mismatch)
    lane.event = _delivery(_paid_snapshot(PlanType.plus), created=NOW - 50)
    assert run(lane) == {'status': 'success'}
    assert reads == ['sub-current']
    assert [obj['metadata']['source'] for obj in seen] == ['event']
    assert lane.current.plan == PlanType.plus
    assert 'Projecting live state' not in caplog.text
    assert [f['from_mode'] for f in fallbacks] == ['late_subscription_event_guard']


def test_live_object_without_a_customer_is_still_projected(lane, monkeypatch):
    """A missing customer is tolerated (only two differing strings count as a mismatch)."""
    seen = _capture_applied_snapshots(monkeypatch, lane)
    fallbacks = _spy_fallbacks(monkeypatch)
    lane.stripe_obj = _paid_snapshot(PlanType.unlimited_v2, 'live')
    del lane.stripe_obj['customer']
    lane.event = _delivery(_paid_snapshot(PlanType.plus), created=NOW - 50)
    assert run(lane) == {'status': 'success'}
    assert [obj['metadata']['source'] for obj in seen] == ['live']
    assert lane.current.plan == PlanType.unlimited_v2
    assert fallbacks == []


def test_live_read_that_is_not_a_dict_keeps_the_delivered_snapshot_instead_of_crashing(lane, monkeypatch):
    """Fail-open covers a live read that returns something unusable, not only one that raises: a
    `to_dict()` of None must apply the event as delivered, never 500 the webhook into a Stripe retry."""
    seen = _capture_applied_snapshots(monkeypatch, lane)
    fallbacks = _spy_fallbacks(monkeypatch)
    reads = []

    def retrieve(subscription_id):
        reads.append(subscription_id)
        return SimpleNamespace(to_dict=lambda: None)

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve)
    lane.event = _delivery(_paid_snapshot(PlanType.plus), created=NOW - 50)
    assert run(lane) == {'status': 'success'}
    assert reads == ['sub-current']
    assert lane.current.plan == PlanType.plus
    assert [obj['metadata']['source'] for obj in seen] == ['event']
    # The skipped guard is visible to ops, not silent.
    assert [f['from_mode'] for f in fallbacks] == ['late_subscription_event_guard']


@pytest.mark.parametrize('live_status', [None, 7, ['active']], ids=['none', 'int', 'list'])
def test_live_status_that_is_not_a_string_keeps_the_delivered_snapshot(lane, monkeypatch, live_status):
    """Fail-open: a live object whose status is not a string cannot be classified, so even with a
    differing shape (price) it is never projected. The event is applied as delivered, one retrieve,
    and the skipped guard is visible to ops."""
    seen = _capture_applied_snapshots(monkeypatch, lane)
    reads = _count_retrieves(monkeypatch, lane)
    fallbacks = _spy_fallbacks(monkeypatch)
    lane.stripe_obj = _paid_snapshot(PlanType.unlimited_v2, 'live', status=live_status)
    lane.event = _delivery(_paid_snapshot(PlanType.plus), created=NOW - 50)
    assert run(lane) == {'status': 'success'}
    assert reads == ['sub-current']
    assert [obj['metadata']['source'] for obj in seen] == ['event']
    assert lane.current.plan == PlanType.plus
    assert [f['from_mode'] for f in fallbacks] == ['late_subscription_event_guard']


def test_live_cancel_at_set_without_cancel_at_period_end_differs_from_an_event_with_no_cancel_at(lane, monkeypatch):
    """A scheduled cancel can be a fixed `cancel_at` with `cancel_at_period_end` false. With every other
    compared field equal, the event that lacks it is the stale one, so the live object is projected."""
    seen = _capture_applied_snapshots(monkeypatch, lane)
    lane.stripe_obj = _paid_snapshot(source='live', cancel_at_period_end=False, cancel_at=NOW + 100)
    lane.event = _delivery(_paid_snapshot(source='event', cancel_at_period_end=False), created=NOW - 50)
    assert run(lane) == {'status': 'success'}
    assert [obj['metadata']['source'] for obj in seen] == ['live']
    assert seen[0]['cancel_at'] == NOW + 100
    assert seen[0]['cancel_at_period_end'] is False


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


def test_write_failure_propagates_before_customer_and_unlock_effects(lane):
    lane.event = event(EVENTS[1], 'active')
    lane.error = RuntimeError('fixture write failure')
    with pytest.raises(RuntimeError, match='fixture write failure'):
        run(lane)
    assert lane.calls == []


@pytest.mark.parametrize('kind', ['invoice.payment_failed', 'charge.succeeded', 'charge.dispute.created', 'unknown'])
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
    # A canceled live sub whose latest invoice is paid and whose period is still running keeps the
    # paid-through grace, the same as the subscription-event path (SCA-8944).
    keeps_paid = status in ('active', 'trialing', 'canceled')
    assert lane.current.plan == (PlanType.plus if keeps_paid else PlanType.basic)
    assert lane.current.cancel_at_period_end == keeps_paid
    assert [name for name, _ in lane.calls] == ['write', 'credits'] + (
        ['fair_use'] if schedule_status == 'completed' and keeps_paid else []
    )


def _schedule_event(schedule_status):
    return {
        'type': f'subscription_schedule.{schedule_status}',
        'data': {
            'object': {
                'id': 'sched-fixture',
                'metadata': {'uid': 'fixture-user'},
                'status': schedule_status,
                'subscription': 'sub-current',
            }
        },
    }


@pytest.mark.parametrize('schedule_status', ['completed', 'canceled'])
@pytest.mark.parametrize('latest_invoice', [{'id': 'in-renewal', 'status': 'open'}, None, 'in-missing'])
def test_schedule_canceled_live_sub_with_unpaid_period_downgrades(lane, monkeypatch, schedule_status, latest_invoice):
    def retrieve(invoice_id, **_):
        raise stripe.error.InvalidRequestError('fixture missing', 'id', code='resource_missing')

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', retrieve)
    lane.stripe_obj = event(EVENTS[1], 'canceled')['data']['object']
    lane.stripe_obj['latest_invoice'] = latest_invoice
    lane.event = _schedule_event(schedule_status)
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.basic
    assert [name for name, _ in lane.calls] == ['write', 'credits']


@pytest.mark.parametrize('schedule_status', ['completed', 'canceled'])
def test_schedule_canceled_invoice_read_failure_retries_without_downgrade(lane, monkeypatch, schedule_status):
    def retrieve(invoice_id, **_):
        raise stripe.error.APIConnectionError('fixture outage')

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', retrieve)
    lane.current = _live_paid()
    lane.stripe_obj = event(EVENTS[1], 'canceled')['data']['object']
    lane.stripe_obj['latest_invoice'] = 'in-renewal'
    lane.event = _schedule_event(schedule_status)
    with pytest.raises(HTTPException) as raised:
        run(lane)
    assert raised.value.status_code == 503
    assert lane.current == _live_paid()
    assert lane.calls == []


def test_schedule_write_failure_is_retryable(lane):
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    lane.event = {
        'type': 'subscription_schedule.completed',
        'data': {'object': {'metadata': {'uid': 'fixture-user'}, 'status': 'completed', 'subscription': 'sub-current'}},
    }
    lane.error = RuntimeError('fixture write failure')
    with pytest.raises(HTTPException) as error:
        run(lane)
    assert error.value.status_code == 503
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


def test_upgrade_subscription_normal_path_unchanged(lane, monkeypatch, subscription_locks):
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
def test_upgrade_subscription_retries_unlock_after_fence_clears(lane, monkeypatch, fence_type, subscription_locks):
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


def test_already_subscribed_replays_unlock_only_when_locked_content_remains(lane, monkeypatch, subscription_locks):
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
def test_schedule_preserves_different_valid_paid_subscription(lane, schedule_status):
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
    assert lane.current.plan == PlanType.operator
    assert lane.current.stripe_subscription_id == 'sub-new'
    assert lane.calls == []


def test_checkout_cancel_failure_retries_before_activation(lane, monkeypatch):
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
    assert _post_webhook().status_code == 503
    assert lane.current.stripe_subscription_id == 'sub-old'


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


@pytest.mark.parametrize('kind', EVENTS)
@pytest.mark.parametrize('status', ['active', 'past_due', 'canceled'])
@pytest.mark.parametrize('with_uid', [True, False])
def test_creator_app_subscription_event_leaves_consumer_row_untouched(lane, monkeypatch, kind, status, with_uid):
    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', lambda *_: pytest.fail('no invoice read expected'))
    # Without a uid the guard must still run before the Stripe-customer user lookup.
    monkeypatch.setattr(
        payment.users_db, 'get_user_by_stripe_customer_id', lambda *_: pytest.fail('no customer lookup expected')
    )
    revoked = []
    monkeypatch.setattr(payment.apps_db, 'get_paid_app_subscription_ids', lambda *_: [])
    monkeypatch.setattr(payment.stripe_utils, 'find_app_subscription_ids', lambda *_: [])
    monkeypatch.setattr(payment, 'delete_user_paid_app', lambda app_id, uid, **_: revoked.append((app_id, uid)))
    lane.current = _live_paid()
    before = lane.current.model_dump_json()
    lane.event = event(kind, status)
    lane.event['data']['object']['metadata']['app_id'] = 'creator-fixture'
    if not with_uid:
        del lane.event['data']['object']['metadata']['uid']
    lane.event['data']['object']['latest_invoice'] = 'in-creator'
    expected_uid = lane.event['data']['object']['metadata'].get('uid')
    assert run(lane) == {'status': 'success'}
    assert lane.current.model_dump_json() == before
    assert lane.calls == []
    assert revoked == (
        [('creator-fixture', expected_uid)] if expected_uid and kind == 'customer.subscription.deleted' else []
    )


def test_creator_app_isolation_off_restores_consumer_write(lane, monkeypatch):
    monkeypatch.setenv('CREATOR_APP_SUBSCRIPTION_ISOLATION_ENABLED', 'false')
    lane.event = event(EVENTS[1], 'active', PlanType.unlimited_v2)
    lane.event['data']['object']['metadata']['app_id'] = 'creator-fixture'
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.unlimited_v2
    assert 'write' in [name for name, _ in lane.calls]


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
    monkeypatch.setattr(payment, '_update_subscription_from_session', lambda uid, session, token: False)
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

    def retrieve(invoice_id, expand=None):
        reads.append(invoice_id)
        assert expand == ['discounts', 'lines.data.discounts']  # a once Shopify-term coupon can sit on a line only
        return stripe.Invoice.construct_from({'id': invoice_id, 'status': invoice_status}, 'fixture')

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', retrieve)
    lane.event = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)
    lane.event['data']['object']['latest_invoice'] = 'in-renewal'
    run(lane)
    assert reads == ['in-renewal']
    assert lane.current.plan == (PlanType.unlimited_v2 if keeps_paid else PlanType.basic)
    assert lane.current.cancel_at_period_end is keeps_paid


def test_invoice_read_failure_retries_instead_of_guessing(lane, monkeypatch):
    def retrieve(invoice_id, **_):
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
    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', lambda *_, **__: pytest.fail('no invoice read expected'))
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
    def retrieve(invoice_id, **_):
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
    assert [name for name, _ in lane.calls] == ['write', 'conversations', 'memories', 'actions', 'credits']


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


# ── A refund of the canceled period ends the grace (Support cancels, then refunds) ─────

DAY = 86400
YEAR_START, YEAR_END = NOW - 30 * DAY, NOW + 335 * DAY
YEAR_PAID = 26991


@pytest.fixture
def refunds(lane, monkeypatch):
    state = SimpleNamespace(amount_paid=YEAR_PAID, refunded=0, credit_notes=0, reads=[])

    def invoice(invoice_id, expand=None):
        assert expand == ['discounts', 'lines.data.discounts']  # both grace reads see a coupon that sits on a line only
        state.reads.append(invoice_id)
        return stripe.Invoice.construct_from(
            {
                'id': invoice_id,
                'status': 'paid',
                'subscription': 'sub-current',
                'amount_paid': state.amount_paid,
                'charge': 'ch-year' if state.amount_paid else None,
                'post_payment_credit_notes_amount': state.credit_notes,
            },
            'fixture',
        )

    def charge(charge_id):
        state.reads.append(charge_id)
        return stripe.Charge.construct_from({'id': charge_id, 'amount_refunded': state.refunded}, 'fixture')

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', invoice)
    monkeypatch.setattr(payment.stripe.Charge, 'retrieve', charge)
    return state


def _yearly(status='canceled', ended_at=NOW - 60, latest_invoice='in-year'):
    obj = event('customer.subscription.deleted', status, PlanType.unlimited_v2)['data']['object']
    obj.update(current_period_start=YEAR_START, current_period_end=YEAR_END, latest_invoice=latest_invoice)
    if status == 'canceled':
        obj.update(ended_at=ended_at, canceled_at=ended_at, cancel_at_period_end=False)
    return obj


def _deleted(obj):
    return {'id': 'evt-deleted', 'type': 'customer.subscription.deleted', 'created': NOW, 'data': {'object': obj}}


def _refund_event(kind, invoice='in-year'):
    obj = {'id': 'ch-year', 'object': 'charge', 'invoice': invoice}
    if kind == 'credit_note.created':
        obj = {'id': 'cn-year', 'object': 'credit_note', 'invoice': invoice}
    return {'id': 'evt-refund', 'type': kind, 'created': NOW, 'data': {'object': obj}}


def _graced(lane):
    lane.event = _deleted(_yearly())
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.current_period_end == YEAR_END
    lane.calls.clear()
    lane.stripe_obj = _yearly()
    return lane.current


def test_immediate_cancel_with_the_period_refunded_drops_to_free(lane, refunds):
    refunds.refunded = YEAR_PAID
    lane.event = _deleted(_yearly())
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.basic
    assert lane.current.cancel_at_period_end is False
    assert refunds.reads == ['in-year', 'ch-year']
    assert 'conversations' not in [name for name, _ in lane.calls]


@pytest.mark.parametrize('kind', ['charge.refunded', 'credit_note.created'])
def test_refund_after_the_deleted_event_ends_the_grace_once(lane, refunds, kind):
    _graced(lane)
    if kind == 'charge.refunded':
        refunds.refunded = YEAR_PAID
    else:
        refunds.credit_notes = YEAR_PAID
    lane.event = _refund_event(kind)
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.basic
    assert lane.current.stripe_subscription_id == 'sub-current'
    assert lane.current.limits == PlanLimits(transcription_seconds=7)
    assert [name for name, _ in lane.calls] == ['write', 'credits']
    lane.calls.clear()
    assert run(lane) == {'status': 'success'}  # redelivery: the stored row is no longer a grace
    assert lane.calls == []


@pytest.mark.parametrize(
    'refunded,keeps_paid',
    [
        (7091, True),  # a price correction: the rest of the year is still paid for
        (24000, True),
        (YEAR_PAID * (YEAR_END - NOW + 60) // (YEAR_END - YEAR_START), False),  # Stripe's prorated refund
        (YEAR_PAID, False),
    ],
)
@pytest.mark.parametrize('refund_first', [True, False])
def test_partial_refund_ends_the_grace_only_when_it_covers_the_time_left(
    lane, refunds, refunded, keeps_paid, refund_first
):
    if refund_first:
        refunds.refunded = refunded
        lane.event = _deleted(_yearly())
    else:
        _graced(lane)
        refunds.refunded = refunded
        lane.event = _refund_event('charge.refunded')
    run(lane)
    assert lane.current.plan == (PlanType.unlimited_v2 if keeps_paid else PlanType.basic)
    if keeps_paid:
        assert lane.current.current_period_end == YEAR_END


def test_zero_invoice_immediate_cancel_ends_pro_now_without_a_charge_read(lane, refunds):
    # A $0 period that is no trial and no paid Shopify term (a free code): nothing paid, nothing kept.
    refunds.amount_paid = 0
    lane.event = _deleted(_yearly())
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.basic
    assert refunds.reads == ['in-year']


def test_refund_on_a_period_end_cancel_leaves_the_active_plan(lane, refunds):
    lane.stripe_obj = _yearly(status='active')
    lane.event = {'id': 'evt-up', 'type': 'customer.subscription.updated', 'data': {'object': _yearly('active')}}
    run(lane)
    before = lane.current
    assert before.plan == PlanType.unlimited_v2
    lane.calls.clear()
    refunds.refunded = YEAR_PAID
    lane.event = _refund_event('charge.refunded')
    assert run(lane) == {'status': 'success'}
    assert lane.current == before
    assert lane.calls == []


def test_refund_of_an_older_invoice_leaves_the_grace(lane, refunds):
    graced = _graced(lane)
    refunds.refunded = YEAR_PAID
    lane.event = _refund_event('charge.refunded', invoice='in-older')
    run(lane)
    assert lane.current == graced
    assert lane.calls == []


def test_refund_never_touches_a_stored_replacement_subscription(lane, refunds):
    lane.current = _stored_paid(sub_id='sub-replacement')
    before = lane.current
    refunds.refunded = YEAR_PAID
    lane.stripe_obj = _yearly()
    lane.event = _refund_event('charge.refunded')
    run(lane)
    assert lane.current == before
    assert lane.calls == []
    lane.event = _deleted(_yearly())  # the stale-downgrade shield still wins for the deleted event
    run(lane)
    assert lane.current == before


def test_refund_leaves_the_grace_while_stripe_lists_another_active_paid_subscription(lane, refunds):
    graced = _graced(lane)
    lane.replacement = Subscription(plan=PlanType.operator, stripe_subscription_id='sub-new')
    refunds.refunded = YEAR_PAID
    lane.event = _refund_event('charge.refunded')
    run(lane)
    assert lane.current == graced
    assert lane.calls == []


def test_refund_read_failure_retries_instead_of_guessing(lane, refunds, monkeypatch):
    graced = _graced(lane)

    def retrieve(_charge_id):
        raise stripe.error.APIConnectionError('fixture outage')

    monkeypatch.setattr(payment.stripe.Charge, 'retrieve', retrieve)
    lane.event = _refund_event('charge.refunded')
    with pytest.raises(stripe.error.APIConnectionError):
        run(lane)
    assert lane.current == graced
    assert lane.calls == []


def test_refund_respects_pending_account_deletion(lane, refunds):
    graced = _graced(lane)
    lane.deletion_blocked = True
    refunds.refunded = YEAR_PAID
    lane.event = _refund_event('charge.refunded')
    assert run(lane)['message'] == 'Account deletion is in progress.'
    assert lane.current == graced
    assert 'write' not in [name for name, _ in lane.calls]


def test_refund_without_an_invoice_reads_nothing(lane, refunds):
    lane.event = _refund_event('charge.refunded', invoice=None)
    assert run(lane) == {'status': 'success'}
    assert refunds.reads == []
    assert lane.calls == []


def test_late_paid_redelivery_after_a_refund_does_not_restore_the_grace(lane, refunds):
    lane.current = _stored_basic()
    refunds.refunded = YEAR_PAID
    lane.stripe_obj = _yearly()
    lane.event = {
        'id': 'evt-invoice',
        'type': 'invoice.paid',
        'data': {
            'object': {
                'id': 'in-year',
                'subscription': 'sub-current',
                'status': 'paid',
                'amount_paid': YEAR_PAID,
                'charge': 'ch-year',
            }
        },
    }
    run(lane)
    assert lane.current == _stored_basic()
    assert lane.calls == []


# ── Support's immediate-cancel rule (Dec 13 2026, utils/cancel_grace.py) through the webhook ─────

ZERO_PAID = {'id': 'in-zero', 'status': 'paid', 'total': 0, 'amount_paid': 0}
CODE_YEAR_END = NOW + 360 * DAY
CODE_YEAR_DISCOUNT = {
    'id': 'di-year',
    'coupon': {'id': 'omi_shopify_pro_year_20261102', 'percent_off': 100.0},
    'end': CODE_YEAR_END,
}
CREATOR_DISCOUNT = {'id': 'di-creator', 'coupon': {'id': 'creator', 'percent_off': 100.0}, 'end': None}
FIRST_3_MONTHS_DISCOUNT = {
    'id': 'di-3m',
    'coupon': {'id': 'B5XN4vco', 'amount_off': 2999, 'percent_off': None, 'duration': 'repeating'},
    'start': NOW - 10 * DAY,
    'end': NOW + 80 * DAY,  # Stripe's own end is not the shop's date: 3 calendar months from the start
}
FIRST_3_MONTHS_END = int(datetime(2030, 6, 7, 17, 46, 40, tzinfo=timezone.utc).timestamp())  # NOW - 10 days + 3 months
SHOP_YEAR_IN_TRIAL = {
    'id': 'di-shop-year',
    'coupon': {'id': '7Yu36kA7', 'amount_off': 27000, 'percent_off': None, 'duration': 'once'},
    'start': NOW - 2 * DAY,
}
SHOP_YEAR_TRIAL_END = int(datetime(2031, 3, 22, 17, 46, 40, tzinfo=timezone.utc).timestamp())  # trial end + 1 year
FREE_MONTH_DISCOUNT = {'id': 'di-late', 'coupon': {'id': 'J772qq1M', 'amount_off': 2999, 'percent_off': None}}
FREE_MONTH_END = int(datetime(2030, 4, 22, 17, 46, 40, tzinfo=timezone.utc).timestamp())  # trial end + 1 month
BUNDLE_YEAR_END = int(datetime(2031, 3, 17, 17, 45, tzinfo=timezone.utc).timestamp())  # NOW - 100 s + 1 year
DOWNGRADE_CREDIT = {
    'id': 'in-credit',
    'status': 'paid',
    'total': -16000,
    'amount_paid': 0,
    'billing_reason': 'subscription_update',
}


def _canceled_now(latest_invoice=ZERO_PAID, metadata=None, **fields):
    obj = event('customer.subscription.deleted', 'canceled', PlanType.unlimited_v2)['data']['object']
    obj.update(latest_invoice=latest_invoice, ended_at=NOW - 60, canceled_at=NOW - 60, cancel_at_period_end=False)
    obj['metadata'] = {'uid': 'fixture-user', **(metadata or {})}
    obj.update(fields)
    return obj


@pytest.mark.parametrize(
    'snapshot,kept_to',
    [
        # 1. marker: ends now, even on a code year
        (lambda: _canceled_now(metadata={'prepaid_code_redemption': '1'}, discount=CODE_YEAR_DISCOUNT), None),
        # 3a. code year, cut inside its trial: to the discount's end, past Stripe's period end
        (lambda: _canceled_now(discount=CODE_YEAR_DISCOUNT, trial_end=NOW + 100), CODE_YEAR_END),
        # 3c. Support's paid-term extension: to the trial end, two years out
        (
            lambda: _canceled_now(
                metadata={'shopify_order': '#1', 'prepaid_days': '365', 'manual_extension': 'x'},
                trial_end=NOW + 700 * DAY,
                current_period_end=NOW + 700 * DAY,
            ),
            NOW + 700 * DAY,
        ),
        # 3b. a Shopify term redeemed as an amount-off coupon: the first 3 months, from the start
        (lambda: _canceled_now(discount=FIRST_3_MONTHS_DISCOUNT, start_date=NOW - 10 * DAY), FIRST_3_MONTHS_END),
        # 3b. a shop year cut inside its trial: a year from the trial end, past Stripe's period end (the trial end)
        (
            lambda: _canceled_now(
                discount=SHOP_YEAR_IN_TRIAL,
                start_date=NOW - 2 * DAY,
                trial_end=NOW + 5 * DAY,
                current_period_end=NOW + 5 * DAY,
            ),
            SHOP_YEAR_TRIAL_END,
        ),
        # 3d. the late-shipping free month, still waiting in a trial: a month past the trial end
        (
            lambda: _canceled_now(
                discount=FREE_MONTH_DISCOUNT, trial_end=NOW + 5 * DAY, current_period_end=NOW + 5 * DAY
            ),
            FREE_MONTH_END,
        ),
        # 4. ordinary trial
        (lambda: _canceled_now(trial_end=NOW + 100), NOW + 100),
        # 5. a free code
        (lambda: _canceled_now(discount=CREATOR_DISCOUNT), None),
        (lambda: _canceled_now(discount=CREATOR_DISCOUNT, trial_end=NOW + 100), None),
        # 6. paid above $0, and a downgrade's credit (an in-app plan change bills at once)
        (lambda: _canceled_now(latest_invoice={'id': 'in-paid', 'status': 'paid', 'total': 4800}), NOW + 100),
        (lambda: _canceled_now(latest_invoice=DOWNGRADE_CREDIT), NOW + 100),
    ],
    ids=[
        'marker',
        'code_year',
        'extension',
        'first_3_months',
        'shop_year_in_trial',
        'free_month_waiting',
        'trial',
        'free_code',
        'free_code_trial',
        'paid',
        'downgrade_credit',
    ],
)
def test_immediate_cancel_follows_supports_rule(lane, snapshot, kept_to):
    lane.event = _deleted(snapshot())
    assert run(lane) == {'status': 'success'}
    if kept_to is None:
        assert lane.current.plan == PlanType.basic
        assert 'conversations' not in [name for name, _ in lane.calls]
    else:
        assert lane.current.plan == PlanType.unlimited_v2
        assert lane.current.current_period_end == kept_to
        assert lane.current.cancel_at_period_end is True


def test_bundle_coupon_named_only_on_an_invoice_line_keeps_the_paid_period(lane, monkeypatch):
    bundle = {'id': 'di-bundle', 'coupon': {'id': 'OJTiG8hS', 'amount_off': 20000, 'percent_off': None}}
    reads = []

    def retrieve(invoice_id, expand=None):
        reads.append((invoice_id, expand))
        lines = [{'id': 'il-1', 'discounts': [bundle] if 'lines.data.discounts' in (expand or []) else ['di-bundle']}]
        return stripe.Invoice.construct_from({**ZERO_PAID, 'id': invoice_id, 'lines': {'data': lines}}, 'f')

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', retrieve)
    yearly = _canceled_now(latest_invoice='in-first', start_date=NOW - 100, current_period_end=BUNDLE_YEAR_END)
    lane.event = _deleted(yearly)
    assert run(lane) == {'status': 'success'}
    assert reads == [('in-first', ['discounts', 'lines.data.discounts'])]
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.current_period_end == BUNDLE_YEAR_END


def test_code_year_grace_survives_a_refund_or_void_event(lane, monkeypatch):
    canceled = _canceled_now(latest_invoice='in-zero', discount=CODE_YEAR_DISCOUNT, trial_end=NOW + 100)
    monkeypatch.setattr(
        payment.stripe.Invoice, 'retrieve', lambda _id, **_: stripe.Invoice.construct_from(ZERO_PAID, 'f')
    )
    lane.event = _deleted(canceled)
    run(lane)
    graced = lane.current
    assert graced.current_period_end == CODE_YEAR_END
    lane.stripe_obj = canceled
    lane.calls.clear()
    for refund_or_void in (
        _refund_event('charge.refunded', invoice='in-zero'),
        _invoice_event('invoice.voided', 'in-zero'),
    ):
        lane.event = refund_or_void
        assert run(lane) == {'status': 'success'}
        assert lane.current == graced
    assert lane.calls == []


def test_extension_grace_survives_a_void_of_its_latest_invoice(lane):
    extension = _canceled_now(
        latest_invoice='in-renewal',
        metadata={'shopify_order': '#1', 'manual_extension': 'x'},
        trial_end=NOW + 90 * DAY,
        current_period_end=NOW + 90 * DAY,
    )
    lane.current = _stored_paid()
    lane.stripe_obj = extension
    lane.event = _invoice_event('invoice.voided')
    assert run(lane) == {'status': 'success'}
    assert lane.current == _stored_paid()
    assert lane.calls == []


def test_marker_plan_reads_pro_while_running_and_ends_at_its_own_end(lane, monkeypatch):
    end = NOW + 30 * DAY
    marker = {'prepaid_code_redemption': '1', 'manual_redemption': 'x', 'shopify_order': '#1', 'prepaid_days': '30'}
    running = event('customer.subscription.updated', 'trialing', PlanType.unlimited_v2)['data']['object']
    running.update(metadata={'uid': 'fixture-user', **marker}, trial_end=end, current_period_end=end, cancel_at=end)
    running['cancel_at_period_end'] = False
    lane.event = {'id': 'evt-run', 'type': 'customer.subscription.updated', 'created': NOW, 'data': {'object': running}}
    run(lane)
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.current_period_end == end
    assert lane.current.prepaid is True
    # Stripe ends it at cancel_at; the deleted event is processed at or after that time: Free from then on.
    ended = dict(running, status='canceled', ended_at=end, canceled_at=end, latest_invoice=ZERO_PAID)
    lane.event = _deleted(ended)
    monkeypatch.setattr(payment.time, 'time', lambda: end + 2)
    run(lane)
    assert lane.current.plan == PlanType.basic


def test_late_deleted_event_of_a_code_year_after_stripes_period_end_keeps_the_year(lane):
    # Cut inside its trial; the event lands after the trial (Stripe's period) ended but inside the paid year.
    lane.event = _deleted(_canceled_now(discount=CODE_YEAR_DISCOUNT, trial_end=NOW - 10, current_period_end=NOW - 10))
    run(lane)
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.current_period_end == CODE_YEAR_END


# ── Round 4: waiting free month, prepaid_days trials, refunds after the cancel, trials that run out ─────


def _free_month_yearly(**fields):
    return {**_yearly(), 'discount': FREE_MONTH_DISCOUNT, **fields}


def test_waiting_free_month_on_a_paid_year_follows_the_paid_date(lane, refunds):
    lane.event = _deleted(_free_month_yearly())
    run(lane)
    paid_to = datetime.fromtimestamp(lane.current.current_period_end, tz=timezone.utc)
    period_end = datetime.fromtimestamp(YEAR_END, tz=timezone.utc)
    assert (paid_to.month - period_end.month) % 12 == 1 and paid_to.day == period_end.day
    assert refunds.reads == ['in-year', 'ch-year']  # one charge read


@pytest.mark.parametrize('refund_first', [True, False])
def test_waiting_free_month_on_a_refunded_year_ends_now(lane, refunds, refund_first):
    if refund_first:
        refunds.refunded = YEAR_PAID
    lane.event = _deleted(_free_month_yearly())
    run(lane)
    if not refund_first:
        assert lane.current.plan == PlanType.unlimited_v2
        refunds.refunded = YEAR_PAID
        lane.stripe_obj = _free_month_yearly()
        lane.event = _refund_event('charge.refunded')
        run(lane)
    assert lane.current.plan == PlanType.basic


def test_waiting_free_month_on_an_unpaid_yearly_renewal_ends_now(lane):
    renewal = {'id': 'in-year', 'status': 'open', 'total': YEAR_PAID, 'amount_paid': 0}
    lane.event = _deleted(_free_month_yearly(latest_invoice=renewal))
    run(lane)
    assert lane.current.plan == PlanType.basic


FIRST_MONTH_DISCOUNT = {'id': 'di-1m', 'coupon': {'id': '31HHBoYp', 'amount_off': 2999, 'percent_off': None}}
FIRST_MONTH_END = int(datetime(2030, 4, 12, 17, 46, 40, tzinfo=timezone.utc).timestamp())  # trial end + 1 month


def _first_month_yearly():
    # A yearly plan past its trial: Stripe charged the year less the shop's month; only the invoice names the code.
    trial_end = NOW - 5 * DAY
    sub = _yearly()
    sub.update(start_date=trial_end - 7 * DAY, trial_end=trial_end, current_period_start=trial_end)
    return sub


@pytest.fixture
def first_month_refunds(refunds, monkeypatch):
    read = payment.stripe.Invoice.retrieve

    def with_code(invoice_id, expand=None):
        invoice = read(invoice_id, expand=expand)
        invoice['discount'] = stripe.Discount.construct_from(FIRST_MONTH_DISCOUNT, 'fixture')
        return invoice

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', with_code)
    return refunds


@pytest.mark.parametrize('refund_first', [True, False])
def test_refunded_year_falls_back_to_the_shop_month_in_either_order(lane, first_month_refunds, refund_first):
    if refund_first:
        first_month_refunds.refunded = YEAR_PAID
    lane.event = _deleted(_first_month_yearly())
    run(lane)
    if not refund_first:
        assert lane.current.current_period_end == YEAR_END
        first_month_refunds.refunded = YEAR_PAID
        lane.stripe_obj = _first_month_yearly()
        lane.event = _refund_event('charge.refunded')
        lane.calls.clear()
        run(lane)
        assert [name for name, _ in lane.calls] == ['write', 'credits']
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.current_period_end == FIRST_MONTH_END
    assert lane.current.cancel_at_period_end is True
    if not refund_first:
        lane.calls.clear()
        run(lane)  # a redelivery changes nothing
        assert lane.calls == []


@pytest.mark.parametrize('stored_end', [NOW + 3 * DAY, FIRST_MONTH_END])
def test_refund_event_never_lengthens_a_stored_date(lane, first_month_refunds, stored_end):
    first_month_refunds.refunded = YEAR_PAID
    lane.current = _stored_paid().model_copy(update={'current_period_end': stored_end})
    before = lane.current
    lane.stripe_obj = _first_month_yearly()
    lane.event = _refund_event('charge.refunded')
    run(lane)
    assert lane.current == before
    assert lane.calls == []


def test_refund_event_leaves_a_row_the_marker_ended(lane, first_month_refunds):
    marked = _first_month_yearly()
    marked['metadata'] = {'uid': 'fixture-user', 'prepaid_code_redemption': '1'}
    lane.event = _deleted(marked)
    run(lane)
    ended = lane.current
    assert ended.plan == PlanType.basic
    first_month_refunds.refunded = YEAR_PAID
    for snapshot in (marked, _first_month_yearly()):  # the marker still there, and taken off since
        lane.stripe_obj = snapshot
        lane.event = _refund_event('charge.refunded')
        lane.calls.clear()
        run(lane)
        assert lane.current == ended
        assert lane.calls == []


def test_refund_shortening_leaves_another_active_paid_subscription_alone(lane, first_month_refunds):
    lane.event = _deleted(_first_month_yearly())
    run(lane)
    graced = lane.current
    lane.replacement = Subscription(plan=PlanType.operator, stripe_subscription_id='sub-new')
    first_month_refunds.refunded = YEAR_PAID
    lane.stripe_obj = _first_month_yearly()
    lane.event = _refund_event('charge.refunded')
    run(lane)
    assert lane.current == graced


@pytest.mark.parametrize('ran_out', [False, True], ids=['cut_now', 'trial_ran_out'])
@pytest.mark.parametrize(
    'discount,metadata,kept_to_month',
    [
        (FIRST_MONTH_DISCOUNT, {}, True),
        (FREE_MONTH_DISCOUNT, {}, True),
        (FIRST_3_MONTHS_DISCOUNT, {'shopify_order': '#1', 'prepaid_days': '90'}, False),
        (None, {}, False),
    ],
    ids=['first_month', 'free_month', 'prepaid_days_trial', 'ordinary_trial'],
)
def test_a_trial_gives_the_same_date_cut_now_or_run_out(lane, monkeypatch, discount, metadata, kept_to_month, ran_out):
    trial_end = NOW + 5 * DAY
    sub = _canceled_now(
        metadata=metadata,
        discount=discount,
        start_date=NOW - 2 * DAY,
        trial_end=trial_end,
        current_period_end=trial_end,
    )
    if ran_out:
        sub.update(ended_at=trial_end, cancel_at_period_end=True)
        monkeypatch.setattr(payment.time, 'time', lambda: trial_end + 2)
    lane.event = _deleted(sub)
    run(lane)
    if kept_to_month:
        assert lane.current.plan == PlanType.unlimited_v2
        assert lane.current.current_period_end == FREE_MONTH_END  # the trial end + 1 calendar month
    elif ran_out:
        assert lane.current.plan == PlanType.basic
    else:
        assert lane.current.current_period_end == trial_end


# ── A waiting free month when the paid period runs out: the same date as a cancel now, granted once ─────

PERIOD_OVER = NOW - 60
WAITING_MONTH_END = int(datetime(2030, 4, 17, 17, 45, 40, tzinfo=timezone.utc).timestamp())  # PERIOD_OVER + 1 month


def _paid_period_over(**fields):
    return {
        **_free_month_yearly(),
        'current_period_start': PERIOD_OVER - 31 * DAY,
        'current_period_end': PERIOD_OVER,
        'ended_at': PERIOD_OVER,
        'canceled_at': PERIOD_OVER - 9 * DAY,
        'cancel_at_period_end': True,
        **fields,
    }


def _month_granted(lane):
    lane.stripe_obj = _paid_period_over()
    lane.event = _deleted(_paid_period_over())
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.current_period_end == WAITING_MONTH_END
    lane.calls.clear()
    return lane.current


def test_waiting_free_month_is_granted_when_the_paid_period_runs_out(lane, refunds):
    _month_granted(lane)
    assert refunds.reads == ['in-year', 'ch-year']


@pytest.mark.parametrize('refund_first', [True, False])
def test_waiting_free_month_ends_when_the_finished_period_is_refunded(lane, refunds, refund_first):
    if refund_first:
        refunds.refunded = YEAR_PAID
        lane.event = _deleted(_paid_period_over())
    else:
        _month_granted(lane)
        refunds.refunded = YEAR_PAID
        lane.event = _refund_event('charge.refunded')
    run(lane)
    assert lane.current.plan == PlanType.basic


def test_waiting_free_month_behind_an_unpaid_finished_period_ends_now(lane):
    unpaid = {'id': 'in-year', 'status': 'open', 'total': 2999, 'amount_paid': 0}
    lane.event = _deleted(_paid_period_over(latest_invoice=unpaid))
    run(lane)
    assert lane.current.plan == PlanType.basic


def test_free_month_in_use_ends_with_its_month_and_gets_no_second_one(lane):
    in_use = {**ZERO_PAID, 'billing_reason': 'subscription_cycle', 'discount': FREE_MONTH_DISCOUNT}
    lane.event = _deleted(_paid_period_over(latest_invoice=in_use, discount=None))
    run(lane)
    assert lane.current.plan == PlanType.basic


@pytest.mark.parametrize('days_later', [0, 10])
def test_later_events_never_add_a_second_free_month(lane, refunds, monkeypatch, days_later):
    granted = _month_granted(lane)
    monkeypatch.setattr(payment.time, 'time', lambda: NOW + days_later * DAY)
    refunds.refunded = 500  # a goodwill refund: the period is still paid for
    void = _invoice_event('invoice.voided', 'in-year')
    void['data']['object'].update(status='void', amount_paid=0)
    late_paid = _invoice_event('invoice.paid', 'in-year')
    late_paid['data']['object'].update(status='paid', amount_paid=YEAR_PAID, charge='ch-year')
    updated = {**_deleted(_paid_period_over()), 'type': 'customer.subscription.updated'}
    late_active = _paid_period_over(status='active', ended_at=None)  # the stale guard rebuilds from live Stripe
    for later in (
        _deleted(_paid_period_over()),
        updated,
        {**updated, 'data': {'object': late_active}},
        _refund_event('charge.refunded'),
        _refund_event('credit_note.created'),
        late_paid,
    ):
        lane.event = later
        run(lane)
        assert lane.current.plan == PlanType.unlimited_v2
        assert lane.current.current_period_end == granted.current_period_end
    lane.event = void  # an invoice that was never paid: nothing is owed on top of it
    run(lane)
    assert lane.current.plan == PlanType.basic


def test_replay_after_the_free_month_is_over_ends_it(lane, refunds, monkeypatch):
    _month_granted(lane)
    monkeypatch.setattr(payment.time, 'time', lambda: WAITING_MONTH_END + 1)
    lane.event = _deleted(_paid_period_over())
    run(lane)
    assert lane.current.plan == PlanType.basic


# ── Round 6: a yearly invoice paid after the cancel, and two discounts on one subscription ─────

FIRST_MONTH_OVER = FIRST_MONTH_END + DAY


def _kept_shop_month(lane, first_month_refunds):
    """A yearly 31HHBoYp whose first charge failed, cancelled now: only the month paid in the shop is kept."""
    unpaid = {'id': 'in-year', 'status': 'open', 'total': YEAR_PAID, 'amount_paid': 0, 'discount': FIRST_MONTH_DISCOUNT}
    lane.event = _deleted({**_first_month_yearly(), 'latest_invoice': unpaid})
    run(lane)
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.current_period_end == FIRST_MONTH_END
    lane.stripe_obj = _first_month_yearly()
    lane.event = _invoice_event('invoice.paid', 'in-year')
    lane.event['data']['object'].update(status='paid', total=YEAR_PAID, amount_paid=YEAR_PAID, charge='ch-year')
    lane.calls.clear()


@pytest.mark.parametrize('paid_at', [NOW, FIRST_MONTH_OVER], ids=['during_the_kept_month', 'after_it_ended'])
def test_year_paid_after_the_cancel_replaces_the_shop_month(lane, first_month_refunds, monkeypatch, paid_at):
    _kept_shop_month(lane, first_month_refunds)
    monkeypatch.setattr(payment.time, 'time', lambda: paid_at)
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.current_period_end == YEAR_END
    assert lane.current.cancel_at_period_end is True
    assert [name for name, _ in lane.calls] == ['write', 'conversations', 'memories', 'actions', 'credits']
    lane.calls.clear()
    run(lane)  # a replay changes nothing
    assert lane.calls == []
    assert lane.current.current_period_end == YEAR_END


def test_year_paid_after_the_cancel_then_refunded_goes_back_to_the_shop_month(lane, first_month_refunds):
    _kept_shop_month(lane, first_month_refunds)
    late_paid = lane.event
    run(lane)
    first_month_refunds.refunded = YEAR_PAID
    for later in (_refund_event('charge.refunded'), late_paid):  # the paid event again, after the refund
        lane.event = later
        run(lane)
        assert lane.current.current_period_end == FIRST_MONTH_END


@pytest.mark.parametrize(
    'other',
    [
        lambda: _stored_paid(sub_id='sub-newer'),
        lambda: _stored_paid().model_copy(update={'provider': 'play'}),
        lambda: _stored_basic().model_copy(update={'provider': 'play'}),
    ],
    ids=['newer_subscription', 'app_store_plan', 'lapsed_app_store_plan'],
)
def test_late_payment_leaves_another_plan_alone(lane, first_month_refunds, other):
    _kept_shop_month(lane, first_month_refunds)
    before = lane.current = other()
    run(lane)
    assert lane.current == before
    assert lane.calls == []


def test_late_payment_leaves_a_user_with_another_active_subscription_alone(lane, first_month_refunds):
    _kept_shop_month(lane, first_month_refunds)
    before = lane.current
    lane.replacement = _stored_paid(sub_id='sub-newer')
    run(lane)
    assert lane.current == before
    assert lane.calls == []


@pytest.fixture
def two_discounts(lane, monkeypatch):
    """Stripe with two discounts on a subscription: ids only, unless the read expands ``discounts``."""
    state = SimpleNamespace(reads=[], error=None)

    def build(obj, *discounts):
        state.expanded = {**obj, 'discount': None, 'discounts': list(discounts)}
        state.bare = {**obj, 'discount': None, 'discounts': [d['id'] for d in discounts]}
        return state.bare

    def retrieve(subscription_id, expand=None):
        state.reads.append(expand)
        if expand and state.error:
            raise state.error
        return stripe.Subscription.construct_from(state.expanded if expand else state.bare, 'fixture')

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve)
    state.build = build
    return state


OTHER_DISCOUNT = {'id': 'di-other', 'coupon': {'id': 'half_off', 'percent_off': 50.0}}


@pytest.mark.parametrize('month_first', [False, True])
def test_code_year_with_a_second_discount_keeps_its_year(lane, two_discounts, month_first):
    pair = [CODE_YEAR_DISCOUNT, FREE_MONTH_DISCOUNT]
    bare = two_discounts.build(_canceled_now(trial_end=NOW + 100), *(reversed(pair) if month_first else pair))
    lane.event = _deleted(bare)
    run(lane)
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.current_period_end == CODE_YEAR_END
    assert two_discounts.reads == [['discounts']]


def test_late_event_of_a_code_year_with_a_second_discount_still_keeps_its_year(lane, two_discounts):
    # After Stripe's period end only the hidden coupon shows that the year still runs.
    late = _canceled_now(trial_end=NOW - 10, current_period_end=NOW - 10)
    lane.event = _deleted(two_discounts.build(late, CODE_YEAR_DISCOUNT, FREE_MONTH_DISCOUNT))
    run(lane)
    assert lane.current.plan == PlanType.unlimited_v2
    assert lane.current.current_period_end == CODE_YEAR_END


def test_yearly_trial_with_a_waiting_month_and_another_code_keeps_the_month(lane, two_discounts):
    trial_end = NOW + 5 * DAY
    trial = _canceled_now(trial_end=trial_end, current_period_end=trial_end)
    lane.event = _deleted(two_discounts.build(trial, OTHER_DISCOUNT, FREE_MONTH_DISCOUNT))
    run(lane)
    assert lane.current.current_period_end == FREE_MONTH_END


def test_failed_discount_read_fails_the_webhook_and_changes_nothing(lane, two_discounts):
    before = lane.current = _stored_paid()
    two_discounts.error = stripe.error.APIConnectionError('fixture outage')
    lane.event = _deleted(two_discounts.build(_canceled_now(), CODE_YEAR_DISCOUNT, FREE_MONTH_DISCOUNT))
    with pytest.raises(stripe.error.APIConnectionError):
        run(lane)
    assert lane.current == before
    assert lane.calls == []


@pytest.mark.parametrize(
    'fields',
    [
        {},
        {'discount': None, 'discounts': []},
        {'discount': FREE_MONTH_DISCOUNT, 'discounts': ['di-late']},  # one discount: Stripe names its coupon
        {'discount': None, 'discounts': [FREE_MONTH_DISCOUNT, OTHER_DISCOUNT]},
        {'discount': None, 'discounts': ['di-late', 'di-other'], 'status': 'past_due'},  # not canceled: no grace
    ],
    ids=['no_fields', 'no_discount', 'one_discount', 'already_expanded', 'not_canceled'],
)
def test_no_extra_stripe_read_unless_the_coupons_are_hidden(lane, two_discounts, fields):
    lane.event = _deleted(_canceled_now(**fields))
    run(lane)
    assert two_discounts.reads == []


def test_late_payment_and_refund_read_both_discounts(lane, refunds, two_discounts):
    two_discounts.build(_yearly(), OTHER_DISCOUNT, FREE_MONTH_DISCOUNT)
    paid_to = int(datetime.fromtimestamp(YEAR_END, tz=timezone.utc).replace(month=3, year=2031).timestamp())
    lane.current = _stored_basic()
    lane.event = _invoice_event('invoice.paid', 'in-year')
    lane.event['data']['object'].update(status='paid', amount_paid=YEAR_PAID, charge='ch-year')
    run(lane)
    granted = lane.current.current_period_end
    assert granted == paid_to
    refunds.refunded = 500  # goodwill: the month stays
    lane.event = _refund_event('charge.refunded')
    lane.calls.clear()
    run(lane)
    assert lane.current.current_period_end == granted
    assert lane.calls == []


def test_late_payment_discount_read_outage_is_retried(lane, refunds, two_discounts):
    two_discounts.build(_yearly(), OTHER_DISCOUNT, FREE_MONTH_DISCOUNT)
    two_discounts.error = stripe.error.APIConnectionError('fixture outage')
    before = lane.current = _stored_basic()
    lane.event = _invoice_event('invoice.paid', 'in-year')
    with pytest.raises(HTTPException) as raised:
        run(lane)
    assert raised.value.status_code == 503
    assert lane.current == before


@pytest.mark.parametrize('yearly,logged', [(_first_month_yearly, 'Shortened (to '), (_yearly, 'Ended paid-through')])
def test_refund_log_says_whether_the_grace_ended_or_was_shortened(lane, refunds, monkeypatch, caplog, yearly, logged):
    read = payment.stripe.Invoice.retrieve

    def with_code(invoice_id, expand=None):
        invoice = read(invoice_id, expand=expand)
        if yearly is _first_month_yearly:
            invoice['discount'] = stripe.Discount.construct_from(FIRST_MONTH_DISCOUNT, 'fixture')
        return invoice

    monkeypatch.setattr(payment.stripe.Invoice, 'retrieve', with_code)
    lane.event = _deleted(yearly())
    run(lane)
    lane.stripe_obj = yearly()
    refunds.refunded = YEAR_PAID
    lane.event = _refund_event('charge.refunded')
    with caplog.at_level('INFO', logger=payment.logger.name):
        run(lane)
    assert len([r for r in caplog.records if r.getMessage().startswith(logged)]) == 1


@pytest.mark.parametrize('schedule_status', ['completed', 'canceled'])
@pytest.mark.parametrize(
    'snapshot,kept_to',
    [
        (lambda: _canceled_now(discount=CODE_YEAR_DISCOUNT, trial_end=NOW + 100), CODE_YEAR_END),
        (lambda: _canceled_now(discount=CREATOR_DISCOUNT), None),
        (lambda: _canceled_now(metadata={'prepaid_code_redemption': '1'}, discount=CODE_YEAR_DISCOUNT), None),
    ],
    ids=['code_year', 'free_code', 'marker'],
)
def test_schedule_event_on_a_canceled_sub_follows_supports_rule(lane, schedule_status, snapshot, kept_to):
    lane.stripe_obj = snapshot()
    lane.event = _schedule_event(schedule_status)
    assert run(lane) == {'status': 'success'}
    assert lane.current.plan == (PlanType.unlimited_v2 if kept_to else PlanType.basic)
    if kept_to:
        assert lane.current.current_period_end == kept_to


def test_schedule_event_reads_both_discounts_and_retries_a_failed_read(lane, two_discounts):
    two_discounts.build(_canceled_now(trial_end=NOW + 100), CODE_YEAR_DISCOUNT, FREE_MONTH_DISCOUNT)
    lane.event = _schedule_event('canceled')
    run(lane)
    assert lane.current.current_period_end == CODE_YEAR_END
    before = lane.current
    two_discounts.error = stripe.error.APIConnectionError('fixture outage')
    with pytest.raises(HTTPException) as raised:
        run(lane)
    assert raised.value.status_code == 503
    assert lane.current == before


def test_overlapping_checkouts_retry_even_when_created_event_already_moved_pointer(lane, monkeypatch):
    uid = 'fixture-user'
    store = lane.checkout_store
    lane.event = _checkout_event()
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current')
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    # First session holds the lease. The other delivery must get a retryable HTTP response.
    assert stripe_checkout.claim(uid, 'first', 'sub-first') == (set(), set())
    assert _post_webhook().status_code == 503
    assert lane.calls == []
    stripe_checkout.finish(uid, 'first', 'sub-first')
    canceled = []

    def cancel(sid):
        canceled.append(sid)
        return {'status': 'canceled'}

    monkeypatch.setattr(payment.stripe.Subscription, 'cancel', lambda sid: {'status': 'active'})
    assert _post_webhook().status_code == 503
    assert store.rows[('users', uid)][stripe_checkout.FIELD]['subscription_id'] == 'sub-first'
    monkeypatch.setattr(payment.stripe.Subscription, 'cancel', cancel)
    assert _post_webhook().status_code == 200
    assert canceled == ['sub-first']
    assert store.rows[('users', uid)][stripe_checkout.FIELD]['subscription_id'] == 'sub-current'
    # Replaying the canceled first session must leave the winner alone.
    lane.event['data']['object']['subscription'] = 'sub-first'
    lane.stripe_obj = event(EVENTS[1], 'canceled', sub_id='sub-first')['data']['object']
    assert _post_webhook().status_code == 200
    assert canceled == ['sub-first']
    assert lane.current.stripe_subscription_id == 'sub-current'


def test_expired_checkout_worker_cannot_release_new_worker(lane):
    uid = 'fixture-user'
    stripe_checkout.claim(uid, 'old', 'sub-old')
    state = lane.checkout_store.rows[('users', uid)][stripe_checkout.FIELD]
    state['lease_until'] = datetime.fromtimestamp(0, timezone.utc)
    assert stripe_checkout.claim(uid, 'new', 'sub-new') == ({'sub-old'}, set())
    with pytest.raises(stripe_checkout.CheckoutBusy):
        stripe_checkout.finish(uid, 'old', 'sub-old')
    stripe_checkout.finish(uid, 'new', 'sub-new')
    assert stripe_checkout.claim(uid, 'next', 'sub-next') == ({'sub-new'}, set())


@pytest.mark.parametrize('prepaid', ['code', 'newer'])
def test_replacement_stops_incoming_and_keeps_survivor(lane, monkeypatch, prepaid):
    lane.event = _checkout_event()
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-survivor')
    rows = {
        sid: dict(event(EVENTS[1], 'active', sub_id=sid)['data']['object'], created=created)
        for sid, created in [('sub-current', 10), ('sub-survivor', 20 if prepaid == 'newer' else 5)]
    }
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', rows.__getitem__)
    monkeypatch.setattr(
        payment.prepaid_code_config,
        'is_prepaid_subscription',
        lambda sub: prepaid == 'code' and sub['id'] == 'sub-survivor',
    )
    assert _post_webhook().status_code == 200
    assert lane.calls == [('stripe_cancel', ('sub-current',))]
    assert lane.current.stripe_subscription_id == 'sub-survivor'
    state = lane.checkout_store.rows[('users', 'fixture-user')][stripe_checkout.FIELD]
    assert state['subscription_id'] == 'sub-survivor'
    assert 'token' not in state


@pytest.mark.parametrize('scenario', ['trial', 'already_scheduled', 'retry', 'newer_year'])
def test_shopify_replacement_preserves_paid_year_and_stops_renewal(lane, monkeypatch, scenario):
    lane.event = _checkout_event()
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-year')
    incoming = event(EVENTS[1], 'active')['data']['object']
    incoming.update(created=10, cancel_at_period_end=False)
    year = event(EVENTS[1], 'trialing', sub_id='sub-year')['data']['object']
    year.update(
        created=20 if scenario == 'newer_year' else 5,
        discount=CODE_YEAR_DISCOUNT,
        cancel_at_period_end=False,
        cancel_at=CODE_YEAR_END if scenario == 'already_scheduled' else None,
    )
    rows = {'sub-year': year, 'sub-current': incoming}
    writes = []

    def retrieve(sid):
        return stripe.Subscription.construct_from(rows[sid], 'fixture')

    def modify(sid, **params):
        writes.append((sid, params))
        if scenario == 'retry' and len(writes) == 1:
            # A period-end flag alone would cut the year short at trial end.
            return dict(year, cancel_at_period_end=True)
        rows[sid].update(params)
        return retrieve(sid)

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve)
    monkeypatch.setattr(payment.stripe.Subscription, 'modify', modify)
    if scenario == 'retry':
        assert _post_webhook().status_code == 503
        assert 'write' not in _call_names(lane)
        incoming['status'] = 'canceled'
    assert _post_webhook().status_code == 200
    assert [args for name, args in lane.calls if name == 'stripe_cancel'] == [('sub-current',)]
    assert lane.current.stripe_subscription_id == 'sub-year'
    expected = {'trial': 1, 'already_scheduled': 0, 'retry': 2, 'newer_year': 0}[scenario]
    assert writes == [('sub-year', {'cancel_at': CODE_YEAR_END, 'proration_behavior': 'none'})] * expected
    if scenario != 'newer_year':
        assert lane.current.current_period_end == CODE_YEAR_END
        assert lane.current.cancel_at_period_end is True


@pytest.mark.parametrize(
    ('outcome', 'location', 'discount'),
    [
        (outcome, 'subscription', {'coupon': CODE_YEAR_DISCOUNT['coupon']})
        for outcome in ('confirmed', 'later_end', 'early_end', 'renewing', 'shortened', 'coupon_missing')
    ]
    + [('unresolved', 'item', {'discount': 'di_year'})]
    + [
        ('confirmed', location, discount)
        for location in ('phase', 'item')
        for discount in (
            {'coupon': CODE_YEAR_DISCOUNT['coupon']},
            {'promotion_code': {'id': 'promo_year', 'coupon': CODE_YEAR_DISCOUNT['coupon']['id']}},
            {'discount': CODE_YEAR_DISCOUNT},
        )
    ],
)
def test_checkout_uses_verified_prepaid_schedule_before_cancel_at_is_set(
    lane, monkeypatch, outcome, location, discount
):
    lane.event = _checkout_event()
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-year')
    incoming = event(EVENTS[1], 'active')['data']['object']
    incoming.update(created=10, cancel_at_period_end=False)
    year = event(EVENTS[1], 'trialing', sub_id='sub-year')['data']['object']
    year.update(
        created=5,
        discount=CODE_YEAR_DISCOUNT if location == 'subscription' else None,
        schedule='sched_year',
        cancel_at_period_end=False,
        cancel_at=None,
    )
    rows = {'sub-year': year, 'sub-current': incoming}
    current = {'start_date': NOW - 100, 'end_date': NOW + 100}
    prepaid = {
        'start_date': current['end_date'],
        'end_date': CODE_YEAR_END,
        'items': [{'price': 'price_year'}],
    }
    target = prepaid['items'][0] if location == 'item' else prepaid
    target['discounts'] = [discount]
    if outcome == 'early_end':
        prepaid['end_date'] -= DAY
    if outcome == 'later_end':
        prepaid['end_date'] += DAY
    writes = []

    def modify(sid, **params):
        writes.append((sid, params['end_behavior']))
        final = dict(prepaid)
        if outcome == 'shortened':
            final['end_date'] -= DAY
        if outcome == 'coupon_missing':
            final['discounts'] = []
        return {'end_behavior': 'release' if outcome == 'renewing' else 'cancel', 'phases': [current, final]}

    monkeypatch.setattr(
        stripe.Subscription, 'retrieve', lambda sid: stripe.Subscription.construct_from(rows[sid], 'fixture')
    )
    monkeypatch.setattr(stripe.SubscriptionSchedule, 'retrieve', lambda sid, **kwargs: {'phases': [current, prepaid]})
    monkeypatch.setattr(stripe.SubscriptionSchedule, 'modify', modify)

    response = _post_webhook()

    if outcome == 'unresolved':
        assert response.status_code == 503
        assert not writes
        assert 'stripe_cancel' not in _call_names(lane)
        assert 'write' not in _call_names(lane)
        return
    assert writes == ([] if outcome == 'early_end' else [('sched_year', 'cancel')])
    assert [args for name, args in lane.calls if name == 'stripe_cancel'] == [('sub-current',)]
    if outcome in ('confirmed', 'later_end'):
        assert response.status_code == 200
        assert lane.current.stripe_subscription_id == 'sub-year'
        assert lane.current.current_period_end == prepaid['end_date']
        assert lane.current.cancel_at_period_end is True
    else:
        assert response.status_code == 503
        assert 'write' not in _call_names(lane)


def test_expired_worker_cannot_cancel_after_takeover(lane, monkeypatch):
    uid = 'fixture-user'
    stripe_checkout.claim(uid, 'first', 'sub-first')
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    state = lane.checkout_store.rows[('users', uid)][stripe_checkout.FIELD]
    state['lease_until'] = datetime.fromtimestamp(0, timezone.utc)
    stripe_checkout.claim(uid, 'second', 'sub-second')
    with pytest.raises(stripe_checkout.CheckoutBusy):
        payment._confirm_checkout_replacement(uid, 'first', 'sub-first', {'sub-second'}, set(), 'sub-second')
    assert lane.calls == []


def test_checkout_write_checks_owner_in_subscription_transaction(monkeypatch):
    uid = 'fixture-user'
    store = StrictFirestore({('users', uid): {}})
    monkeypatch.setattr(payment.users_db, 'db', store)
    monkeypatch.setattr(payment.users_db, 'first_week_enabled', lambda: False)
    monkeypatch.setattr(payment.users_db, 'invalidate_subscription', lambda uid: None)
    monkeypatch.setattr(stripe_checkout, 'get_firestore_client', lambda: store)
    stripe_checkout.claim(uid, 'first', 'sub-first')
    stripe_checkout.renew(uid, 'first', {'sub-old'}, {'sub-old'})
    row = store.rows[('users', uid)]
    row[stripe_checkout.FIELD]['lease_until'] = datetime.fromtimestamp(0, timezone.utc)
    assert stripe_checkout.claim(uid, 'second', 'sub-second') == ({'sub-first', 'sub-old'}, {'sub-old'})
    payment.users_db.update_user_subscription(
        uid, {'stripe_subscription_id': 'sub-second'}, checkout_token='second', checkout_customer='cus-second'
    )
    stripe_checkout.finish(uid, 'second', 'sub-second')
    stripe_checkout.finish(uid, 'second', 'sub-second')
    with pytest.raises(stripe_checkout.CheckoutBusy):
        payment.users_db.update_user_subscription(
            uid, {'stripe_subscription_id': 'sub-first'}, checkout_token='first', checkout_customer='cus-first'
        )
    assert store.rows[('users', uid)]['subscription']['stripe_subscription_id'] == 'sub-second'
    assert store.rows[('users', uid)]['stripe_customer_id'] == 'cus-second'


def test_retry_restores_prepaid_after_incoming_cancel_committed(lane, monkeypatch):
    uid = 'fixture-user'
    lane.event = _checkout_event()
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current')
    stripe_checkout.claim(uid, 'prior', 'sub-paid')
    stripe_checkout.finish(uid, 'prior', 'sub-paid')
    rows = {
        sid: stripe.Subscription.construct_from(event(EVENTS[1], 'active', sub_id=sid)['data']['object'], 'fixture')
        for sid in ('sub-current', 'sub-paid')
    }
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', rows.__getitem__)
    rows['sub-paid']['metadata'][payment.prepaid_code_config.SUBSCRIPTION_MARKER] = '1'
    rows['sub-paid']['cancel_at'] = NOW + 3600
    lane.error = RuntimeError('interrupted save')
    assert _post_webhook().status_code == 503
    assert lane.calls == [('stripe_cancel', ('sub-current',))]
    rows['sub-current']['status'] = 'canceled'
    lane.error = None
    assert _post_webhook().status_code == 200
    assert lane.current.stripe_subscription_id == 'sub-paid'
    assert lane.current.prepaid is True
    assert lane.current.current_period_end == NOW + 3600
    assert _call_names(lane).count('stripe_cancel') == 1


def test_prepaid_replay_does_not_cancel_newer_stored_survivor(lane, monkeypatch):
    lane.event = _checkout_event()
    lane.current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-newer')
    rows = {
        sid: dict(event(EVENTS[1], 'active', sub_id=sid)['data']['object'], created=created)
        for sid, created in [('sub-current', 10), ('sub-newer', 20)]
    }
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', rows.__getitem__)
    monkeypatch.setattr(payment.prepaid_code_config, 'is_prepaid_subscription', lambda sub: sub['id'] == 'sub-current')
    assert _post_webhook().status_code == 200
    assert lane.calls == []
    state = lane.checkout_store.rows[('users', 'fixture-user')][stripe_checkout.FIELD]
    assert state['pending'] == ['sub-current', 'sub-newer']
    assert 'token' not in state


@pytest.mark.parametrize('status', ['completed', 'canceled'])
@pytest.mark.parametrize('owner', ['play', 'expired_other', 'same', 'basic', 'missing'])
def test_schedule_ownership_and_live_renewal(lane, status, owner):
    lane.event = _schedule_event(status)
    lane.stripe_obj = dict(event(EVENTS[1], 'active')['data']['object'], cancel_at_period_end=False)
    lane.current = {
        'play': Subscription(plan=PlanType.plus, provider='play', current_period_end=NOW + 10),
        'expired_other': Subscription(
            plan=PlanType.plus, stripe_subscription_id='sub-other', current_period_end=NOW - 1
        ),
        'same': Subscription(plan=PlanType.plus, stripe_subscription_id='sub-current'),
        'basic': Subscription(plan=PlanType.basic, stripe_subscription_id='sub-stale'),
        'missing': None,
    }[owner]
    before = lane.current
    assert run(lane) == {'status': 'success'}
    if owner in ('play', 'expired_other'):
        assert lane.current is before and not lane.calls
    else:
        assert lane.current.stripe_subscription_id == 'sub-current'
        assert lane.current.cancel_at_period_end is False
        assert _call_names(lane)[:2] == ['write', 'credits']


@pytest.mark.parametrize('path', ['completed', 'canceled', 'grace', 'upgrade', 'legacy'])
@pytest.mark.parametrize('refusal', ['changed', 'deleting'])
def test_refused_billing_write_never_unlocks_or_invalidates(lane, monkeypatch, path, refusal):
    lane.current = _stored_basic()
    lane.stripe_obj = event(EVENTS[1], 'active')['data']['object']
    attempted = []

    def refuse(uid, data, *, expected_stripe_grace=None, stripe_write=None):
        if path == 'grace':
            assert expected_stripe_grace is lane.current
        else:
            assert stripe_write.previous is lane.current
            if path != 'legacy':
                assert stripe_write.previous_customer == 'cus-fixture' and stripe_write.customer is None
        attempted.append(uid)
        return refusal

    monkeypatch.setattr(payment.users_db, 'update_user_subscription', refuse)
    if path == 'grace':
        lane.stripe_obj = _canceled_snapshot()
        lane.event = _invoice_event('invoice.paid')
    elif path == 'legacy':
        lane.event = event(EVENTS[1], 'active')
    else:
        lane.event = _schedule_event(path)

    def deliver():
        if path == 'upgrade':
            return payment._store_modified_subscription('fixture-user', 'price_plus', lane.current, lane.stripe_obj)
        return run(lane)

    if refusal == 'changed':
        with pytest.raises(HTTPException) as error:
            deliver()
        assert error.value.status_code == 503
    else:
        result = deliver()
        assert result is None if path == 'upgrade' else result['status'] == 'success'
    assert attempted == ['fixture-user']
    assert lane.calls == []


def test_late_paid_grace_retry_replays_unlocks_when_locked_content_remains(lane, monkeypatch):
    lane.current = _stored_basic()
    lane.stripe_obj = _canceled_snapshot()
    lane.event = _invoice_event('invoice.paid')
    locked = {'on': True}
    fail_once = {'boom': True}

    def unlock_memories(uid):
        if fail_once['boom']:
            fail_once['boom'] = False
            raise RuntimeError('transient firestore unlock error')
        lane.calls.append(('memories', (uid,)))
        locked['on'] = False

    monkeypatch.setattr(payment.memories_db, 'unlock_all_memories', unlock_memories)
    monkeypatch.setattr(payment, 'has_recoverable_locked_content', lambda uid: locked['on'])

    with pytest.raises(HTTPException) as err:
        run(lane)
    assert err.value.status_code == 503
    assert lane.current.plan == PlanType.unlimited_v2

    lane.calls.clear()
    assert run(lane) == {'status': 'success'}
    assert _call_names(lane) == ['conversations', 'memories', 'actions', 'credits']

    lane.calls.clear()
    assert run(lane) == {'status': 'success'}
    assert lane.calls == []
