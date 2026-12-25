"""Exercise the authenticated route with a lagging billing projection and no Stripe I/O."""

import time
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import MagicMock

import pytest
import stripe

from database import checkout_intents
from models.users import PlanType, Subscription
from routers import payment
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreTransaction
from tests.unit.test_checkout_first_subscription import PRICE, UID, checkout  # noqa: F401
from utils import checkout_guard


def buy(state, trial=False):
    return state.client.post(
        '/v1/payments/checkout-session',
        json={'price_id': PRICE, 'superwall_paywall': trial, **({'trial_days': 7} if trial else {})},
        headers={'X-App-Platform': 'ios'},
    )


@pytest.fixture
def buyer(checkout, monkeypatch):
    checkout.stored = Subscription(plan=PlanType.basic)
    monkeypatch.setattr(payment.superwall_revenue.omi_flags, 'shows_superwall_paywall', lambda *_: True)
    monkeypatch.setattr(
        stripe.Price,
        'retrieve',
        MagicMock(
            return_value=stripe.Price.construct_from(
                dict(currency='usd', unit_amount=2999, recurring={'interval': 'month'}), 'fake'
            )
        ),
    )
    return checkout


@pytest.fixture
def lock_lost(monkeypatch):
    """The account lock ran out under a stalled request: Stripe keys and the stored receipt still allow one checkout."""
    monkeypatch.setattr(payment.subscription_mutation, 'claim_lock', lambda uid, wait: nullcontext())


def session(state, status='open', **update):
    args = state.create.call_args.kwargs
    data = dict(
        id='cs_test',
        object='checkout.session',
        mode='subscription',
        client_reference_id=UID,
        customer='cus_pending',
        metadata=args['metadata'],
        url='https://checkout.stripe.test/session',
        expires_at=int(time.time()) + 120,
        status=status,
    )
    data.update(update)
    value = stripe.checkout.Session.construct_from(data, 'fake')
    stripe.checkout.Session.retrieve.return_value = value
    return value


@pytest.mark.parametrize('trial,second_trial', [(False, False), (False, True), (True, False), (True, True)])
def test_two_2999_checkouts_before_webhook(buyer, trial, second_trial):
    first = buy(buyer, trial)
    assert first.status_code == 200
    assert buyer.create.call_args.kwargs['customer'] == 'cus_pending'
    assert buyer.create.call_args.kwargs['subscription_data'].get('trial_period_days') == (7 if trial else None)
    pending = buyer.store.rows['users', UID][checkout_intents.CHECKOUT_INTENT_FIELD]
    assert pending['session'] == first.json()['session_id']
    session(
        buyer,
        'complete',
        payment_status='no_payment_required' if trial else 'paid',
        subscription={'metadata': {'uid': UID}, 'status': 'trialing' if trial else 'active'},
    )
    second = buy(buyer, second_trial)
    assert second.status_code == 400 and 'already has an active subscription' in second.json()['detail']
    buyer.customer.assert_called_once()
    buyer.create.assert_called_once()
    buyer.customer_writes.assert_not_called()
    buyer.writes.assert_not_called()


@pytest.mark.parametrize('status', ['canceled', 'incomplete_expired', 'expired'])
def test_retry_after_terminal_session_rotates_key(buyer, status):
    assert buy(buyer).status_code == 200
    if status == 'expired':
        session(buyer, 'expired')
    else:
        session(buyer, 'complete', subscription={'metadata': {'uid': UID}, 'status': status})
    assert buy(buyer).status_code == 200
    assert len({call.kwargs['idempotency_key'] for call in buyer.create.call_args_list}) == 2


@pytest.mark.parametrize(
    'change',
    [
        {'expires_at': 1},
        {'client_reference_id': 'other'},
        {'customer': 'cus_other'},
        {'mode': 'payment'},
        {'metadata': {'uid': 'other'}},
    ],
)
def test_never_reuse_foreign_or_expired_url(buyer, change):
    assert buy(buyer).status_code == 200
    session(buyer, url='https://unrelated.test', **change)
    assert buy(buyer).json()['url'] != 'https://unrelated.test'
    assert buyer.create.call_count == 2
    buyer.expire.assert_not_called()


