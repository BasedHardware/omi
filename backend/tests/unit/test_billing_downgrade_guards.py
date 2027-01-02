"""Red-proof regression tests for P1 billing/entitlement downgrade guards (SCA-12123).

Covers:
1. `_find_active_paid_subscription_for_customer` finding `trialing` paid subscriptions
   without an extra Stripe API call when an `active` paid subscription already exists,
   respecting `verify_customer` / `app_id`, and `raise_on_error` fail-closed semantics.
2. Stripe webhook downgrade shields (`customer.subscription.deleted`, `charge.refunded`,
   `invoice.paid`) preserving `trialing` subscriptions on the same customer and failing
   closed (5xx for Stripe retry, zero downgrade writes) on transient Stripe list errors.
3. Transactional legacy `plan: 'free'` -> `'basic'` migration in
   `_read_user_subscription_and_promo_uncached` so concurrent paid commits are never
   clobbered and account-deletion fences are honored.
"""

import time
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
import stripe

from database import users as users_db
from models.users import PlanType, Subscription, SubscriptionStatus
from routers import payment
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import subscription as subscription_utils

PAID_PRICE_ID = 'price_omi_pro_monthly'
NOW = 1_800_000_000


class _FakeStripeSub(dict):
    """Minimal Stripe Subscription test double supporting .get() and .to_dict()."""

    def to_dict(self):
        return dict(self)


def _stripe_sub(
    sub_id: str,
    *,
    status: str,
    customer: str = 'cus_1',
    uid: str = 'uid-1',
    price_id: str = PAID_PRICE_ID,
    app_id: str | None = None,
    period_start: int = NOW - 3600,
    period_end: int = NOW + 30 * 86400,
) -> _FakeStripeSub:
    metadata = {'uid': uid}
    if app_id is not None:
        metadata['app_id'] = app_id
    return _FakeStripeSub(
        {
            'id': sub_id,
            'status': status,
            'customer': customer,
            'metadata': metadata,
            'current_period_start': period_start,
            'current_period_end': period_end,
            'cancel_at_period_end': False,
            'items': {'data': [{'price': {'id': price_id}}]},
        }
    )


def _apply_stubs(monkeypatch, entries):
    for target, attr, value in entries:
        monkeypatch.setattr(target, attr, value)


def _paid_price_stubs():
    def _plan_from_price(price_id: str) -> PlanType:
        if price_id == PAID_PRICE_ID:
            return PlanType.unlimited_v2
        raise ValueError(f'unknown price {price_id}')

    return [
        (subscription_utils, 'get_plan_type_from_price_id', _plan_from_price),
        (payment, 'get_plan_type_from_price_id', _plan_from_price),
    ]


# ---------------------------------------------------------------------------
# 1. _find_active_paid_subscription_for_customer (trialing + raise_on_error)
# ---------------------------------------------------------------------------


def test_find_active_paid_for_customer_finds_trialing_when_no_active(monkeypatch):
    calls = []
    trial_sub = _stripe_sub('sub_trial_1', status='trialing')

    def _list(**kwargs):
        calls.append(kwargs['status'])
        return SimpleNamespace(data=[trial_sub] if kwargs['status'] == 'trialing' else [])

    _apply_stubs(monkeypatch, [*_paid_price_stubs(), (subscription_utils.stripe.Subscription, 'list', _list)])

    found = subscription_utils._find_active_paid_subscription_for_customer('uid-1', 'cus_1')

    assert found is not None
    assert found.stripe_subscription_id == 'sub_trial_1'
    assert found.plan == PlanType.unlimited_v2
    assert found.status == SubscriptionStatus.active
    assert calls == ['active', 'trialing']


