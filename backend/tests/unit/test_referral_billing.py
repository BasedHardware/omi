"""Exercise referral credits and billing writers on the same transactional account."""

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import Request
from google.api_core.exceptions import DeadlineExceeded

from config import pro_referral as program, summary_guarantee
from config.subscription_promo import effective_promo_subscription_payload
from database import go_paid_release, shopify_prepaid_grants as shop, stripe_checkout, users
from database.firestore_read_scope import budget_firestore_rpc, request_read_budget
from models.stripe_subscription_write import StripeSubscriptionWrite
from models.users import Subscription
from routers import payment, users as user_routes
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument
from tests.unit.test_referrals import env  # noqa: F401
from utils import play_billing as play, referrals, subscription_state_machine


@pytest.fixture
def bob(monkeypatch, env):
    env.db.project = 'demo-qa'
    env.db._database = 'test'
    monkeypatch.setattr(users, 'db', env.db)
    monkeypatch.setattr(users, 'get_data_plane_firestore_client', lambda: env.db)
    monkeypatch.setattr(users, 'invalidate_subscription', lambda uid: None)
    monkeypatch.setattr(users, 'first_week_enabled', lambda: True)
    monkeypatch.setattr(users, 'get_firestore_client', lambda: env.db)
    return env.db.rows['users', 'bob']


def releases(env):
    return sorted(row['uid'] for key, row in env.db.rows.items() if key[0] == go_paid_release.COLLECTION)


@pytest.fixture(params=['stripe', 'play'])
def fallback(request, bob, monkeypatch):
    if request.param == 'stripe':

        def write():
            snapshot = {'id': 'old', 'status': 'canceled'}
            terminal = subscription_state_machine.project_subscription(snapshot, None, payment.get_basic_plan_limits())
            target = payment._promo_fallback_subscription('bob', int(time.time())) or terminal
            payload = payment._subscription_write_data(target, snapshot)
            previous = Subscription(**bob['subscription']) if 'subscription' in bob else None
            guard = StripeSubscriptionWrite(previous, None, None)
            assert users.update_user_subscription('bob', payload, stripe_write=guard) == 'applied'

        return write
    monkeypatch.setattr(play.play_db, 'get_user_pointer', lambda uid: 'token')
    monkeypatch.setattr(users, 'get_user_subscription', lambda uid: Subscription(provider='play'))
    monkeypatch.setattr(play.redis_db, 'set_credits_invalidation_signal', lambda uid: None)

    def revoke():
        assert play._revoke('bob', 'token')

    return revoke


def claim_referral(bob):
    assert referrals.apply('bob', inviter='alice')
    promo = bob['subscription_promo']
    if promo['source'] == program.PROGRAM:
        promo['granted_at'] -= 60
        promo['expires_at'] -= 60


def claim_shopify(env, monkeypatch):
    monkeypatch.setattr(shop, 'writing', lambda *args: nullcontext())
    env.db.rows[shop.COLLECTION, 'order'] = {'status': 'unclaimed', 'days': 30}
    assert shop.claim_grant('order', 'bob', method='auto_email', firestore_client=env.db)[0] == shop.CLAIMED


@pytest.mark.parametrize('shopify_first', [False, True])
def test_fallback_after_both_claim_orders_then_refund(env, bob, monkeypatch, fallback, shopify_first):
    if shopify_first:
        claim_shopify(env, monkeypatch)
        claim_referral(bob)
    else:
        claim_referral(bob)
        claim_shopify(env, monkeypatch)
    fallback()
    assert (
        effective_promo_subscription_payload(bob['subscription'], bob['subscription_promo'])['plan'] == 'unlimited_v2'
    )
    assert bob['subscription']['plan'] == 'basic'
    assert bob['subscription_promo']['shopify_grant_id'] == 'order'
    for _ in range(2):
        shop.revoke_grant('order', firestore_client=env.db)
    assert effective_promo_subscription_payload(bob['subscription'], bob['subscription_promo'])['plan'] == 'basic'
    remaining = bob[program.CREDIT]['seconds']
    if shopify_first:
        assert remaining == program.MONTH
    else:
        assert 0 < remaining <= program.MONTH - 60
    referrals.apply('bob', settled_stripe_id='old')
    promo = bob['subscription_promo']
    assert promo['expires_at'] - promo['granted_at'] == remaining
    assert bob[program.CREDIT]['seconds'] == 0
    assert program.credit_patch(bob, promo['expires_at'] + 1, settled_stripe_id='old') == ({}, [])