def test_find_completed_subscription_even_after_change_of_offer(buyer):
    assert buy(buyer, True).status_code == 200
    other = session(buyer, 'complete', id='cs_paid', subscription={'metadata': {'uid': UID}, 'status': 'active'})
    session(buyer)
    buyer.sessions.return_value.data = [other]
    assert buy(buyer, True).status_code == 400
    buyer.create.assert_called_once()


def test_concurrent_requests_use_one_key_for_customer_and_one_for_checkout(buyer, monkeypatch, lock_lost):
    # StrictFirestore checks ordering but has no contention detection. Serialize
    # only its transactions, leaving all Stripe requests concurrent.
    transactional = checkout_intents.run_transactional

    def transaction(client, *args, **kwargs):
        with client.lock:
            return transactional(client, *args, **kwargs)

    monkeypatch.setattr(checkout_intents, 'run_transactional', transaction)
    meet = Barrier(2)

    def race(**kwargs):
        meet.wait(timeout=3)
        return buyer.customer.return_value

    def checkout_race(**kwargs):
        meet.wait(timeout=3)
        return buyer.create.return_value

    buyer.customer.side_effect = race
    buyer.create.side_effect = checkout_race
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: buy(buyer), [0, 1]))
    assert [r.status_code for r in results] == [200, 200]
    assert len({call.kwargs['idempotency_key'] for call in buyer.customer.call_args_list}) == 1
    assert len({call.kwargs['idempotency_key'] for call in buyer.create.call_args_list}) == 1


def test_late_legacy_completion_on_different_customer(buyer):
    buyer.search.return_value.data = [
        {'customer': 'cus_legacy', 'metadata': {'uid': UID}, 'created': int(time.time()), 'status': 'active'}
    ]
    assert buy(buyer).status_code == 400
    buyer.create.assert_not_called()


def test_probe_outage_still_allows_checkout(buyer):
    buyer.customer.side_effect = buyer.search.side_effect = stripe.APIConnectionError('probe unavailable')
    assert buy(buyer).status_code == 200
    assert 'customer' not in buyer.create.call_args.kwargs
    session(buyer, 'complete', payment_status='paid', subscription={'metadata': {'uid': UID}, 'status': 'active'})
    assert buy(buyer).status_code == 400
    buyer.create.assert_called_once()


def test_deleting_owner_never_publishes_session(buyer):
    def accept_deletion(**kwargs):
        buyer.store.rows['account_deletions', UID] = {'wipe_status': 'pending'}
        return buyer.create.return_value

    buyer.create.side_effect = accept_deletion
    assert buy(buyer).status_code == 409
    assert not buyer.store.rows['users', UID][checkout_intents.CHECKOUT_INTENT_FIELD].get('session')


@pytest.mark.parametrize(
    'change', [{'currency': 'eur'}, {'discounts': [{'coupon': 'sale'}]}, {'line_items': [{'price': 'annual'}]}]
)
def test_new_offer_does_not_reuse_old_url(buyer, change):
    assert buy(buyer).status_code == 200
    session(buyer)
    kwargs = dict(buyer.create.call_args.kwargs)
    for key in ('customer', 'customer_update', 'idempotency_key'):
        kwargs.pop(key)
    kwargs['metadata'] = {'uid': UID, 'sub_type': 'unlimited', 'omi_checkout_platform': 'ios'}
    checkout_guard.create(UID, {**kwargs, **change})
    assert len({call.kwargs['idempotency_key'] for call in buyer.create.call_args_list}) == 2