def test_find_active_paid_for_customer_skips_trialing_when_active_found(monkeypatch):
    calls = []
    active_sub = _stripe_sub('sub_active_1', status='active')

    def _list(**kwargs):
        calls.append(kwargs['status'])
        if kwargs['status'] == 'active':
            return SimpleNamespace(data=[active_sub])
        raise AssertionError('must not query trialing when an active paid sub is already found')

    _apply_stubs(monkeypatch, [*_paid_price_stubs(), (subscription_utils.stripe.Subscription, 'list', _list)])

    found = subscription_utils._find_active_paid_subscription_for_customer('uid-1', 'cus_1')

    assert found is not None
    assert found.stripe_subscription_id == 'sub_active_1'
    assert calls == ['active']


def test_find_active_paid_for_customer_trialing_respects_verify_customer_and_app_id(monkeypatch):
    wrong_customer = _stripe_sub('sub_wrong_cus', status='trialing', customer='cus_other')
    app_sub = _stripe_sub('sub_app', status='trialing', customer='cus_1', app_id='app_creator')
    valid_trial = _stripe_sub('sub_valid_trial', status='trialing', customer='cus_1')
    trial_results = [wrong_customer, app_sub]

    def _list(**kwargs):
        return SimpleNamespace(data=trial_results if kwargs['status'] == 'trialing' else [])

    _apply_stubs(monkeypatch, [*_paid_price_stubs(), (subscription_utils.stripe.Subscription, 'list', _list)])

    assert (
        subscription_utils._find_active_paid_subscription_for_customer('uid-1', 'cus_1', verify_customer=True) is None
    )

    trial_results.append(valid_trial)
    found = subscription_utils._find_active_paid_subscription_for_customer('uid-1', 'cus_1', verify_customer=True)
    assert found is not None
    assert found.stripe_subscription_id == 'sub_valid_trial'


@pytest.mark.parametrize('fail_on_status', ['active', 'trialing'])
def test_find_active_paid_raise_on_error_propagates_or_returns_none(monkeypatch, fail_on_status):
    def _list(**kwargs):
        if kwargs['status'] == fail_on_status:
            raise stripe.error.APIConnectionError('stripe unavailable')
        return SimpleNamespace(data=[])

    _apply_stubs(
        monkeypatch,
        [
            *_paid_price_stubs(),
            (subscription_utils.users_db, 'get_stripe_customer_id', lambda uid: 'cus_1'),
            (subscription_utils.stripe.Subscription, 'list', _list),
        ],
    )

    # Default (read-time/best-effort) keeps returning None without raising.
    assert subscription_utils._find_active_paid_subscription_for_customer('uid-1', 'cus_1') is None
    assert subscription_utils.find_active_paid_subscription_for_user('uid-1') is None

    # Webhook downgrade shields opt in to fail-closed propagation.
    with pytest.raises(stripe.error.APIConnectionError):
        subscription_utils._find_active_paid_subscription_for_customer('uid-1', 'cus_1', raise_on_error=True)
    with pytest.raises(stripe.error.APIConnectionError):
        subscription_utils.find_active_paid_subscription_for_user('uid-1', raise_on_error=True)


# ---------------------------------------------------------------------------
# 2. Webhook downgrade shields (payment.py)
# ---------------------------------------------------------------------------