def test_first_purchase_after_fallback_keeps_first_week(env, bob, monkeypatch, fallback):
    claim_referral(bob)
    fallback()
    assert bob['subscription']['plan'] == 'basic'
    assert (
        effective_promo_subscription_payload(bob['subscription'], bob['subscription_promo'])['plan'] == 'unlimited_v2'
    )
    assert bob[program.CREDIT]['seconds'] == 0 and 'paid_since' not in bob
    check_first_purchase(bob, monkeypatch)


def test_first_purchase_after_shopify_refund(env, bob, monkeypatch, fallback):
    claim_referral(bob)
    claim_shopify(env, monkeypatch)
    fallback()
    for _ in range(2):
        shop.revoke_grant('order', firestore_client=env.db)
    referrals.apply('bob', settled_stripe_id='old')
    check_first_purchase(bob, monkeypatch)


def check_first_purchase(bob, monkeypatch):
    now = int(time.time())
    paid = Subscription(
        plan='unlimited_v2',
        stripe_subscription_id='new',
        current_period_start=now,
        current_period_end=now + program.MONTH,
    )
    users.update_user_subscription(
        'bob', payment._subscription_write_data(paid, {'status': 'active', 'current_period_start': now})
    )
    assert bob['paid_since'] == now
    monkeypatch.setenv(summary_guarantee.FIRST_WEEK_ENABLED_ENV, 'true')
    monkeypatch.setattr(
        users,
        'get_existing_user_subscription_and_fields_cached',
        lambda uid, fields: (Subscription(**bob['subscription']), bob),
    )
    assert users.first_week_stamp_for('bob', now)['paid_since'] == now


def test_rotated_owner_keeps_promo_until_expiry_without_commercial_copy(bob, monkeypatch, fallback):
    claim_referral(bob)
    monkeypatch.delenv('PRO_REFERRAL_QA_UIDS')
    promo = bob['subscription_promo'].copy()
    assert not referrals.apply('bob')
    assert 'subscription' not in bob and 'paid_since' not in bob
    fallback()
    assert bob['subscription_promo'] == promo
    assert bob['subscription']['plan'] == 'basic' and 'paid_since' not in bob
    for offset, plan in [(-1, 'unlimited_v2'), (0, 'basic')]:
        at = datetime.fromtimestamp(promo['expires_at'] + offset, timezone.utc)
        assert effective_promo_subscription_payload(bob['subscription'], promo, now=at)['plan'] == plan
    # A later partner grant on this same profile is also read-time access only.
    bob['subscription_promo'] = {'plan': 'plus', 'source': 'partner', 'expires_at': promo['expires_at'] + 60}
    fallback()
    assert bob['subscription']['plan'] == 'basic' and 'paid_since' not in bob


def test_provider_fallback_distinguishes_participation_from_qa_membership(bob, monkeypatch, fallback):
    promo = {'plan': 'plus', 'source': 'partner', 'expires_at': int(time.time()) + 300}
    for pair in ('alice,bob', ''):
        monkeypatch.setenv('PRO_REFERRAL_QA_UIDS', pair)
        for state, plan in [
            ({}, 'plus'),
            ({'referral': {'program': 'omi_pro_month_v1'}}, 'plus'),
            ({'referral': {'program': program.PROGRAM}}, 'basic'),
            ({program.CREDIT: {'seconds': 0}}, 'basic'),
            ({'referral_pending': ['pending']}, 'basic'),
            ({'referral_rewards': [1]}, 'basic'),
            ({'subscription_promo': {**promo, 'source': program.PROGRAM}}, 'basic'),
        ]:
            bob.clear()
            bob.update({'subscription_promo': promo, **state})
            fallback()
            assert bob['subscription']['plan'] == plan


