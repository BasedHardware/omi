"""Exercise referral credits and billing writers on the same transactional account."""

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import time
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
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
    monkeypatch.setenv(summary_guarantee.FIRST_WEEK_ENABLED_ENV, 'true')
    monkeypatch.setattr(shop, 'writing', lambda *args: nullcontext())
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


def test_first_purchase_after_fallback_keeps_first_week(env, bob, monkeypatch, fallback):
    claim_referral(bob)
    fallback()
    assert bob['subscription']['plan'] == 'basic'
    assert (
        effective_promo_subscription_payload(bob['subscription'], bob['subscription_promo'])['plan'] == 'unlimited_v2'
    )
    assert bob[program.CREDIT]['seconds'] == 0 and 'paid_since' not in bob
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
    # An unrelated promo still follows the ordinary provider fallback on this profile.
    bob['subscription_promo'] = {'plan': 'plus', 'source': 'partner', 'expires_at': promo['expires_at'] + 60}
    fallback()
    assert bob['subscription']['plan'] == 'plus'


def test_shopify_clock_at_entry_except_qa_after_profile_read(env, bob, monkeypatch):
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

        monkeypatch.setenv(user_routes.shopify_grant_config.ENV, 'on')
        monkeypatch.setattr(user_routes.shopify_prepaid_grants, 'auto_claim_for_user', auto_claim)
        await referrals.reconcile('bob', check_shopify=True)
    else:
        assert claim() == shop.CLAIMED
    assert claim() == shop.ALREADY_MINE
    assert bob['subscription_promo']['shopify_grant_id'] == 'order'
    assert bob[program.CREDIT]['seconds'] == unused
    assert program.credit_patch(bob, now + 10) == ({}, [])
    resumed, roles = program.credit_patch(bob, now + program.MONTH + 1)
    assert not roles
    assert resumed['subscription_promo']['expires_at'] == now + program.MONTH + 1 + unused


@pytest.fixture
def refresh(env, monkeypatch):
    env.client.app.include_router(user_routes.router)
    env.client.app.dependency_overrides[user_routes.auth.get_current_user_uid_no_byok_validation] = lambda: env.uid
    monkeypatch.setattr(user_routes.users_db, 'is_byok_active', lambda uid: False)
    monkeypatch.delenv('MARKETPLACE_APP_REVIEWERS', raising=False)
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
    monkeypatch.setenv(user_routes.shopify_grant_config.ENV, 'off')
    monkeypatch.setattr(user_routes, '_attach_subscription_allowance', lambda *args: None)
    monkeypatch.setattr(user_routes, '_subscription_screen_vectors', AsyncMock(return_value=False))
    monkeypatch.setattr(user_routes, 'attach_subscription_batch_held_audio', AsyncMock())
    return lambda: env.client.get('/v1/users/me/subscription')


@pytest.mark.parametrize('lookup', ['pending', 'promo'])
def test_subscription_returns_before_referral_lookup(refresh, monkeypatch, lookup):
    if lookup == 'promo':
        monkeypatch.setenv(user_routes.shopify_grant_config.ENV, 'on')
        monkeypatch.setattr(user_routes, 'get_user_valid_subscription', lambda uid: Subscription(plan='unlimited_v2'))
    with monkeypatch.context() as disabled:
        disabled.delenv('PRO_REFERRAL_QA_UIDS')
        baseline = refresh()
    assert baseline.status_code == 200
    started, release, failed = Event(), Event(), Event()
    monkeypatch.setattr(referrals, 'record_fallback', lambda **kwargs: failed.set())
    seen = []

    @budget_firestore_rpc
    def deadline(ref, *args, **kwargs):
        seen.append(request_read_budget.get())
        started.set()
        release.wait(4)
        raise DeadlineExceeded('optional lookup')

    if lookup == 'pending':
        monkeypatch.setattr(StrictFirestoreDocument, 'get', deadline)
    else:
        monkeypatch.setattr(users, 'user_snapshot', deadline)
    try:
        start = time.monotonic()
        response = refresh()
        elapsed = time.monotonic() - start
        assert response.status_code == baseline.status_code and response.content == baseline.content
        assert elapsed < 1
        assert started.wait(2) and seen == [None]
    finally:
        release.set()
    assert failed.wait(2)


def test_past_due_basic_needs_terminal_snapshot_for_same_subscription(env, bob, refresh, monkeypatch):
    env.uid = 'bob'
    snapshot = {'id': 'sub', 'status': 'past_due'}
    basic = subscription_state_machine.project_subscription(snapshot, None, payment.get_basic_plan_limits())
    users.update_user_subscription('bob', payment._subscription_write_data(basic, snapshot))
    assert bob['subscription']['plan'] == 'basic'
    assert referrals.apply('bob', inviter='alice')
    monkeypatch.setattr(user_routes, 'get_user_subscription', lambda uid: basic)
    monkeypatch.setattr(user_routes, 'get_user_valid_subscription', users.get_user_valid_subscription)

    async def reconcile(uid, subscription, *, stripe_snapshot):
        stripe_snapshot.update(snapshot)

    done = Event()
    original = referrals.reconcile

    async def tracked(*args, **kwargs):
        await original(*args, **kwargs)
        done.set()

    monkeypatch.setattr(referrals, 'reconcile', tracked)
    monkeypatch.setattr(user_routes, 'reconcile_basic_plan_with_stripe', reconcile)
    for status, sid in [('past_due', 'sub'), ('unpaid', 'sub'), ('canceled', 'old'), ('canceled', 'sub')]:
        assert 'subscription_promo' not in bob and not releases(env)
        snapshot.update(status=status, id=sid)
        done.clear()
        assert refresh().json()['subscription']['plan'] == 'basic'
        assert done.wait(2)
    assert releases(env) == ['bob']
    done.clear()
    assert refresh().json()['subscription']['plan'] == 'unlimited'
    assert done.wait(2) and releases(env) == ['bob']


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


def test_purchase_cannot_replace_trial_during_referral(env, bob):
    env.db.rows[shop.COLLECTION, 'order'] = {'status': 'unclaimed', 'days': 30}
    assert referrals.apply('bob', inviter='alice')
    bob['stripe_customer_id'] = 'customer'
    trial = {'customer': 'customer', 'id': 'trial', 'trial_end': int(time.time()) + 600}
    outcome, _ = shop.claim_grant('order', 'bob', method='auto_email', trial=trial, firestore_client=env.db)
    assert outcome == shop.HAS_PLAN
    assert env.db.rows[shop.COLLECTION, 'order']['status'] == 'unclaimed'
    assert bob['subscription_promo']['source'] == program.PROGRAM