def _webhook_client(monkeypatch, event: dict, extra_stubs: list) -> TestClient:
    app = FastAPI()
    app.include_router(payment.router)

    async def _run_blocking(executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def _noop_async(*args, **kwargs):
        return None

    _apply_stubs(
        monkeypatch,
        [
            *_paid_price_stubs(),
            (payment, 'run_blocking', _run_blocking),
            (payment.stripe_utils, 'parse_event', lambda payload, sig: event),
            (payment, 'observe_verified_event', _noop_async),
            (payment.superwall_revenue, 'wants', lambda ev: False),
            (payment, 'record_subscription_event', lambda **kwargs: None),
            (payment, 'account_deletion_blocks_user_work', lambda uid: False),
            (payment, 'set_credits_invalidation_signal', lambda uid: None),
            (payment, 'clear_fair_use_on_upgrade', lambda uid: None),
            (payment, 'funded_processing_enabled', lambda uid: False),
            (payment, '_record_trial_decline_owner_state', _noop_async),
            (payment, '_schedule_payment_recovery_notification', _noop_async),
            (payment.conversations_db, 'unlock_all_conversations', lambda uid: None),
            (payment.memories_db, 'unlock_all_memories', lambda uid: None),
            (payment.action_items_db, 'unlock_all_action_items', lambda uid: None),
            (payment.users_db, 'clear_stripe_renewal_state', lambda uid, sub_id: False),
            (payment.users_db, 'get_user_subscription_promo', lambda uid: None),
            (payment.cancel_grace_reads, 'with_discounts', lambda sub: sub),
            (payment.cancel_grace_reads, 'grace_end', lambda *args, **kwargs: None),
            (payment.late_subscription_event, 'guard_enabled', lambda: False),
            (payment, 'webhook_ledger_enabled', lambda: False),
            (subscription_utils.users_db, 'get_stripe_customer_id', lambda uid: 'cus_1'),
            *extra_stubs,
        ],
    )
    return TestClient(app, raise_server_exceptions=False)


def _deleted_sub_event(sub_id: str = 'sub_old', customer: str = 'cus_1', uid: str = 'uid-1') -> dict:
    return {
        'id': 'evt_del_1',
        'type': 'customer.subscription.deleted',
        'created': NOW,
        'data': {
            'object': {
                'id': sub_id,
                'status': 'canceled',
                'customer': customer,
                'metadata': {'uid': uid},
                'current_period_start': NOW - 86400,
                'current_period_end': NOW - 60,
                'cancel_at_period_end': False,
                'items': {'data': [{'price': {'id': PAID_PRICE_ID}}]},
            }
        },
    }


@pytest.mark.parametrize('guarded', [False, True])
def test_subscription_deleted_webhook_preserves_trialing_sub_on_same_customer(monkeypatch, guarded):
    stored = Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id='sub_old',
        current_period_end=NOW - 60,
    )
    writes = []
    trial_sub = _stripe_sub('sub_trial_replacement', status='trialing', customer='cus_1')
    client = _webhook_client(
        monkeypatch,
        _deleted_sub_event(),
        [
            (payment, 'stripe_binding_guard_state', lambda uid: 'verified' if guarded else 'legacy'),
            (payment.users_db, 'get_user_profile', lambda uid: {'uid': uid}),
            (payment.users_db, 'get_existing_user_subscription', lambda uid: stored),
            (
                payment.users_db,
                'get_existing_user_subscription_and_fields',
                lambda uid, fields: (stored, {'stripe_customer_id': 'cus_1'}),
            ),
            (payment.users_db, 'update_user_subscription', lambda uid, data, **kw: writes.append(data) or 'applied'),
            (
                subscription_utils.stripe.Subscription,
                'list',
                lambda **kw: SimpleNamespace(data=[trial_sub] if kw['status'] == 'trialing' else []),
            ),
        ],
    )

    resp = client.post('/v1/stripe/webhook', content=b'{}', headers={'stripe-signature': 'sig'})

    assert resp.status_code == 200
    assert len(writes) == 1
    assert writes[0]['plan'] == PlanType.unlimited_v2.value
    assert writes[0]['stripe_subscription_id'] == 'sub_trial_replacement'


@pytest.mark.parametrize('guarded', [False, True])
def test_subscription_deleted_webhook_fails_closed_on_stripe_list_error(monkeypatch, guarded):
    stored = Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id='sub_old',
        current_period_end=NOW - 60,
    )
    writes = []

    def _list_boom(**kwargs):
        raise stripe.error.APIConnectionError('stripe transient outage')

    client = _webhook_client(
        monkeypatch,
        _deleted_sub_event(),
        [
            (payment, 'stripe_binding_guard_state', lambda uid: 'verified' if guarded else 'legacy'),
            (payment.users_db, 'get_user_profile', lambda uid: {'uid': uid}),
            (payment.users_db, 'get_existing_user_subscription', lambda uid: stored),
            (
                payment.users_db,
                'get_existing_user_subscription_and_fields',
                lambda uid, fields: (stored, {'stripe_customer_id': 'cus_1'}),
            ),
            (payment.users_db, 'update_user_subscription', lambda uid, data, **kw: writes.append(data) or 'applied'),
            (subscription_utils.stripe.Subscription, 'list', _list_boom),
        ],
    )

    resp = client.post('/v1/stripe/webhook', content=b'{}', headers={'stripe-signature': 'sig'})

    assert resp.status_code >= 500
    assert writes == []