def test_concurrent_provider_collision_does_not_switch_keys(buyer, monkeypatch):
    monkeypatch.setattr(checkout_guard.time, 'sleep', lambda _: None)
    busy = stripe.StripeError('busy', http_status=409, code='idempotency_key_in_use')
    buyer.customer.side_effect = [busy, buyer.customer.return_value]
    buyer.create.side_effect = [busy, buyer.create.return_value]
    assert buy(buyer).status_code == 200
    for create in (buyer.customer, buyer.create):
        assert create.call_count == 2
        assert len({call.kwargs['idempotency_key'] for call in create.call_args_list}) == 1


def test_existing_customer_session_list_guards_a_lagging_profile(buyer, monkeypatch):
    buyer.store.rows['users', UID]['stripe_customer_id'] = 'cus_existing'
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: 'cus_existing')
    buyer.sessions.return_value.data = [
        stripe.checkout.Session.construct_from(
            dict(
                id='cs_other',
                customer='cus_existing',
                client_reference_id=UID,
                metadata={'uid': UID},
                mode='subscription',
                status='complete',
                subscription={'status': 'active', 'metadata': {'uid': UID}},
            ),
            'fake',
        )
    ]
    assert buy(buyer).status_code == 400
    buyer.customer.assert_not_called()
    buyer.create.assert_not_called()


def test_deleted_profile_is_not_recreated_at_publication(buyer):
    def delete(**kwargs):
        del buyer.store.rows['users', UID]
        return buyer.create.return_value

    buyer.create.side_effect = delete
    assert buy(buyer).status_code == 409
    assert ('users', UID) not in buyer.store.rows


def test_recover_checkout_when_session_create_response_was_lost(buyer):
    buyer.create.side_effect = stripe.APIConnectionError('lost response')
    assert buy(buyer).status_code == 500
    assert buyer.store.rows['users', UID][checkout_intents.CHECKOUT_INTENT_FIELD]['customer'] == 'cus_pending'
    buyer.sessions.return_value.data = [session(buyer)]
    assert buy(buyer).status_code == 200
    buyer.customer.assert_called_once()
    buyer.create.assert_called_once()


def test_race_when_customer_published_after_concurrent_session(buyer):
    original = checkout_intents.intent(UID, None)
    assert buy(buyer).status_code == 200
    session(buyer)
    late = checkout_intents.intent(UID, None, previous=original, customer='cus_pending')
    assert late['session'] == 'cs_test'


@pytest.mark.parametrize('current_customer', ['cus_existing', 'cus_pending'])
def test_customer_link_change_checks_previous_receipt_first(buyer, monkeypatch, current_customer):
    assert buy(buyer).status_code == 200
    prior = session(buyer, 'complete', subscription={'metadata': {'uid': UID}, 'status': 'active'})
    buyer.store.rows['users', UID]['stripe_customer_id'] = current_customer
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: current_customer)
    assert buy(buyer).status_code == 400
    assert buyer.store.rows['users', UID][checkout_intents.CHECKOUT_INTENT_FIELD]['session'] == prior.id
    buyer.create.assert_called_once()


def test_direct_completion_beats_stale_open_list(buyer):
    assert buy(buyer).status_code == 200
    buyer.sessions.return_value.data = [session(buyer)]
    session(buyer, 'complete', subscription={'metadata': {'uid': UID}, 'status': 'active'})
    assert buy(buyer).status_code == 400
    buyer.create.assert_called_once()


def test_legacy_subscription_on_other_customer_blocks_even_with_billing_link(buyer, monkeypatch):
    buyer.store.rows['users', UID]['stripe_customer_id'] = 'cus_existing'
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: 'cus_existing')
    buyer.search.return_value.data = [
        dict(buyer.payload, id='sub_legacy', customer='cus_other', created=int(time.time()))
    ]
    assert buy(buyer).status_code == 400
    buyer.create.assert_not_called()
    buyer.payload['status'] = 'canceled'
    assert buy(buyer).status_code == 200