def test_shopify_clock_at_entry_except_qa_after_profile_read(env, bob, monkeypatch):
    monkeypatch.setattr(shop, 'writing', lambda *args: nullcontext())
    original = StrictFirestoreDocument.get
    start = datetime.now(timezone.utc).replace(microsecond=0)
    later = start + timedelta(seconds=10)

    def read(ref, *args, **kwargs):
        nonlocal clock
        result = original(ref, *args, **kwargs)
        if ref.path == ('users', 'bob'):
            clock = later
        return result

    monkeypatch.setattr(StrictFirestoreDocument, 'get', read)
    monkeypatch.setattr(shop, 'datetime', SimpleNamespace(now=lambda tz: clock))
    for pair, qa in [('alice,bob', True), ('alice,carol', False), ('', False)]:
        clock = start
        monkeypatch.setenv('PRO_REFERRAL_QA_UIDS', pair)
        bob.clear()
        env.db.rows[shop.COLLECTION, 'order'] = {'status': 'unclaimed', 'days': 30}
        if qa:
            patch, _ = program.credit_patch({}, int(start.timestamp()), 'friend')
            bob.update(patch)
        else:
            bob['subscription'] = {'plan': 'plus', 'current_period_end': int(start.timestamp()) + 5}
        outcome, _ = shop.claim_grant('order', 'bob', method='manual', firestore_client=env.db)
        if qa:
            assert outcome == shop.CLAIMED
            assert bob[program.CREDIT]['seconds'] == program.MONTH - 10
        else:
            assert outcome == shop.HAS_PLAN
            assert env.db.rows[shop.COLLECTION, 'order']['status'] == 'unclaimed'


def test_both_activations_owe_go_release_once(env, bob):
    bob['subscription'] = {'plan': 'plus', 'current_period_end': int(time.time()) + 3600}
    assert referrals.apply('bob', inviter='alice')
    assert not releases(env)
    referrals.apply('alice')
    referrals.apply('alice')
    assert releases(env) == ['alice']
    bob['subscription'] = {'plan': 'basic'}
    referrals.apply('bob')
    referrals.apply('bob')
    assert releases(env) == ['alice', 'bob']


@pytest.mark.parametrize('method,elapsed', [('manual', 60), ('auto_email', 60), ('auto_email', -3)])
async def test_outstanding_purchase_banks_only_unused_referral(env, bob, monkeypatch, method, elapsed):
    monkeypatch.setattr(shop, 'writing', lambda *args: nullcontext())
    env.db.rows[shop.COLLECTION, 'order'] = {'status': 'unclaimed', 'days': 30}
    assert referrals.apply('bob', inviter='alice')
    now = bob['subscription_promo']['granted_at'] + elapsed
    unused = program.MONTH - max(0, elapsed)

    def claim():
        return shop.claim_grant(
            'order', 'bob', method=method, now=datetime.fromtimestamp(now, timezone.utc), firestore_client=env.db
        )[0]

    if method == 'auto_email':

        async def auto_claim(uid):
            return claim() == shop.CLAIMED

        monkeypatch.setattr(user_routes.shopify_grant_config, 'mode', lambda: 'on')
        monkeypatch.setattr(user_routes, 'get_user_subscription_promo', users.get_user_subscription_promo)
        monkeypatch.setattr(user_routes.shopify_prepaid_grants, 'auto_claim_for_user', auto_claim)
        response = SimpleNamespace(subscription=Subscription(plan='unlimited_v2'))
        assert await user_routes._auto_claim_shopify_grant('bob', response)
    else:
        assert claim() == shop.CLAIMED
    assert claim() == shop.ALREADY_MINE
    assert bob['subscription_promo']['shopify_grant_id'] == 'order'
    assert bob[program.CREDIT]['seconds'] == unused
    assert program.credit_patch(bob, now + 10) == ({}, [])
    resumed, roles = program.credit_patch(bob, now + program.MONTH + 1)
    assert not roles
    assert resumed['subscription_promo']['expires_at'] == now + program.MONTH + 1 + unused