def test_refunded_cancel_grace_webhook_fails_closed_on_stripe_list_error(monkeypatch):
    canceled_sub = _FakeStripeSub(
        {
            'id': 'sub_canceled',
            'status': 'canceled',
            'customer': 'cus_1',
            'metadata': {'uid': 'uid-1'},
            'latest_invoice': 'in_1',
            'current_period_start': NOW - 86400,
            'current_period_end': NOW + 10 * 86400,
            'items': {'data': [{'price': {'id': PAID_PRICE_ID}}]},
        }
    )
    stored = Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id='sub_canceled',
        current_period_end=NOW + 10 * 86400,
    )
    writes = []
    client = _webhook_client(
        monkeypatch,
        {'id': 'evt_refund_1', 'type': 'charge.refunded', 'data': {'object': {'invoice': 'in_1'}}},
        [
            (payment.stripe.Invoice, 'retrieve', lambda inv_id, **kw: {'id': inv_id, 'subscription': 'sub_canceled'}),
            (payment.stripe.Subscription, 'retrieve', lambda sub_id: canceled_sub),
            (payment.users_db, 'get_existing_user_subscription', lambda uid: stored),
            (payment.users_db, 'update_user_subscription', lambda uid, data, **kw: writes.append(data) or 'applied'),
            (
                subscription_utils.stripe.Subscription,
                'list',
                lambda **kw: (_ for _ in ()).throw(stripe.error.APIConnectionError('stripe transient outage')),
            ),
        ],
    )

    resp = client.post('/v1/stripe/webhook', content=b'{}', headers={'stripe-signature': 'sig'})

    assert resp.status_code >= 500
    assert writes == []


def test_restore_paid_cancel_grace_webhook_fails_closed_on_stripe_list_error(monkeypatch):
    future_end = int(time.time()) + 10 * 86400
    canceled_sub = _FakeStripeSub(
        {
            'id': 'sub_canceled',
            'status': 'canceled',
            'customer': 'cus_1',
            'metadata': {'uid': 'uid-1'},
            'latest_invoice': 'in_1',
            'current_period_start': future_end - 30 * 86400,
            'current_period_end': future_end,
            'items': {'data': [{'price': {'id': PAID_PRICE_ID}}]},
        }
    )
    stored = Subscription(
        plan=PlanType.basic,
        status=SubscriptionStatus.inactive,
        stripe_subscription_id='sub_canceled',
        current_period_end=future_end - 86400,
    )
    writes = []
    client = _webhook_client(
        monkeypatch,
        {
            'id': 'evt_inv_paid_1',
            'type': 'invoice.paid',
            'data': {'object': {'id': 'in_1', 'status': 'paid', 'subscription': 'sub_canceled'}},
        },
        [
            (payment.stripe.Subscription, 'retrieve', lambda sub_id: canceled_sub),
            (payment.cancel_grace_reads, 'grace_end', lambda *args, **kwargs: future_end),
            (payment.users_db, 'get_existing_user_subscription', lambda uid: stored),
            (payment.users_db, 'update_user_subscription', lambda uid, data, **kw: writes.append(data) or 'applied'),
            (
                subscription_utils.stripe.Subscription,
                'list',
                lambda **kw: (_ for _ in ()).throw(stripe.error.APIConnectionError('stripe transient outage')),
            ),
        ],
    )

    resp = client.post('/v1/stripe/webhook', content=b'{}', headers={'stripe-signature': 'sig'})

    assert resp.status_code == 503
    assert writes == []