@pytest.mark.parametrize('different_offer', [True, False])
def test_contending_offers_or_customer_timeout_cannot_open_two_attempts(buyer, monkeypatch, lock_lost, different_offer):
    meet = Barrier(2)
    transactional = checkout_intents.run_transactional

    def transaction(client, *args, **kwargs):
        with client.lock:
            return transactional(client, *args, **kwargs)

    monkeypatch.setattr(checkout_intents, 'run_transactional', transaction)

    def customer(**kwargs):
        if meet.wait(timeout=4) == 0 and not different_offer:
            raise stripe.APIConnectionError('customer timeout')
        return buyer.customer.return_value

    def create(**kwargs):
        if meet.wait(timeout=4) == 0 and different_offer:
            raise stripe.IdempotencyError('different request parameters')
        return buyer.create.return_value

    buyer.customer.side_effect = customer
    buyer.create.side_effect = create
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda trial: buy(buyer, trial), [False, different_offer]))
    assert sorted(r.status_code for r in results) == ([200, 409] if different_offer else [200, 200])
    assert len({call.kwargs.get('customer') for call in buyer.create.call_args_list}) == 1
    assert len({call.kwargs['idempotency_key'] for call in buyer.create.call_args_list}) == 1


@pytest.mark.parametrize('trial,second_trial', [(False, False), (True, True), (True, False), (False, True)])
def test_new_post_expires_prior_checkout_before_returning_fresh_url(buyer, trial, second_trial):
    assert buy(buyer, trial).status_code == 200
    session(buyer)

    def new_checkout(**kwargs):
        buyer.expire.assert_called_once_with('cs_test')
        assert kwargs['subscription_data'].get('trial_period_days') == (7 if second_trial else None)
        return stripe.checkout.Session.construct_from(
            {'id': 'cs_next', 'url': 'https://checkout.stripe.test/new'}, 'fake'
        )

    buyer.create.side_effect = new_checkout
    response = buy(buyer, second_trial)
    assert response.status_code == 200 and response.json()['session_id'] == 'cs_next'
    assert len({call.kwargs['idempotency_key'] for call in buyer.create.call_args_list}) == 2


@pytest.mark.parametrize('status', ['active', 'trialing'])
def test_payment_wins_the_race_with_expiry(buyer, status):
    assert buy(buyer).status_code == 200
    session(buyer)

    def paid(sid):
        session(
            buyer,
            'complete',
            payment_status='paid' if status == 'active' else 'no_payment_required',
            subscription={'status': status, 'metadata': {'uid': UID}},
        )
        raise stripe.InvalidRequestError('already complete', param='session')

    buyer.expire.side_effect = paid
    assert buy(buyer).status_code == 400
    assert stripe.checkout.Session.retrieve.call_count == 3
    buyer.create.assert_called_once()


@pytest.mark.parametrize('second_read', ['expired', 'open', 'unavailable'])
def test_uncertain_expiry_preserves_checkout_and_counts_risk(buyer, second_read):
    assert buy(buyer).status_code == 200
    session(buyer)
    risk = checkout_guard.metrics.UNCERTAIN.labels('qa')
    before = risk._value.get()

    def uncertain(sid):
        if second_read == 'unavailable':
            stripe.checkout.Session.retrieve.side_effect = stripe.APIConnectionError('down')
        else:
            session(buyer, second_read)
        raise stripe.APIConnectionError('timeout')

    buyer.expire.side_effect = uncertain
    assert buy(buyer).status_code == 200
    assert buyer.create.call_count == 2
    assert stripe.checkout.Session.retrieve.call_count == 3
    assert risk._value.get() - before == int(second_read != 'expired')


@pytest.mark.parametrize('offline', [True, False])
def test_changed_billing_link_never_transfers_the_original_url(buyer, monkeypatch, offline):
    assert buy(buyer).status_code == 200
    session(buyer)
    buyer.store.rows['users', UID]['stripe_customer_id'] = 'cus_linked'
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: 'cus_linked')
    if offline:
        stripe.checkout.Session.retrieve.side_effect = stripe.APIConnectionError('down')
        buyer.sessions.side_effect = stripe.APIConnectionError('down')
    if offline:
        # Whether the earlier link was paid is unknown: ask to try again instead of opening a second one.
        assert buy(buyer).status_code == 503
        buyer.create.assert_called_once()
        return
    assert buy(buyer).status_code == 200
    assert buyer.create.call_args.kwargs['customer'] == 'cus_linked'
    buyer.expire.assert_called_once()


