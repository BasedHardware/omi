"""Protect stored entitlements during app-open recovery with a missing Stripe customer."""

import asyncio
from types import SimpleNamespace

import pytest
import stripe

from database import checkout_intents, stripe_checkout, users as users_db
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION
from models.stripe_subscription_write import StripeSubscriptionWrite
from models.users import PlanType, Subscription
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_stripe_subscription_replacement import CURRENT, OLD, UID, _paid, _snapshot
from tests.unit.test_subscription_ingestion_characterization import NOW
from utils import stripe_uid_heal, subscription as lookup

USER = ('users', UID)


@pytest.fixture(autouse=True)
def binding_guard(monkeypatch):
    db = StrictFirestore({('ops_kill_switches', 'stripe_binding_guard'): {'enabled': True, 'percent': 100}})
    monkeypatch.setattr(stripe_checkout, 'get_data_plane_firestore_client', lambda: db)
    return db


@pytest.fixture
def store(monkeypatch):
    client = StrictFirestore({USER: {'subscription': _paid().model_dump(), 'stripe_customer_id': 'cus-current'}})
    client.project = 'demo-subscription-guards'
    client._database = 'test'
    monkeypatch.setattr(users_db, 'db', client)
    monkeypatch.setattr(checkout_intents, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(users_db, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(users_db, 'first_week_enabled', lambda: False)
    monkeypatch.setattr(users_db, 'invalidate_subscription', lambda uid: None)
    return client


@pytest.mark.parametrize('race', ['none', 'checkout', 'term', 'delete', 'customer'])
def test_subscription_transaction_rechecks_term_and_deletion(store, race):
    write = StripeSubscriptionWrite(_paid(), 'cus-other', 'cus-current')
    if race == 'checkout':
        store.rows[USER]['subscription']['stripe_subscription_id'] = 'sub-winner'
    if race == 'customer':
        store.rows[USER]['stripe_customer_id'] = 'cus-newer'
    if race == 'term':
        store.rows[USER]['subscription']['current_period_end'] += 86400
    if race == 'delete':
        store.rows[ACCOUNT_DELETION_COLLECTION, UID] = {'wipe_status': 'pending'}
    result = users_db.update_user_subscription(
        UID, Subscription(stripe_subscription_id=OLD).model_dump(), stripe_write=write
    )
    row = store.rows[USER]
    if race == 'none':
        assert result == 'applied'
        assert (row['stripe_customer_id'], row['subscription']['stripe_subscription_id']) == ('cus-other', OLD)
    else:
        assert result == ('deleting' if race == 'delete' else 'changed')
        assert row['stripe_customer_id'] == ('cus-newer' if race == 'customer' else 'cus-current')
        assert row['subscription']['stripe_subscription_id'] == ('sub-winner' if race == 'checkout' else CURRENT)


@pytest.fixture
def missing_customer(monkeypatch, store):
    prior = Subscription(plan=PlanType.basic, stripe_subscription_id=OLD, current_period_end=NOW - 1)
    store.rows[USER] = {'subscription': prior.model_dump()}
    old = _snapshot(OLD, 'cus-stale', status='incomplete_expired')
    new = _snapshot(CURRENT, 'cus-live', status='trialing')
    new['current_period_end'] = 4_000_000_000
    hits = []
    reads = []
    claimed = {}

    def retrieve(sid):
        reads.append(sid)
        assert sid in (OLD, CURRENT)
        return stripe.Subscription.construct_from(old if sid == OLD else new, 'fixture')

    def search(query, limit):
        hits.append(query)
        return SimpleNamespace(data=[dict(new)])

    def once(key, value, nx, ex):
        assert nx and ex == 86400
        if key in claimed:
            return False
        claimed[key] = value
        return True

    monkeypatch.setattr(stripe_uid_heal.redis_db, 'request_deadline_redis_client', lambda: SimpleNamespace(set=once))
    monkeypatch.delenv(stripe_uid_heal.GUARD, raising=False)
    monkeypatch.setattr(
        users_db, 'get_stripe_customer_id', lambda uid: store.rows.get(USER, {}).get('stripe_customer_id')
    )
    monkeypatch.setattr(lookup, 'get_plan_type_from_price_id', lambda _: PlanType.unlimited_v2)
    monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    monkeypatch.setattr(stripe.Subscription, 'search', search)
    return SimpleNamespace(prior=prior, old=old, new=new, hits=hits, reads=reads, claimed=claimed)


def _heal(case):
    return asyncio.run(lookup.reconcile_basic_plan_with_stripe(UID, case.prior))


@pytest.mark.parametrize('reason', ['incomplete_expired', 'canceled'])
def test_verified_old_id_without_customer_recovers_a_trial(store, missing_customer, reason):
    case = missing_customer
    case.old['status'] = reason
    result = _heal(case)
    assert result.stripe_subscription_id == CURRENT
    assert result.plan == PlanType.unlimited_v2
    assert store.rows[USER]['subscription']['stripe_subscription_id'] == CURRENT
    assert store.rows[USER]['stripe_customer_id'] == 'cus-live'
    assert case.reads == [OLD, CURRENT]
    assert case.hits == [stripe_uid_heal.query(UID)]


@pytest.mark.parametrize('mode', ['free', 'wrong-owner', 'missing-owner', 'app', 'mismatched-id', 'incomplete'])
def test_no_unverified_uid_search(store, missing_customer, mode):
    case = missing_customer
    if mode == 'free':
        case.prior = Subscription()
    elif mode == 'wrong-owner':
        case.old['metadata'] = {'uid': 'other'}
    elif mode == 'missing-owner':
        case.old['metadata'] = {}
    elif mode == 'app':
        case.old['metadata']['app_id'] = 'market'
    elif mode == 'mismatched-id':
        case.old['id'] = 'unrelated'
    else:
        case.old['status'] = 'incomplete'
    assert _heal(case) is case.prior
    assert case.reads == ([] if mode == 'free' else [OLD])
    assert not case.hits and not case.claimed
    assert 'stripe_customer_id' not in store.rows[USER]


@pytest.mark.parametrize('race', ['deleted', 'removed', 'customer', 'subscription'])
def test_daily_claim_and_fence_while_search_is_in_flight(monkeypatch, store, missing_customer, race):
    case = missing_customer
    original = stripe.Subscription.search

    def search(**kwargs):
        if race == 'deleted':
            store.rows[ACCOUNT_DELETION_COLLECTION, UID] = {'wipe_status': 'pending'}
        elif race == 'removed':
            del store.rows[USER]
        elif race == 'customer':
            store.rows[USER]['stripe_customer_id'] = 'cus-newer'
        else:
            store.rows[USER]['subscription']['stripe_subscription_id'] = 'sub-newer'
        return original(**kwargs)

    monkeypatch.setattr(stripe.Subscription, 'search', search)
    assert _heal(case) is case.prior
    if race != 'customer':
        assert _heal(case) is case.prior
    assert len(case.hits) == 1
    if race == 'removed':
        assert USER not in store.rows
    else:
        assert store.rows[USER].get('stripe_customer_id') == ('cus-newer' if race == 'customer' else None)
        assert store.rows[USER]['subscription']['stripe_subscription_id'] == (
            'sub-newer' if race == 'subscription' else OLD
        )


@pytest.mark.parametrize('risk', ['wrong-owner', 'marketplace', 'other-id', 'checkout'])
def test_live_id_requires_ownership_and_atomic_recheck(missing_customer, store, monkeypatch, risk):
    case = missing_customer
    case.old['status'] = 'active'
    case.old['current_period_end'] = 4_000_000_000
    if risk == 'wrong-owner':
        case.old['metadata'] = {'uid': 'other'}
    elif risk == 'marketplace':
        case.old['metadata']['app_id'] = 'shop'
    elif risk == 'other-id':
        case.old['id'] = 'sub-other'
    else:

        def retrieve(sid):
            store.rows[USER]['stripe_customer_id'] = 'cus-winner'
            store.rows[USER]['subscription']['stripe_subscription_id'] = 'sub-winner'
            return stripe.Subscription.construct_from(case.old, 'fixture')

        monkeypatch.setattr(stripe.Subscription, 'retrieve', retrieve)
    assert _heal(case) is case.prior
    assert not case.hits
    assert case.prior.plan == PlanType.basic
    row = store.rows[USER]
    assert row.get('stripe_customer_id') == ('cus-winner' if risk == 'checkout' else None)
    assert row['subscription']['stripe_subscription_id'] == ('sub-winner' if risk == 'checkout' else OLD)


def test_missing_customer_can_find_a_plan_after_marketplace_page(monkeypatch, missing_customer):
    case = missing_customer
    hits = [dict(case.new, metadata={'uid': UID, 'app_id': 'app'})] * 100
    pages = iter([SimpleNamespace(data=hits, has_more=True, next_page='more'), SimpleNamespace(data=[case.new])])
    monkeypatch.setattr(stripe.Subscription, 'search', lambda **kwargs: next(pages))
    assert _heal(case).stripe_subscription_id == CURRENT
    assert case.reads == [OLD, CURRENT]


def test_off_preserves_basic_without_a_new_customer_search(missing_customer, binding_guard):
    binding_guard.rows.clear()
    assert _heal(missing_customer) is missing_customer.prior
    assert missing_customer.reads == [OLD]
    assert not missing_customer.hits and not missing_customer.claimed


@pytest.fixture
def first_purchase(monkeypatch, store, missing_customer):
    """Paid on the customer the checkout made, and the webhook that would link it has not landed."""
    case = missing_customer
    case.prior = Subscription()
    case.new['customer'] = 'cus-checkout'
    case.lists = []
    store.rows[USER] = {
        'subscription': case.prior.model_dump(),
        'stripe_checkout_intent': {'customer': 'cus-checkout', 'session': 'cs-paid'},
    }

    def subscriptions(**kwargs):
        case.lists.append(kwargs['customer'])
        rows = [case.new] if kwargs['status'] in ('all', case.new['status']) else []
        return SimpleNamespace(data=[stripe.Subscription.construct_from(row, 'fixture') for row in rows])

    monkeypatch.setattr(stripe.Subscription, 'list', subscriptions)
    return case


@pytest.mark.parametrize('status', ['active', 'trialing'])
@pytest.mark.parametrize('guard', ['on', 'off'])
def test_first_purchase_without_a_webhook_is_granted_on_app_open(
    store, first_purchase, binding_guard, monkeypatch, status, guard
):
    if guard == 'off':
        binding_guard.rows.clear()
        row = store.rows[USER]
        monkeypatch.setattr(users_db, 'set_stripe_customer_id', lambda _, cus: row.update(stripe_customer_id=cus))
        monkeypatch.setattr(users_db, 'update_user_subscription', lambda _, sub: row.update(subscription=sub))
    first_purchase.new['status'] = status
    assert _heal(first_purchase).plan == PlanType.unlimited_v2
    assert store.rows[USER]['subscription']['stripe_subscription_id'] == CURRENT
    assert store.rows[USER]['stripe_customer_id'] == 'cus-checkout'
    assert not first_purchase.claimed


@pytest.mark.parametrize('risk', ['canceled', 'past_due', 'other-owner', 'no-owner', 'marketplace', 'ended', 'deleted'])
def test_checkout_customer_grants_only_this_owners_running_plan(store, first_purchase, risk):
    new = first_purchase.new
    if risk in ('canceled', 'past_due'):
        new['status'] = risk
    elif risk == 'other-owner':
        new['metadata'] = {'uid': 'other'}
    elif risk == 'no-owner':
        new['metadata'] = {}
    elif risk == 'marketplace':
        new['metadata'] = {'uid': UID, 'app_id': 'shop'}
    elif risk == 'ended':
        new['current_period_end'] = 1
    else:
        store.rows[ACCOUNT_DELETION_COLLECTION, UID] = {'wipe_status': 'pending'}
    assert _heal(first_purchase) is first_purchase.prior
    assert first_purchase.lists == ['cus-checkout']
    assert store.rows[USER]['subscription'] == first_purchase.prior.model_dump()
    assert 'stripe_customer_id' not in store.rows[USER]


def test_a_linked_customer_is_never_replaced_by_the_checkout_one(store, first_purchase, monkeypatch):
    store.rows[USER]['stripe_customer_id'] = 'cus-linked'
    monkeypatch.setattr(stripe_uid_heal, 'claim', lambda uid: False)
    first_purchase.new['status'] = 'canceled'
    assert _heal(first_purchase) is first_purchase.prior
    assert first_purchase.lists == ['cus-linked']