# ---------------------------------------------------------------------------
# 3. Transactional legacy `plan: 'free'` migration (database/users.py)
# ---------------------------------------------------------------------------


def test_legacy_free_migration_migrates_to_basic_transactionally(monkeypatch):
    uid = 'uid-legacy-free'
    db = StrictFirestore({('users', uid): {'language': 'en', 'subscription': {'plan': 'free', 'status': 'active'}}})
    observed = []
    _apply_stubs(monkeypatch, [(users_db, 'observe_subscription', lambda *args: observed.append(args))])

    sub, promo = users_db._read_user_subscription_and_promo_uncached(uid, firestore_client=db)

    assert sub.plan == PlanType.basic
    assert promo is None
    assert db.rows[('users', uid)]['language'] == 'en'
    assert db.rows[('users', uid)]['subscription']['plan'] == PlanType.basic.value
    assert len(db.transactions) == 1
    assert len(observed) == 1


def test_legacy_free_migration_does_not_clobber_concurrent_paid_subscription(monkeypatch):
    uid = 'uid-legacy-race'
    db = StrictFirestore({('users', uid): {'subscription': {'plan': 'free', 'status': 'active'}}})
    observed = []
    orig_user_snapshot = users_db.user_snapshot

    def _inject_concurrent_paid(*args, **kwargs):
        snap = orig_user_snapshot(*args, **kwargs)
        # Paid subscription commits after initial read and before the migration transaction runs.
        db.rows[('users', uid)] = {
            'subscription': {
                'plan': PlanType.unlimited_v2.value,
                'status': 'active',
                'stripe_subscription_id': 'sub_concurrent_paid',
                'current_period_end': NOW + 30 * 86400,
            }
        }
        return snap

    _apply_stubs(
        monkeypatch,
        [
            (users_db, 'observe_subscription', lambda *args: observed.append(args)),
            (users_db, 'user_snapshot', _inject_concurrent_paid),
        ],
    )

    users_db._read_user_subscription_and_promo_uncached(uid, firestore_client=db)

    stored_sub = db.rows[('users', uid)]['subscription']
    assert stored_sub['plan'] == PlanType.unlimited_v2.value
    assert stored_sub['stripe_subscription_id'] == 'sub_concurrent_paid'
    assert observed == []


@pytest.mark.parametrize('wipe_status', ['pending_deletion', 'pending', 'running', 'completed'])
def test_legacy_free_migration_respects_account_deletion_fence(monkeypatch, wipe_status):
    uid = 'uid-legacy-deleting'
    db = StrictFirestore(
        {
            ('users', uid): {'subscription': {'plan': 'free', 'status': 'active'}},
            ('account_deletions', uid): {'wipe_status': wipe_status},
        }
    )
    observed = []
    _apply_stubs(monkeypatch, [(users_db, 'observe_subscription', lambda *args: observed.append(args))])

    sub, _ = users_db._read_user_subscription_and_promo_uncached(uid, firestore_client=db)

    assert sub.plan == PlanType.basic
    assert db.rows[('users', uid)]['subscription']['plan'] == 'free'
    assert all(not tx.has_written for tx in db.transactions)
    assert observed == []


def test_legacy_free_migration_read_only_does_not_write(monkeypatch):
    uid = 'uid-legacy-readonly'
    db = StrictFirestore({('users', uid): {'subscription': {'plan': 'free', 'status': 'active'}}})
    observed = []
    _apply_stubs(monkeypatch, [(users_db, 'observe_subscription', lambda *args: observed.append(args))])

    sub, _ = users_db._read_user_subscription_and_promo_uncached(uid, firestore_client=db, read_only=True)

    assert sub.plan == PlanType.basic
    assert db.rows[('users', uid)]['subscription']['plan'] == 'free'
    assert db.transactions == []
    assert len(observed) == 1