def test_attribution_follows_the_new_showing(buyer):
    assert buy(buyer).status_code == 200
    session(buyer)
    assert 'superwall' not in buyer.create.call_args.kwargs['metadata']
    assert (
        buyer.client.post(
            '/v1/payments/checkout-session',
            json={'price_id': PRICE, 'superwall_paywall': True},
            headers={'X-App-Platform': 'ios'},
        ).status_code
        == 200
    )
    buyer.expire.assert_called_once_with('cs_test')
    args = buyer.create.call_args.kwargs
    assert args['metadata']['superwall'] == args['subscription_data']['metadata']['superwall'] == '1'


@pytest.mark.parametrize('lane', ['legacy', 'qa'])
def test_a_link_that_could_not_be_kept_is_not_handed_out(buyer, monkeypatch, lane):
    monkeypatch.setattr(checkout_intents, 'rollout', lambda _: lane)
    remember = checkout_intents.remember
    monkeypatch.setattr(checkout_intents, 'remember', MagicMock(side_effect=RuntimeError('firestore')))
    refused = buy(buyer)
    assert refused.status_code == 409 and 'url' not in refused.json()
    monkeypatch.setattr(checkout_intents, 'remember', remember)
    assert buy(buyer).status_code == 200


@pytest.mark.parametrize('outage', [True, False])
def test_switch_off_is_legacy_checkout_that_only_lists_its_session(buyer, monkeypatch, outage):
    switch = MagicMock(return_value='legacy')
    if outage:
        switch.side_effect = RuntimeError('flag unavailable')
    monkeypatch.setattr(checkout_intents, 'rollout', switch)
    for _ in range(2):
        assert buy(buyer).status_code == 200
        assert 'customer' not in buyer.create.call_args.kwargs
        assert 'omi_attempt' not in buyer.create.call_args.kwargs['metadata']
    assert buyer.store.rows['users', UID] == {'stripe_open_checkouts': ['cs_test']}
    assert len({call.kwargs['idempotency_key'] for call in buyer.create.call_args_list}) == 2
    buyer.sessions.assert_not_called()
    buyer.expire.assert_not_called()
    buyer.customer.assert_not_called()
    buyer.search.assert_not_called()


def test_rollout_defaults_off_and_kill_wins_over_qa_and_canary(monkeypatch):
    db = MagicMock()
    monkeypatch.setattr(checkout_intents, 'get_data_plane_firestore_client', lambda: db)
    read = db.collection.return_value.document.return_value.get
    rule = {}
    read.return_value.to_dict.side_effect = lambda: rule
    assert checkout_intents.rollout(UID) == 'legacy'
    rule.update(enabled=True, percent=0, qa_uid_sha256s=[checkout_intents.uid_digest(UID)])
    assert checkout_intents.rollout(UID) == 'qa'
    assert checkout_intents.rollout('other') == 'legacy'
    rule['percent'] = 10
    monkeypatch.setattr(checkout_intents, 'cohort_bucket', lambda uid, salt: 9.99 if uid == 'inside' else 10)
    assert checkout_intents.rollout('inside') == 'canary'
    assert checkout_intents.rollout('outside') == 'legacy'
    rule['percent'] = 100
    assert checkout_intents.rollout('other') == 'all'
    rule['disabled'] = True
    assert checkout_intents.rollout('other') == checkout_intents.rollout(UID) == 'legacy'
    rule.update(percent='100', disabled=False)
    assert checkout_intents.rollout('other') == 'legacy'
    read.assert_called_with(retry=None, timeout=0.25)


