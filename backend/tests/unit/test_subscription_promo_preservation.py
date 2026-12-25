"""Tests for persisted subscription_promo preservation and non-Stripe granted checkout."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from config import shopify_prepaid_grant
from config.subscription_promo import (
    PROMO_FIELD,
    effective_promo_subscription_payload,
    normalize_subscription_promo,
    promo_subscription_payload,
)
from database import fsr_read_cache, usage_units, users as users_db
from models.users import PlanType, Subscription, SubscriptionStatus
from routers import payment
from tests.unit.fixtures.shadow_usage_firestore import Store
from utils import play_billing


class _FakeDoc:
    def __init__(self, data: dict | None, *, exists: bool = True, path: str = 'users/owner'):
        self._data = data or {}
        self.exists = exists
        self.reference = SimpleNamespace(path=path)

    def to_dict(self):
        return dict(self._data)


class _CountingFirestoreClient:
    project = 'test-proj'
    _database = 'test-db'

    def __init__(self, docs: dict[str, dict]):
        self.docs = docs
        self.reads: list[tuple[str, object]] = []

    def collection(self, name: str):
        client = self

        class _Col:
            def document(self, doc_id: str):
                class _Ref:
                    path = f'{name}/{doc_id}'

                    def get(self, field_paths=None, **kwargs):
                        client.reads.append((self.path, field_paths))
                        if self.path not in client.docs:
                            return _FakeDoc(None, exists=False, path=self.path)
                        return _FakeDoc(client.docs[self.path], exists=True, path=self.path)

                return _Ref()

        return _Col()


def _future_promo(now: datetime, *, plan: str = 'plus', status: str | None = None) -> dict:
    promo = {
        'plan': plan,
        'granted_at': now - timedelta(days=45),
        'expires_at': now + timedelta(days=135),
        'source': 'partner-grant-2026',
        'granted_by': 'promo_batch',
    }
    if status is not None:
        promo['status'] = status
    return promo


def test_promo_normalization_and_projection_boundaries():
    now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
    promo = _future_promo(now)

    normalized = normalize_subscription_promo(promo)
    assert normalized == {
        'plan': 'plus',
        'granted_at': int((now - timedelta(days=45)).timestamp()),
        'expires_at': int((now + timedelta(days=135)).timestamp()),
    }

    payload = promo_subscription_payload(promo, now=now)
    assert payload == {
        'plan': 'plus',
        'status': 'active',
        'current_period_start': int((now - timedelta(days=45)).timestamp()),
        'current_period_end': int((now + timedelta(days=135)).timestamp()),
        'cancel_at_period_end': False,
        'stripe_subscription_id': None,
        'current_price_id': None,
    }

    # Expired, not-yet-started, revoked, naive datetime, bool, or non-paid plan fail closed.
    assert promo_subscription_payload(promo, now=promo['expires_at']) is None
    assert promo_subscription_payload({**promo, 'granted_at': now + timedelta(seconds=1)}, now=now) is None
    assert promo_subscription_payload(_future_promo(now, status='revoked'), now=now) is None
    assert promo_subscription_payload({**promo, 'expires_at': datetime(2027, 4, 30, 19, 2, 54)}, now=now) is None
    assert promo_subscription_payload({**promo, 'expires_at': True}, now=now) is None
    assert promo_subscription_payload(_future_promo(now, plan='basic'), now=now) is None


@pytest.mark.parametrize('end', [None, 0])
def test_a_grant_counts_beside_a_paid_row_without_an_end(end):
    """The claim accepts this account, so its readers must not hide the grant it just used up."""
    now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
    stored = {'plan': 'plus', 'status': 'active', 'current_period_end': end}
    assert not shopify_prepaid_grant.has_live_paid_plan(stored, None, now)
    promo = _future_promo(now, plan='unlimited_v2')
    assert effective_promo_subscription_payload(stored, promo, now=now)['plan'] == 'unlimited_v2'
    # Without a grant the stored row is returned as it is, so nobody's own plan is taken away.
    assert effective_promo_subscription_payload(stored, None, now=now) == stored


def test_effective_promo_keeps_active_commercial_paid_and_restores_on_basic_or_lapse():
    now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
    promo = _future_promo(now)

    active_pro = {
        'plan': 'unlimited_v2',
        'status': 'active',
        'stripe_subscription_id': 'sub_pro',
        'current_price_id': 'price_pro_month',
        'current_period_end': int((now + timedelta(days=30)).timestamp()),
    }
    assert effective_promo_subscription_payload(active_pro, promo, now=now) == active_pro

    basic_after_cancel = {
        'plan': 'basic',
        'status': 'active',
        'stripe_subscription_id': 'sub_pro',
        'current_period_end': int((now - timedelta(days=1)).timestamp()),
    }
    projected = effective_promo_subscription_payload(basic_after_cancel, promo, now=now)
    assert projected['plan'] == 'plus'
    assert projected['stripe_subscription_id'] is None
    assert projected['current_price_id'] is None
    assert projected['current_period_end'] == int(promo['expires_at'].timestamp())

    lapsed_pro = {
        'plan': 'unlimited_v2',
        'status': 'active',
        'stripe_subscription_id': 'sub_pro',
        'current_period_end': int((now - timedelta(seconds=1)).timestamp()),
    }
    assert effective_promo_subscription_payload(lapsed_pro, promo, now=now)['plan'] == 'plus'

    after_promo_end = effective_promo_subscription_payload(basic_after_cancel, promo, now=promo['expires_at'])
    assert after_promo_end == basic_after_cancel


@pytest.mark.parametrize('provision', [True, False])
def test_get_user_valid_subscription_restores_promo_in_single_firestore_read(monkeypatch, provision):
    now = datetime.now(timezone.utc)
    promo = _future_promo(now)
    client = _CountingFirestoreClient(
        {
            'users/owner': {
                'subscription': {
                    'plan': 'basic',
                    'status': 'active',
                    'stripe_subscription_id': 'sub_ended',
                    'current_period_end': int((now - timedelta(days=2)).timestamp()),
                },
                PROMO_FIELD: promo,
            }
        }
    )
    monkeypatch.setattr(users_db, 'lever_enabled', lambda *a: False)

    resolved = users_db.get_user_valid_subscription('owner', firestore_client=client, provision=provision)
    assert resolved is not None
    assert resolved.plan == PlanType.plus
    assert resolved.stripe_subscription_id is None
    assert resolved.current_price_id is None
    assert resolved.current_period_end == int(promo['expires_at'].timestamp())
    assert len(client.reads) == 1
    assert PROMO_FIELD in client.reads[0][1]

    raw_only = users_db.get_user_valid_subscription(
        'owner', firestore_client=client, provision=provision, include_promotions=False
    )
    assert raw_only is not None
    assert raw_only.plan == PlanType.basic


def test_get_user_valid_subscription_s4_cache_serializes_datetime_promo(monkeypatch):
    now = datetime.now(timezone.utc)
    promo = _future_promo(now)
    client = _CountingFirestoreClient(
        {
            'users/owner': {
                'subscription': {'plan': 'basic', 'status': 'active'},
                PROMO_FIELD: promo,
            }
        }
    )
    cached_store: dict[str, dict] = {}

    def fake_cached_read(family, uid, variant, fetch, **kwargs):
        key = f'{family}:{uid}:{variant}'
        if key not in cached_store:
            value = fetch()
            # Assert JSON-serializability (no raw DatetimeWithNanoseconds in Redis payload).
            import json

            json.dumps(value)
            assert kwargs['validate'](value)
            cached_store[key] = value
        return cached_store[key]

    monkeypatch.setattr(users_db, 'lever_enabled', lambda lever, uid: lever == 'subscription_cache')
    monkeypatch.setattr(users_db, 'cached_read', fake_cached_read)

    first = users_db.get_user_valid_subscription('owner', firestore_client=client, provision=True)
    second = users_db.get_user_valid_subscription('owner', firestore_client=client, provision=True)
    assert first is not None and first.plan == PlanType.plus
    assert second is not None and second.plan == PlanType.plus
    assert len(client.reads) == 1


def test_request_dedupe_user_snapshot_includes_subscription_promo(monkeypatch):
    reads = []

    class _Client:
        def collection(self, _name):
            return self

        def document(self, _uid):
            return self

        def get(self, fields):
            reads.append(fields)
            return _FakeDoc({PROMO_FIELD: {'plan': 'plus'}})

    monkeypatch.setattr(fsr_read_cache, 'lever_enabled', lambda *a: True)
    holder = fsr_read_cache.RequestReads()
    token = fsr_read_cache._request.set(holder)
    try:
        client = _Client()
        fsr_read_cache.user_snapshot('owner', client, ['subscription'])
        snap = fsr_read_cache.user_snapshot('owner', client, [PROMO_FIELD])
        assert snap.to_dict()[PROMO_FIELD] == {'plan': 'plus'}
        assert len(reads) == 1 and PROMO_FIELD in reads[0]
    finally:
        fsr_read_cache._request.reset(token)


def test_usage_units_resolves_unexpired_subscription_promo_over_basic(monkeypatch):
    now = datetime.now(timezone.utc)
    promo = _future_promo(now)
    client = Store({'users/owner': {'subscription': {'plan': 'basic'}, PROMO_FIELD: promo}})
    resolved = []
    monkeypatch.setattr(usage_units, 'read_usage_month', lambda c, p, db, ent: (resolved.append(ent) or [], []))

    usage_units.get_usage_units('owner', now, firestore_client=client)
    assert resolved[0]['plan_id'] == 'plus'

    client.docs['users/owner'][PROMO_FIELD]['expires_at'] = now - timedelta(seconds=1)
    usage_units.get_usage_units('owner', now, firestore_client=client)
    assert resolved[-1]['plan_id'] == 'basic'


def test_granted_plus_checkout_admitted_while_upgrade_rejected(monkeypatch):
    now = datetime.now(timezone.utc)
    granted_plus = Subscription(
        plan=PlanType.plus,
        status=SubscriptionStatus.active,
        current_period_start=int((now - timedelta(days=45)).timestamp()),
        current_period_end=int((now + timedelta(days=135)).timestamp()),
        stripe_subscription_id=None,
        current_price_id=None,
        cancel_at_period_end=False,
    )
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', 'price_pro_month')
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', 'price_pro_year')
    monkeypatch.setenv('NEW_BUYER_SINGLE_PLAN_ENABLED', 'true')
    monkeypatch.setattr(payment.users_db, 'get_user_subscription', lambda uid, **kw: granted_plus)
    monkeypatch.setattr(payment.users_db, 'get_user_valid_subscription', lambda uid, **kw: granted_plus)
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: None)
    monkeypatch.setattr(payment.play_subscriptions_db, 'is_play_customer', lambda uid: False)
    monkeypatch.setattr(payment.play_subscriptions_db, 'get_user_fields', lambda uid: {})
    monkeypatch.setattr(payment, 'play_client_refusal', lambda *a: None)
    monkeypatch.setattr(payment, '_new_buyer_checkout_currency', lambda *a: None)
    monkeypatch.setattr(payment, 'find_active_paid_subscription_for_user', lambda uid: None)
    create_mock = MagicMock(return_value=SimpleNamespace(url='https://checkout.stripe.test/pro', id='cs_pro'))
    monkeypatch.setattr(payment.stripe_utils, 'create_subscription_checkout_session', create_mock)

    with pytest.raises(HTTPException) as exc_info:
        payment.upgrade_subscription_endpoint(
            payment.UpgradeSubscriptionRequest(price_id='price_pro_month'), uid='grant_user'
        )
    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == 'No active Stripe subscription found to upgrade.'

    checkout_res = payment.create_checkout_session_endpoint(
        payment.CreateCheckoutRequest(price_id='price_pro_month'), uid='grant_user'
    )
    assert checkout_res == {'url': 'https://checkout.stripe.test/pro', 'session_id': 'cs_pro'}
    create_mock.assert_called_once()


@pytest.mark.parametrize('grant_id', [None, 'pi_org_grant'])
@pytest.mark.parametrize('stripe_status', ['active', 'trialing', 'past_due', 'unpaid', 'incomplete'])
def test_granted_plan_checkout_refused_when_stripe_has_live_sub_during_webhook_lag(
    monkeypatch, grant_id, stripe_status
):
    from utils import subscription as subscription_utils

    now = datetime.now(timezone.utc)
    granted = Subscription(
        plan=PlanType.plus,
        status=SubscriptionStatus.active,
        current_period_start=int((now - timedelta(days=45)).timestamp()),
        current_period_end=int((now + timedelta(days=135)).timestamp()),
        stripe_subscription_id=grant_id,
        current_price_id=None,
        cancel_at_period_end=False,
    )
    live_sub = MagicMock()
    live_sub.to_dict.return_value = {
        'id': 'sub_live_1',
        'status': stripe_status,
        'cancel_at_period_end': False,
        'metadata': {'uid': 'grant_user'},
    }
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', 'price_pro_month')
    monkeypatch.setenv('NEW_BUYER_SINGLE_PLAN_ENABLED', 'true')
    monkeypatch.setattr(payment.users_db, 'get_user_valid_subscription', lambda uid, **kw: granted)
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: 'cus_grant')
    monkeypatch.setattr(payment.play_subscriptions_db, 'get_user_fields', lambda uid: {})
    monkeypatch.setattr(
        subscription_utils.stripe.Subscription,
        'list',
        lambda **kw: SimpleNamespace(data=[live_sub]),
    )
    monkeypatch.setattr(
        subscription_utils.stripe.Subscription,
        'retrieve',
        lambda *a, **kw: pytest.fail('must not retrieve non-sub_ grant id'),
    )
    create_mock = MagicMock()
    monkeypatch.setattr(payment.stripe_utils, 'create_subscription_checkout_session', create_mock)

    with pytest.raises(HTTPException) as exc_info:
        payment.create_checkout_session_endpoint(
            payment.CreateCheckoutRequest(price_id='price_pro_month'), uid='grant_user'
        )
    assert exc_info.value.status_code == 400
    assert 'pending sync' in exc_info.value.detail
    create_mock.assert_not_called()


def test_granted_plan_checkout_fails_closed_when_stripe_unreachable_and_ignores_app_or_canceled_subs(monkeypatch):
    from utils import subscription as subscription_utils

    now = datetime.now(timezone.utc)
    granted = Subscription(
        plan=PlanType.plus,
        status=SubscriptionStatus.active,
        current_period_start=int((now - timedelta(days=45)).timestamp()),
        current_period_end=int((now + timedelta(days=135)).timestamp()),
        stripe_subscription_id=None,
    )
    monkeypatch.setattr(subscription_utils.users_db, 'get_user_valid_subscription', lambda uid, **kw: granted)
    monkeypatch.setattr(subscription_utils.users_db, 'get_stripe_customer_id', lambda uid: 'cus_grant')
    monkeypatch.setattr(subscription_utils.play_subscriptions_db, 'get_user_fields', lambda uid: {})
    monkeypatch.setattr(subscription_utils, 'configured_ladder_prices', lambda: set())
    monkeypatch.setattr(subscription_utils, 'find_active_paid_subscription_for_user', lambda uid: None)

    def boom(**kw):
        raise RuntimeError('stripe timeout')

    monkeypatch.setattr(subscription_utils.stripe.Subscription, 'list', boom)
    allowed, reason = subscription_utils.can_user_make_payment('grant_user', target_price_id='price_pro_month')
    assert allowed is False
    assert 'pending sync' in reason

    # Creator-app subscriptions and terminal canceled subs must not block Omi Pro checkout.
    app_sub = MagicMock()
    app_sub.to_dict.return_value = {
        'id': 'sub_app_1',
        'status': 'active',
        'metadata': {'uid': 'grant_user', 'app_id': 'app_creator'},
    }
    canceled_sub = MagicMock()
    canceled_sub.to_dict.return_value = {
        'id': 'sub_old',
        'status': 'canceled',
        'metadata': {'uid': 'grant_user'},
    }
    monkeypatch.setattr(
        subscription_utils.stripe.Subscription,
        'list',
        lambda **kw: SimpleNamespace(data=[app_sub, canceled_sub]),
    )
    allowed, _ = subscription_utils.can_user_make_payment('grant_user', target_price_id='price_pro_month')
    assert allowed is True


@pytest.mark.asyncio
async def test_stripe_terminal_delete_restores_unexpired_subscription_promo(monkeypatch):
    now = datetime.now(timezone.utc)
    now_ts = int(now.timestamp())
    promo = _future_promo(now)
    stored_pro = Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id='sub_pro_1',
        current_price_id='price_pro_month',
        current_period_start=now_ts - 30 * 86400,
        current_period_end=now_ts - 10,
    )
    writes: list[dict] = []
    telemetry: list[dict] = []

    monkeypatch.setattr(payment, '_deletion_webhook_blocks_entitlement', AsyncMock(return_value=False))
    monkeypatch.setattr(payment, 'record_subscription_event', lambda **kw: None)
    monkeypatch.setattr(payment.cancel_grace_reads, 'with_discounts', lambda obj: obj)
    monkeypatch.setattr(payment.late_subscription_event, 'guard_enabled', lambda: False)
    monkeypatch.setattr(payment.users_db, 'get_user_profile', lambda uid: {'uid': uid})
    monkeypatch.setattr(payment.users_db, 'get_existing_user_subscription', lambda uid: stored_pro)
    monkeypatch.setattr(payment.users_db, 'get_user_subscription_promo', lambda uid: promo)
    monkeypatch.setattr(payment.users_db, 'update_user_subscription', lambda uid, data, **kw: writes.append(data))
    monkeypatch.setattr(payment.users_db, 'clear_stripe_renewal_state', lambda uid, sub_id: None)
    monkeypatch.setattr(payment, 'find_active_paid_subscription_for_user', lambda uid: None)
    monkeypatch.setattr(payment, '_record_trial_decline_owner_state', AsyncMock())
    monkeypatch.setattr(payment, '_schedule_payment_recovery_notification', AsyncMock())
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', lambda uid: None)
    monkeypatch.setattr(payment, 'funded_processing_enabled', lambda uid: False)
    monkeypatch.setattr(
        'utils.observability.billing_webhook.schedule_billing_webhook_events',
        AsyncMock(side_effect=lambda *a, **kw: telemetry.append(kw)),
    )

    event = {
        'id': 'evt_del_1',
        'type': 'customer.subscription.deleted',
        'created': now_ts,
        'data': {
            'object': {
                'id': 'sub_pro_1',
                'status': 'canceled',
                'customer': 'cus_grant',
                'metadata': {'uid': 'grant_user'},
                'current_period_start': now_ts - 30 * 86400,
                'current_period_end': now_ts - 10,
                'items': {'data': [{'price': {'id': 'price_pro_month'}}]},
            },
            'previous_attributes': {'status': 'active'},
        },
    }

    await payment._handle_stripe_event(event)

    assert len(writes) == 1
    assert writes[0]['plan'] == PlanType.plus
    assert writes[0]['status'] == SubscriptionStatus.active
    assert writes[0]['stripe_subscription_id'] is None
    assert writes[0]['current_price_id'] is None
    assert writes[0]['cancel_at_period_end'] is False
    assert writes[0]['current_period_end'] == int(promo['expires_at'].timestamp())
    assert len(telemetry) == 1
    assert telemetry[0]['previous_paid_subscription_id'] == 'sub_pro_1'
    assert telemetry[0]['resulting_paid_subscription_id'] is None


@pytest.mark.asyncio
async def test_stripe_nonterminal_past_due_preserves_stripe_id_for_duplicate_checkout_guard(monkeypatch):
    now = datetime.now(timezone.utc)
    now_ts = int(now.timestamp())
    promo = _future_promo(now)
    stored_pro = Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id='sub_pro_1',
        current_price_id='price_pro_month',
        current_period_start=now_ts - 30 * 86400,
        current_period_end=now_ts - 10,
    )
    writes: list[dict] = []
    recovery_calls: list[Subscription] = []

    monkeypatch.setattr(payment, '_deletion_webhook_blocks_entitlement', AsyncMock(return_value=False))
    monkeypatch.setattr(payment, 'record_subscription_event', lambda **kw: None)
    monkeypatch.setattr(payment.cancel_grace_reads, 'with_discounts', lambda obj: obj)
    monkeypatch.setattr(payment.late_subscription_event, 'guard_enabled', lambda: False)
    monkeypatch.setattr(payment.users_db, 'get_user_profile', lambda uid: {'uid': uid})
    monkeypatch.setattr(payment.users_db, 'get_existing_user_subscription', lambda uid: stored_pro)
    monkeypatch.setattr(payment.users_db, 'get_user_subscription_promo', lambda uid: promo)
    monkeypatch.setattr(payment.users_db, 'update_user_subscription', lambda uid, data, **kw: writes.append(data))
    monkeypatch.setattr(payment, 'find_active_paid_subscription_for_user', lambda uid: None)
    monkeypatch.setattr(payment, '_record_trial_decline_owner_state', AsyncMock())
    monkeypatch.setattr(
        payment,
        '_schedule_payment_recovery_notification',
        AsyncMock(side_effect=lambda bg, uid, obj, prev, sub, *rest: recovery_calls.append(sub)),
    )
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', lambda uid: None)
    monkeypatch.setattr(payment, 'funded_processing_enabled', lambda uid: False)
    monkeypatch.setattr('utils.observability.billing_webhook.schedule_billing_webhook_events', AsyncMock())

    event = {
        'id': 'evt_past_due_1',
        'type': 'customer.subscription.updated',
        'created': now_ts,
        'data': {
            'object': {
                'id': 'sub_pro_1',
                'status': 'past_due',
                'customer': 'cus_grant',
                'metadata': {'uid': 'grant_user'},
                'current_period_start': now_ts - 30 * 86400,
                'current_period_end': now_ts - 10,
                'items': {'data': [{'price': {'id': 'price_pro_month'}}]},
            },
            'previous_attributes': {'status': 'active'},
        },
    }

    await payment._handle_stripe_event(event)

    assert len(writes) == 1
    # Commercial row keeps the nonterminal Stripe subscription id so duplicate checkout is refused (409),
    # while read-time projection still serves the unexpired subscription_promo Plus floor.
    assert writes[0]['plan'] == PlanType.basic
    assert writes[0]['stripe_subscription_id'] == 'sub_pro_1'
    assert len(recovery_calls) == 1
    assert recovery_calls[0].stripe_subscription_id == 'sub_pro_1'


@pytest.mark.asyncio
async def test_cancel_grace_end_restores_unexpired_subscription_promo(monkeypatch):
    now = datetime.now(timezone.utc)
    promo = _future_promo(now)
    current = Subscription(
        plan=PlanType.unlimited_v2,
        status=SubscriptionStatus.active,
        stripe_subscription_id='sub_pro_1',
        current_period_end=int((now + timedelta(days=20)).timestamp()),
        cancel_at_period_end=True,
    )
    basic = Subscription(plan=PlanType.basic, status=SubscriptionStatus.active, stripe_subscription_id='sub_pro_1')
    writes: list[dict] = []

    monkeypatch.setattr(payment.users_db, 'get_user_subscription_promo', lambda uid: promo)

    def fake_update(uid, data, *, expected_stripe_grace=None):
        assert expected_stripe_grace is current
        writes.append(data)
        return 'applied'

    monkeypatch.setattr(payment.users_db, 'update_user_subscription', fake_update)
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', lambda uid: None)

    result = await payment._write_cancel_grace_end(
        {'type': 'charge.refunded', 'data': {'object': {'id': 'ch_1'}}},
        'grant_user',
        {'id': 'sub_pro_1'},
        current,
        basic,
    )
    assert result == {'status': 'success'}
    assert len(writes) == 1
    assert writes[0]['plan'] == PlanType.plus
    assert writes[0]['stripe_subscription_id'] is None
    assert writes[0]['current_period_end'] == int(promo['expires_at'].timestamp())


def test_play_revoke_restores_unexpired_subscription_promo(monkeypatch):
    now = datetime.now(timezone.utc)
    promo = _future_promo(now)
    play_sub = Subscription(plan=PlanType.unlimited_v2, status=SubscriptionStatus.active, provider='play')
    writes: list[dict] = []

    monkeypatch.setattr(play_billing.play_db, 'get_user_pointer', lambda uid: 'tok_hash')
    monkeypatch.setattr(play_billing.users_db, 'get_user_subscription', lambda uid: play_sub)
    monkeypatch.setattr(play_billing.users_db, 'get_user_subscription_promo', lambda uid: promo)
    monkeypatch.setattr(play_billing.users_db, 'update_user_subscription', lambda uid, data: writes.append(data))
    monkeypatch.setattr(play_billing.redis_db, 'set_credits_invalidation_signal', lambda uid: None)

    assert play_billing._revoke('grant_user', 'tok_hash') is True
    assert len(writes) == 1
    assert writes[0]['plan'] == PlanType.plus
    assert writes[0]['stripe_subscription_id'] is None
    assert writes[0]['current_period_end'] == int(promo['expires_at'].timestamp())

    # Expired promo falls back to basic.
    writes.clear()
    monkeypatch.setattr(
        play_billing.users_db,
        'get_user_subscription_promo',
        lambda uid: {**promo, 'expires_at': now - timedelta(seconds=1)},
    )
    assert play_billing._revoke('grant_user', 'tok_hash') is True
    assert writes[0]['plan'] == PlanType.basic


def test_play_hold_revoke_then_recovery_and_repurchase_with_active_promo(monkeypatch):
    now = datetime.now(timezone.utc)
    now_ts = int(now.timestamp())
    promo = _future_promo(now)
    state_box: dict[str, Subscription | str] = {
        'row': Subscription(
            plan=PlanType.unlimited_v2,
            status=SubscriptionStatus.active,
            provider='play',
            current_period_end=now_ts + 86400,
        ),
        'pointer': 'tok_1',
    }
    grants: list[str] = []

    monkeypatch.setattr(play_billing, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(play_billing.play_db, 'get_user_pointer', lambda uid: state_box['pointer'])
    monkeypatch.setattr(play_billing.play_db, 'get_user_fields', lambda uid: {})
    monkeypatch.setattr(play_billing.play_db, 'set_user_fields', lambda uid, fields: None)
    monkeypatch.setattr(play_billing.users_db, 'get_user_subscription', lambda uid: state_box['row'])
    monkeypatch.setattr(play_billing.users_db, 'get_user_valid_subscription', lambda uid: state_box['row'])
    monkeypatch.setattr(play_billing.users_db, 'get_user_subscription_promo', lambda uid: promo)
    monkeypatch.setattr(play_billing.users_db, 'get_stripe_customer_id', lambda uid: None)
    monkeypatch.setattr(play_billing.redis_db, 'set_credits_invalidation_signal', lambda uid: None)
    monkeypatch.setattr(play_billing.conversations_db, 'unlock_all_conversations', lambda uid: None)
    monkeypatch.setattr(play_billing.memories_db, 'unlock_all_memories', lambda uid: None)
    monkeypatch.setattr(play_billing.action_items_db, 'unlock_all_action_items', lambda uid: None)
    monkeypatch.setattr(play_billing, 'clear_fair_use_on_upgrade', lambda uid: None)

    def save_row(uid, data):
        state_box['row'] = Subscription.model_validate(data)

    monkeypatch.setattr(play_billing.users_db, 'update_user_subscription', save_row)

    def fake_grant(uid, state, token_hash):
        grants.append(token_hash)
        sub = play_billing.play_subscription(state, now_ts)
        state_box['pointer'] = token_hash
        state_box['row'] = sub
        return sub

    monkeypatch.setattr(play_billing, '_grant', fake_grant)
    publisher = SimpleNamespace(acknowledge=lambda *a: None)

    # 1. Play goes ON_HOLD -> _revoke restores the unexpired promo Plus row (no Stripe ID).
    on_hold = play_billing.PlayState(
        state='SUBSCRIPTION_STATE_ON_HOLD',
        product_id='omi_pro',
        base_plan_id='monthly',
        offer_id=None,
        start=now_ts - 86400,
        expiry=now_ts - 10,
        auto_renewing=True,
        acknowledged=True,
        obfuscated_account_id='acct',
        linked_token=None,
        test_purchase=False,
    )
    assert play_billing._settle('grant_user', 'tok_1', on_hold, 'raw_1', publisher, fresh=False) == 'revoked'
    assert state_box['row'].plan == PlanType.plus
    assert state_box['row'].stripe_subscription_id is None

    # 2. Payment recovers on the same Play token -> must grant Play Pro, NOT stripe_conflict.
    recovered = play_billing.PlayState(
        state='SUBSCRIPTION_STATE_ACTIVE',
        product_id='omi_pro',
        base_plan_id='monthly',
        offer_id=None,
        start=now_ts - 86400,
        expiry=now_ts + 30 * 86400,
        auto_renewing=True,
        acknowledged=True,
        obfuscated_account_id='acct',
        linked_token=None,
        test_purchase=False,
    )
    assert play_billing._settle('grant_user', 'tok_1', recovered, 'raw_1', publisher, fresh=False) == 'active'
    assert state_box['row'].plan == PlanType.unlimited_v2
    assert state_box['row'].provider == 'play'

    # 3. Play expires -> restores promo Plus again; then a NEW Play token repurchases cleanly (not not_current / 409).
    expired = play_billing.PlayState(
        state='SUBSCRIPTION_STATE_EXPIRED',
        product_id='omi_pro',
        base_plan_id='monthly',
        offer_id=None,
        start=now_ts - 60 * 86400,
        expiry=now_ts - 10,
        auto_renewing=False,
        acknowledged=True,
        obfuscated_account_id='acct',
        linked_token=None,
        test_purchase=False,
    )
    assert play_billing._settle('grant_user', 'tok_1', expired, 'raw_1', publisher, fresh=False) == 'revoked'
    assert state_box['row'].plan == PlanType.plus
    fresh_purchase = play_billing.PlayState(
        state='SUBSCRIPTION_STATE_ACTIVE',
        product_id='omi_pro',
        base_plan_id='monthly',
        offer_id=None,
        start=now_ts,
        expiry=now_ts + 30 * 86400,
        auto_renewing=True,
        acknowledged=False,
        obfuscated_account_id='acct',
        linked_token=None,
        test_purchase=False,
    )
    assert play_billing._settle('grant_user', 'tok_2', fresh_purchase, 'raw_2', publisher, fresh=True) == 'active'
    assert grants == ['tok_1', 'tok_2']
    assert state_box['row'].plan == PlanType.unlimited_v2
    assert state_box['row'].provider == 'play'


def test_s4_subscription_cache_rejects_malformed_nested_subscription_payload(monkeypatch):
    now = datetime.now(timezone.utc)
    promo = _future_promo(now)
    client = _CountingFirestoreClient(
        {
            'users/owner': {
                'subscription': {'plan': 'basic', 'status': 'active'},
                PROMO_FIELD: promo,
            }
        }
    )

    def fake_cached_read(family, uid, variant, fetch, **kwargs):
        corrupt = {'subscription': {'plan': 'not-a-plan'}, 'promo': None}
        try:
            is_valid = kwargs['validate'](corrupt)
        except Exception:
            is_valid = False
        assert is_valid is False
        return fetch()

    monkeypatch.setattr(users_db, 'lever_enabled', lambda lever, uid: lever == 'subscription_cache')
    monkeypatch.setattr(users_db, 'cached_read', fake_cached_read)

    resolved = users_db.get_user_valid_subscription('owner', firestore_client=client, provision=True)
    assert resolved is not None and resolved.plan == PlanType.plus
    assert len(client.reads) == 1