async def test_past_due_basic_needs_terminal_snapshot_for_same_subscription(env, bob, monkeypatch):
    snapshot = {'id': 'sub', 'status': 'past_due'}
    basic = subscription_state_machine.project_subscription(snapshot, None, payment.get_basic_plan_limits())
    users.update_user_subscription('bob', payment._subscription_write_data(basic, snapshot))
    assert bob['subscription']['plan'] == 'basic'
    assert referrals.apply('bob', inviter='alice')
    monkeypatch.setattr(user_routes.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.setattr(user_routes, 'is_marketplace_reviewer', lambda uid: False)
    monkeypatch.setattr(user_routes, 'get_user_subscription', lambda uid: basic)

    class ReadComplete(Exception):
        pass

    def stop_after_reconciliation(uid):
        raise ReadComplete

    async def reconcile(uid, subscription, *, stripe_snapshot):
        stripe_snapshot.update(snapshot)

    monkeypatch.setattr(user_routes, 'get_user_valid_subscription', stop_after_reconciliation)
    monkeypatch.setattr(user_routes, 'reconcile_basic_plan_with_stripe', reconcile)
    for status, sid in [('past_due', 'sub'), ('unpaid', 'sub'), ('canceled', 'old'), ('canceled', 'sub')]:
        assert 'subscription_promo' not in bob and not releases(env)
        snapshot.update(status=status, id=sid)
        with pytest.raises(ReadComplete):
            await user_routes._user_subscription_response('bob', None, None, {}, None)
    assert releases(env) == ['bob']


def test_missing_end_requires_repair_then_redeems(env, bob):
    bob['subscription'] = {'plan': 'plus'}
    assert referrals.apply('bob', inviter='alice')
    assert bob[program.CREDIT]['needs_period_repair'] and not releases(env)
    users.update_user_subscription('bob', {'plan': 'plus', 'current_period_end': int(time.time()) - 1})
    referrals.apply('bob')
    assert 'needs_period_repair' not in bob[program.CREDIT]
    assert bob['subscription_promo']['status'] == 'active'


def test_first_week_checkout_then_renewal_and_grace_are_fenced(env, bob):
    now = int(time.time())
    assert referrals.apply('bob', inviter='alice')
    bob[stripe_checkout.FIELD] = {'token': 'winner', 'lease_until': datetime.now(timezone.utc) + timedelta(minutes=1)}
    paid = Subscription(
        plan='unlimited_v2', stripe_subscription_id='sub', current_period_start=now, current_period_end=now + 3000
    )
    payload = payment._subscription_write_data(paid, {'status': 'active', 'current_period_start': now})
    with pytest.raises(stripe_checkout.CheckoutBusy):
        users.update_user_subscription('bob', payload, checkout_token='loser')
    assert bob[program.CREDIT]['seconds'] == 0
    users.update_user_subscription('bob', payload, checkout_token='winner', checkout_customer='customer')
    assert bob['paid_since'] == now and bob['stripe_customer_id'] == 'customer'
    balance = bob[program.CREDIT]['seconds']
    assert 0 < balance <= program.MONTH and bob['subscription_promo']['status'] == 'paused'
    bob['stripe_renewal_state'] = {'subscription_id': 'sub', 'cancel_at_period_end': True}
    renewed = paid.model_copy(update={'current_period_end': now + 6000})
    stale = StripeSubscriptionWrite(paid, None, 'customer')
    assert users.update_user_subscription('bob', renewed.model_dump(), stripe_write=stale) == 'changed'
    current = StripeSubscriptionWrite(paid.model_copy(update={'cancel_at_period_end': True}), None, 'customer')
    assert users.update_user_subscription('bob', renewed.model_dump(), stripe_write=current) == 'applied'
    basic = Subscription().model_dump()
    assert users.update_user_subscription('bob', basic, expected_stripe_grace=paid) == 'changed'
    referrals.apply('bob')
    assert bob[program.CREDIT]['seconds'] == balance and bob['paid_since'] == now
    assert users.update_user_subscription('bob', basic, expected_stripe_grace=renewed) == 'applied'
    referrals.apply('bob')
    assert bob[program.CREDIT]['seconds'] == 0 and bob['subscription_promo']['status'] == 'active'
    assert len([e for e in env.events if e['event'] == 'Referral Pro Granted']) == 1


def test_purchase_cannot_replace_trial_during_referral(env, bob, monkeypatch):
    monkeypatch.setattr(shop, 'writing', lambda *args: nullcontext())
    env.db.rows[shop.COLLECTION, 'order'] = {'status': 'unclaimed', 'days': 30}
    assert referrals.apply('bob', inviter='alice')
    bob['stripe_customer_id'] = 'customer'
    trial = {'customer': 'customer', 'id': 'trial', 'trial_end': int(time.time()) + 600}
    outcome, _ = shop.claim_grant('order', 'bob', method='auto_email', trial=trial, firestore_client=env.db)
    assert outcome == shop.HAS_PLAN
    assert env.db.rows[shop.COLLECTION, 'order']['status'] == 'unclaimed'
    assert bob['subscription_promo']['source'] == program.PROGRAM


async def test_pending_read_deadline_preserves_subscription_refresh_budget(env, monkeypatch):
    request = Request({'type': 'http', 'headers': []})
    budget = user_routes.billing_read_budget(request, 'user_subscription')
    monkeypatch.setattr(user_routes, 'billing_read_budget', lambda *args: budget)
    monkeypatch.setattr(user_routes.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.setattr(user_routes, 'is_marketplace_reviewer', lambda uid: False)
    monkeypatch.setattr(user_routes, 'get_user_subscription', lambda uid: Subscription())
    monkeypatch.setattr(user_routes, 'reconcile_basic_plan_with_stripe', AsyncMock())
    monkeypatch.setattr(user_routes, 'get_user_valid_subscription', lambda uid: Subscription())
    monkeypatch.setattr(user_routes, '_read_subscription_usage', lambda *args: {'words_transcribed': 42})
    monkeypatch.setattr(user_routes, 'get_paid_plan_definitions', lambda: [])
    monkeypatch.setattr(user_routes, 'should_hide_subscription_ui', lambda *args: False)
    monkeypatch.setattr(user_routes, '_never_subscribed', lambda uid: True)
    phone = SimpleNamespace(to_client_dict=lambda: {'has_access': False, 'is_paid': False})
    monkeypatch.setattr(user_routes, 'get_phone_call_quota_snapshot', lambda uid: phone)
    chat = dict(limit=10, used=1, unit='questions', allowed=True, reset_at=None)
    monkeypatch.setattr(user_routes, 'get_chat_quota_snapshot', lambda uid, platform: chat)
    monkeypatch.setattr(user_routes.shopify_grant_config, 'mode', lambda: 'off')
    monkeypatch.setattr(user_routes, '_attach_subscription_allowance', lambda *args: None)
    monkeypatch.setattr(user_routes, '_subscription_screen_vectors', AsyncMock(return_value=False))
    monkeypatch.setattr(user_routes, 'attach_subscription_batch_held_audio', AsyncMock())
    seen = []

    @budget_firestore_rpc
    def deadline(ref, *, field_paths, timeout, retry):
        seen.append((field_paths, request_read_budget.get(), timeout))
        raise DeadlineExceeded('pending read')

    monkeypatch.setattr(StrictFirestoreDocument, 'get', deadline)
    response = await user_routes.get_user_subscription_endpoint(request, 'alice', None, None, None)
    assert response.subscription.plan == 'basic' and response.words_transcribed_used == 42
    assert len(seen) == 1
    fields, isolated, timeout = seen[0]
    assert fields == ['referral_pending'] and 0 < timeout <= 2
    assert isolated is not budget and isolated.exhaustion_reason == 'deadline'
    assert not budget.truncated and budget.docs_scanned == 0
