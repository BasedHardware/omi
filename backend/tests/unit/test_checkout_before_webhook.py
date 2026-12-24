"""Exercise the authenticated route with a lagging billing projection and no Stripe I/O."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import MagicMock

import pytest
import stripe

from database import checkout_intents
from models.users import PlanType, Subscription
from routers import payment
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
    session(buyer)
    assert buy(buyer, trial).json() == first.json()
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


def test_find_completed_subscription_even_after_change_of_offer(buyer):
    assert buy(buyer, True).status_code == 200
    other = session(buyer, 'complete', id='cs_paid', subscription={'metadata': {'uid': UID}, 'status': 'active'})
    session(buyer)
    buyer.sessions.return_value.data = [other]
    assert buy(buyer, True).status_code == 400
    buyer.create.assert_called_once()


def test_concurrent_requests_use_one_key_for_customer_and_one_for_checkout(buyer, monkeypatch):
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
    assert buy(buyer).status_code == 200
    buyer.create.assert_called_once()


def test_unavailable_session_lookups_keep_same_checkout_key(buyer):
    assert buy(buyer).status_code == 200
    stripe.checkout.Session.retrieve.side_effect = stripe.APIConnectionError('unavailable')
    buyer.sessions.side_effect = stripe.APIConnectionError('unavailable')
    assert buy(buyer).status_code == 200
    assert buyer.create.call_count == 2
    assert len({call.kwargs['idempotency_key'] for call in buyer.create.call_args_list}) == 1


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


def test_probe_failure_does_not_publish_an_unexpected_replacement(buyer):
    assert buy(buyer).status_code == 200
    stripe.checkout.Session.retrieve.side_effect = stripe.APIConnectionError('unavailable')
    buyer.sessions.side_effect = stripe.APIConnectionError('unavailable')
    buyer.create.return_value = stripe.checkout.Session.construct_from(
        {'id': 'cs_changed', 'url': 'https://unexpected.test'}, 'fake'
    )
    assert buy(buyer).status_code == 409
    assert len({call.kwargs['idempotency_key'] for call in buyer.create.call_args_list}) == 1


@pytest.mark.parametrize('different_offer', [True, False])
def test_contending_offers_or_customer_timeout_cannot_open_two_attempts(buyer, monkeypatch, different_offer):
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


def test_sequential_change_of_offer_preserves_the_existing_checkout(buyer, monkeypatch):
    expire = MagicMock()
    monkeypatch.setattr(stripe.checkout.Session, 'expire', expire)
    assert buy(buyer, True).status_code == 200
    session(buyer)
    assert buy(buyer, False).status_code == 200
    assert len({call.kwargs['idempotency_key'] for call in buyer.create.call_args_list}) == 2
    expire.assert_not_called()


@pytest.mark.parametrize('trial', [True, False])
def test_lost_response_recovered_from_list_retains_operation_on_later_outage(buyer, trial):
    buyer.create.side_effect = stripe.APIConnectionError('lost response')
    assert buy(buyer, trial).status_code == 500
    buyer.create.side_effect = None
    buyer.sessions.return_value.data = [session(buyer)]
    first = buy(buyer, trial)
    assert first.status_code == 200
    stripe.checkout.Session.retrieve.side_effect = stripe.APIConnectionError('unavailable')
    buyer.sessions.side_effect = stripe.APIConnectionError('unavailable')
    assert buy(buyer, trial).json() == first.json()
    assert len({call.kwargs['idempotency_key'] for call in buyer.create.call_args_list}) == 1


@pytest.mark.parametrize('offline', [True, False])
def test_relink_keeps_an_unexpired_attempt_until_it_can_be_resolved(buyer, monkeypatch, offline):
    assert buy(buyer).status_code == 200
    session(buyer)
    if offline:
        stripe.checkout.Session.retrieve.side_effect = stripe.APIConnectionError('unavailable')
        buyer.sessions.side_effect = stripe.APIConnectionError('unavailable')
    buyer.store.rows['users', UID]['stripe_customer_id'] = 'cus_linked'
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: 'cus_linked')
    assert buy(buyer).status_code == 409
    buyer.create.assert_called_once()
    stripe.checkout.Session.retrieve.side_effect = None
    buyer.sessions.side_effect = None
    session(buyer, 'expired')
    assert buy(buyer).status_code == 200
    assert buyer.create.call_args.kwargs['customer'] == 'cus_linked'


@pytest.mark.parametrize('trial', [True, False])
def test_superwall_attribution_change_keeps_the_same_charge(buyer, trial):
    first = buy(buyer, trial)
    session(buyer)
    response = buyer.client.post(
        '/v1/payments/checkout-session',
        json={'price_id': PRICE, 'superwall_paywall': not trial, **({'trial_days': 7} if trial else {})},
        headers={'X-App-Platform': 'ios'},
    )
    assert response.status_code == 200 and response.json() == first.json()
    buyer.create.assert_called_once()