def test_latency_and_outcome_counts_cover_both_guard_refusals(buyer):
    counter = checkout_guard.metrics.ATTEMPTS
    counters = [
        counter.labels('qa', 'created'),
        counter.labels('admission', 'refused'),
        counter.labels('qa', 'guard_409'),
    ]
    elapsed = checkout_guard.metrics.DURATION.labels('qa')._sum.get()
    before = [item._value.get() for item in counters]
    assert buy(buyer).status_code == 200
    session(buyer, 'complete', subscription={'metadata': {'uid': UID}, 'status': 'active'})
    assert buy(buyer).status_code == 400
    session(buyer, 'expired')
    buyer.store.rows['account_deletions', UID] = {'wipe_status': 'pending'}
    assert buy(buyer).status_code == 409
    assert [item._value.get() - start for item, start in zip(counters, before)] == [1, 1, 1]
    assert checkout_guard.metrics.DURATION.labels('qa')._sum.get() > elapsed


def test_stale_request_does_not_expire_a_later_published_checkout(buyer):
    assert buy(buyer).status_code == 200
    session(buyer)

    def competitor(**kwargs):
        buyer.store.rows['users', UID][checkout_intents.CHECKOUT_INTENT_FIELD]['session'] = 'cs_later'
        return buyer.sessions.return_value

    buyer.sessions.side_effect = competitor
    assert buy(buyer).status_code == 409
    buyer.expire.assert_not_called()
    buyer.create.assert_called_once()


def test_lost_response_with_expired_session_rotates_before_retry(buyer):
    buyer.create.side_effect = stripe.APIConnectionError('lost')
    assert buy(buyer).status_code == 500
    buyer.create.side_effect = None
    buyer.sessions.return_value.data = [session(buyer, 'expired')]
    assert buy(buyer).status_code == 200
    assert len({call.kwargs['idempotency_key'] for call in buyer.create.call_args_list}) == 2


def test_simultaneous_request_waiting_before_first_read_does_not_expire_the_winner(buyer, monkeypatch, lock_lost):
    intent = checkout_intents.intent
    waiting = Event()
    proceed = Event()

    def stalled(*args, **kwargs):
        if not waiting.is_set():
            waiting.set()
            assert proceed.wait(timeout=5)
        return intent(*args, **kwargs)

    monkeypatch.setattr(checkout_intents, 'intent', stalled)
    with ThreadPoolExecutor(1) as pool:
        slow = pool.submit(buy, buyer)
        assert waiting.wait(timeout=5)
        try:
            winner = buy(buyer)
            assert winner.status_code == 200
            session(buyer)
        finally:
            proceed.set()
        sibling = slow.result(timeout=5)
        assert sibling.status_code == 200
        assert winner.json()['session_id'] == sibling.json()['session_id']
    buyer.expire.assert_not_called()
    buyer.create.assert_called_once()


def test_request_starts_after_receipt_preparation_but_before_commit(buyer, monkeypatch, lock_lost):
    intent, write = checkout_intents.intent, StrictFirestoreTransaction.update
    prepared, commit, started, read = Event(), Event(), Event(), Event()

    def pause_before_write(transaction, ref, patch):
        if patch.get(checkout_intents.CHECKOUT_INTENT_FIELD, {}).get('session'):
            prepared.set()
            assert commit.wait(timeout=5)
        return write(transaction, ref, patch)

    def delayed_initial_read(*args, **kwargs):
        if not kwargs and prepared.is_set():
            started.set()
            assert read.wait(timeout=5)
        return intent(*args, **kwargs)

    monkeypatch.setattr(StrictFirestoreTransaction, 'update', pause_before_write)
    monkeypatch.setattr(checkout_intents, 'intent', delayed_initial_read)
    with ThreadPoolExecutor(2) as pool:
        winner = pool.submit(buy, buyer)
        try:
            assert prepared.wait(timeout=5)
            sibling = pool.submit(buy, buyer)
            assert started.wait(timeout=5)
            commit.set()
            assert winner.result(timeout=5).status_code == 200
            session(buyer)
        finally:
            commit.set()
            read.set()
        assert sibling.result(timeout=5).status_code == 200
    buyer.expire.assert_not_called()
    buyer.create.assert_called_once()
