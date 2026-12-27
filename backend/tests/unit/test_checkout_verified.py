"""Checkout route with the separate opt-in, fake Stripe and transaction-order checking Firestore."""

import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import stripe

from database import checkout_intents
from models.users import PlanType
from routers import payment
from tests.unit.test_checkout_before_webhook import buy, buyer  # noqa: F401
from tests.unit.test_checkout_first_subscription import PRICE, UID, checkout  # noqa: F401
from utils import checkout_guard, checkout_verification

ROLLOUT = checkout_intents.rollout
RULE = ('ops_kill_switches', 'stripe_checkout_guard')


@pytest.fixture
def verified(buyer, monkeypatch):
    buyer.store.rows[RULE] = {'enabled': True, 'percent': 100, 'verified_checkout': {'enabled': True, 'percent': 100}}
    monkeypatch.setattr(checkout_intents, 'rollout', ROLLOUT)
    buyer.signal = MagicMock(wraps=checkout_verification.record_fallback)
    monkeypatch.setattr(checkout_verification, 'record_fallback', buyer.signal)
    now = int(time.time())
    buyer.payload.update(
        customer='cus_other',
        created=now - 90 * 86400,
        current_period_start=now,
        collection_method='charge_automatically',
        currency='usd',
        trial_end=now + 86400,
    )
    buyer.payload['items']['data'][0].update(quantity=1)
    buyer.payload['items']['data'][0]['price'].update(unit_amount=2999, currency='usd')
    monkeypatch.setattr(
        stripe.Customer, 'retrieve', MagicMock(return_value=stripe.Customer.construct_from({'currency': 'usd'}, 'fake'))
    )
    buyer.create.side_effect = lambda **kwargs: SimpleNamespace(
        id=f'cs_{buyer.create.call_count}', url=f'https://checkout.stripe.com/c/pay/cs_{buyer.create.call_count}'
    )
    buyer.expire.side_effect = lambda sid: {'id': sid, 'status': 'expired'}
    return buyer


def receipt(state, **changes):
    kwargs = state.create.call_args.kwargs
    row = dict(
        id='cs_1',
        mode='subscription',
        customer='cus_pending',
        client_reference_id=UID,
        metadata=dict(kwargs['metadata']),
        url='https://checkout.stripe.com/c/pay/cs_1',
        expires_at=int(time.time()) + 1200,
        status='open',
        payment_status='unpaid',
        currency='usd',
        line_items={'has_more': False, 'data': [{'price': {'id': PRICE}, 'quantity': 1}]},
        allow_promotion_codes=kwargs.get('allow_promotion_codes'),
        total_details={'breakdown': {'discounts': []}},
    )
    row.update(changes)
    session = stripe.checkout.Session.construct_from(row, 'fake')
    stripe.checkout.Session.retrieve.return_value = session
    return session


def assert_allowed(state):
    response = buy(state)
    assert response.status_code == 200, response.text
    assert response.json()['session_id'] == f'cs_{state.create.call_count}'
    state.writes.assert_not_called()
    state.customer_writes.assert_not_called()
    state.modify.assert_not_called()


@pytest.mark.parametrize('lane', ['qa', 'canary', 'all'])
@pytest.mark.parametrize(
    'opt_in',
    [
        None,
        {},
        True,
        {'enabled': 1, 'percent': 100},
        {'enabled': True, 'disabled': True, 'percent': 100},
        {'enabled': True, 'percent': '100'},
        {'enabled': True, 'qa_uid_sha256s': ['bad'], 'percent': 100},
    ],
)
def test_existing_cohorts_never_inherit_new_behavior(verified, monkeypatch, lane, opt_in):
    rule = verified.store.rows[RULE]
    rule.update(percent={'qa': 0, 'canary': 10, 'all': 100}[lane], verified_checkout=opt_in)
    if lane == 'qa':
        rule['qa_uid_sha256s'] = [checkout_intents.uid_digest(UID)]
    monkeypatch.setattr(checkout_intents, 'cohort_bucket', lambda *_: 0)
    assert ROLLOUT(UID) == lane
    verified.search.return_value.data = [verified.payload]
    assert_allowed(verified)
    receipt(verified)
    assert_allowed(verified)
    verified.retrieve.assert_not_called()
    verified.expire.assert_called_once_with('cs_1')
    assert verified.create.call_count == 2


def test_both_rules_must_select_this_buyer(verified):
    rule = verified.store.rows[RULE]
    rule['verified_checkout'] = {'enabled': True, 'qa_uid_sha256s': [checkout_intents.uid_digest(UID)]}
    assert ROLLOUT(UID) == 'verified' and ROLLOUT('other') == 'all'
    rule['disabled'] = True
    verified.search.return_value.data = [verified.payload]
    assert_allowed(verified)
    verified.search.assert_not_called()
    verified.customer.assert_not_called()


@pytest.mark.parametrize('status', ['active', 'trialing', 'past_due'])
@pytest.mark.parametrize('recent', [True, False])
def test_only_directly_verified_billable_plan_blocks_across_customers(verified, status, recent):
    verified.payload.update(status=status)
    if recent:
        verified.payload['created'] = verified.payload['current_period_start']
    verified.search.side_effect = [
        SimpleNamespace(
            data=[dict(verified.payload, metadata={'uid': UID, 'app_id': 'creator'})], has_more=True, next_page='next'
        ),
        SimpleNamespace(data=[None, dict(verified.payload, id='sub_missing'), dict(verified.payload, created=1)]),
    ]

    def retrieve(sid):
        if sid == 'sub_missing':
            raise stripe.APIConnectionError('unavailable')
        return stripe.Subscription.construct_from(verified.payload, 'fake')

    verified.retrieve.side_effect = retrieve
    response = buy(verified)
    assert response.status_code == (400 if recent else 409)
    assert response.json()['detail'] == (
        'User already has an active subscription (pending sync)' if recent else payment.EXISTING_SUBSCRIPTION_DETAIL
    )
    assert verified.search.call_args.kwargs['page'] == 'next'
    assert verified.search.call_args.kwargs['query'] == f"metadata['uid']:'{UID}'"
    verified.create.assert_not_called()
    verified.customer.assert_not_called()
    verified.writes.assert_not_called()
    verified.customer_writes.assert_not_called()
    verified.modify.assert_not_called()


@pytest.mark.parametrize('recent', [True, False])
@pytest.mark.parametrize(
    'change',
    [
        {'customer': 'cus_moved'},
        {'customer': None},
        {'id': 'sub_moved'},
        {'id': None},
        {'metadata': {'uid': 'other'}},
        {'metadata': {}},
        {'metadata': {'uid': UID, 'app_id': 'creator'}},
        {'metadata': {'uid': UID, 'prepaid_code_redemption': '1'}},
        {'items': {'data': [{'price': {'id': 'price_other', 'recurring': {'interval': 'month'}}}]}},
        {'items': {'data': [{'price': {'id': PRICE, 'recurring': None}}]}},
        {'items': None},
        {'status': 'paused'},
        {'status': 'canceled'},
        {'status': 'incomplete_expired'},
        {'status': 'incomplete'},
        {'status': 'unpaid'},
        {'status': 'unknown'},
        {'status': None},
        {'created': None},
        {'current_period_start': 4102444800},
        {'collection_method': 'send_invoice'},
        {'discount': {'coupon': {'duration': 'forever', 'percent_off': 100}}},
        {'discount': {'coupon': {'duration': 'forever', 'amount_off': 2999, 'currency': 'usd'}}},
        {'discounts': ['di_unknown']},
        {'current_period_end': 1},
        {'current_period_end': None},
        {'current_period_end': 'tomorrow'},
        {'status': 'trialing', 'trial_end': 1},
        {'cancel_at_period_end': True},
        {'cancel_at_period_end': None},
        {'cancel_at': 4102444800},
        {'pause_collection': {'behavior': 'void'}},
        {'ended_at': 1},
    ],
)
def test_no_false_already_subscribed_from_stale_search(verified, recent, change):
    if recent:
        verified.payload['created'] = verified.payload['current_period_start']
    verified.search.return_value.data = [deepcopy(verified.payload)]
    verified.payload.update(change)
    assert_allowed(verified)
    verified.create.assert_called_once()


@pytest.mark.parametrize('source', ['search', 'retrieve', 'malformed', 'cursor', 'customer', 'completion'])
def test_uncertainty_allows_purchase_with_bounded_signal(verified, source):
    unavailable = RuntimeError('private provider detail')
    if source == 'search':
        verified.search.side_effect = unavailable
    if source == 'retrieve':
        verified.search.return_value.data = [verified.payload]
        verified.retrieve.side_effect = unavailable
    if source == 'malformed':
        verified.search.return_value.data = [dict(verified.payload, id=None)]
    if source == 'cursor':
        verified.search.return_value = SimpleNamespace(data=[], has_more=True, next_page=None)
    if source == 'customer':
        verified.customer.side_effect = stripe.APIConnectionError('unavailable')
        verified.search.side_effect = unavailable
    if source == 'completion':
        assert_allowed(verified)
        receipt(verified, status='complete', payment_status='paid', subscription=None)
    assert_allowed(verified)
    assert verified.signal.called
    for call in verified.signal.call_args_list:
        assert call.kwargs['outcome'] == 'degraded'
        assert call.kwargs['from_mode'].startswith('checkout_')
        assert call.kwargs['reason'] in ('malformed_doc', 'unavailable')
        assert not any(value in repr(call) for value in (UID, 'cus_', 'sub_', 'cs_', 'private provider detail'))


@pytest.mark.parametrize('failure', ['outage', 'wrong-customer', 'wrong-owner', 'creator', 'unrelated', 'stale'])
def test_linked_customer_probe_cannot_make_a_false_refusal(verified, monkeypatch, failure):
    verified.store.rows['users', UID]['stripe_customer_id'] = 'cus_linked'
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda _: 'cus_linked')
    verified.payload['customer'] = 'cus_linked'
    hit = deepcopy(verified.payload)
    verified.list_subscriptions.return_value.data = [stripe.Subscription.construct_from(hit, 'fake')]
    if failure == 'outage':
        verified.list_subscriptions.side_effect = stripe.APIConnectionError('down')
    if failure == 'wrong-customer':
        verified.payload['customer'] = 'cus_moved'
    if failure == 'wrong-owner':
        verified.payload['metadata'] = {'uid': 'other'}
    if failure == 'creator':
        verified.payload['metadata'] = {'uid': UID, 'app_id': 'creator'}
    if failure == 'unrelated':
        verified.payload['items'] = {'data': []}
    if failure == 'stale':
        verified.payload['status'] = 'canceled'
    assert_allowed(verified)
    assert verified.create.call_args.kwargs['customer'] == 'cus_linked'


@pytest.mark.parametrize('trial', [False, True])
def test_reopens_verified_receipt_without_expiry_or_new_create(verified, trial):
    first = buy(verified, trial)
    assert first.status_code == 200
    receipt(verified)
    for _ in range(2):
        assert buy(verified, trial).json() == first.json()
    verified.expire.assert_not_called()
    verified.create.assert_called_once()
    assert verified.create.call_args.kwargs['metadata']['omi_guard_lane'] == 'verified'


@pytest.mark.parametrize(
    'change',
    [
        {'id': 'cs_other'},
        {'customer': 'cus_other'},
        {'customer': None},
        {'client_reference_id': 'other'},
        {'metadata': {'uid': UID, 'app_id': 'creator'}},
        {'metadata': {'uid': 'other'}},
        {'metadata': {'uid': UID, 'sub_type': 'other'}},
        {'metadata': {'uid': UID}},
        {'mode': 'payment'},
        {'status': 'expired'},
        {'expires_at': 1},
        {'expires_at': None},
        {'url': None},
        {'url': 'https://unrelated.test/'},
        {'status': 'complete', 'subscription': 'sub_existing'},
        {'payment_status': 'paid'},
        {'currency': 'eur'},
        {'allow_promotion_codes': False},
        {'line_items': None},
        {'total_details': None},
        {'line_items': {'has_more': False, 'data': [{'price': {'id': PRICE}, 'quantity': 2}]}},
        {'total_details': {'breakdown': {'discounts': [{'discount': {'promotion_code': 'promo_changed'}}]}}},
    ],
)
def test_wrong_or_stale_session_is_never_returned(verified, change):
    assert_allowed(verified)
    receipt(verified, **change)
    assert_allowed(verified)
    assert verified.create.call_count == 2
    if set(change) & {
        'id',
        'customer',
        'client_reference_id',
        'metadata',
        'mode',
        'status',
        'expires_at',
        'payment_status',
    }:
        verified.expire.assert_not_called()


@pytest.mark.parametrize(
    'field', ['trial', 'platform', 'superwall', 'attribution', 'currency', 'price', 'discount', 'promotion', 'redirect']
)
def test_different_terms_require_a_new_session(verified, field):
    assert_allowed(verified)
    receipt(verified)
    params = deepcopy(verified.create.call_args.kwargs)
    for name in ('customer', 'customer_update', 'idempotency_key'):
        params.pop(name)
    params['metadata'] = dict(params['subscription_data']['metadata'])
    if field == 'trial':
        params['subscription_data']['trial_period_days'] = 7
    if field == 'platform':
        params['metadata']['omi_checkout_platform'] = 'web'
    if field == 'superwall':
        params['metadata']['superwall'] = '1'
    if field == 'attribution':
        params['subscription_data']['metadata']['attribution_source'] = 'other'
    if field == 'currency':
        params['currency'] = 'eur'
    if field == 'price':
        params['line_items'][0]['price'] = 'price_different'
    if field in ('discount', 'promotion'):
        params.pop('allow_promotion_codes')
        params['discounts'] = [{'coupon' if field == 'discount' else 'promotion_code': 'offer'}]
    if field == 'redirect':
        params['cancel_url'] += '?other'
    assert checkout_guard.create(UID, params).id == 'cs_2'
    verified.expire.assert_called_once_with('cs_1')


@pytest.mark.parametrize('discount', [{'coupon': 'coupon_test'}, {'promotion_code': 'promo_test'}])
def test_same_discount_can_reopen_but_edited_discount_cannot(verified, discount):
    def start():
        return payment.stripe_utils.create_subscription_checkout_session(
            UID, PRICE, coupon_id=discount.get('coupon'), promotion_code_id=discount.get('promotion_code')
        )

    assert start().id == 'cs_1'
    applied = {'coupon': {'id': 'coupon_test'}, 'promotion_code': discount.get('promotion_code')}
    receipt(verified, total_details={'breakdown': {'discounts': [{'discount': applied}]}})
    assert start().id == 'cs_1'
    receipt(verified, total_details={'breakdown': {'discounts': []}})
    assert start().id == 'cs_2'


@pytest.mark.parametrize('order', ['first', 'last'])
def test_completion_beats_reusable_link_in_either_order(verified, order):
    assert_allowed(verified)
    verified.payload['customer'] = 'cus_pending'
    paid = receipt(verified, id='cs_paid', status='complete', subscription='sub_existing')
    opened = receipt(verified)
    verified.sessions.return_value.data = [paid, opened] if order == 'first' else [opened, paid]
    assert buy(verified).status_code == 400
    verified.expire.assert_not_called()
    verified.create.assert_called_once()


@pytest.mark.parametrize('during_expiry', [True, False])
def test_payment_wins_expiry_or_reuse_race(verified, during_expiry):
    assert_allowed(verified)
    verified.payload['customer'] = 'cus_pending'
    opened = receipt(verified)
    paid = receipt(verified, status='complete', payment_status='paid', subscription='sub_existing')
    stripe.checkout.Session.retrieve.side_effect = [opened, paid]
    verified.expire.side_effect = stripe.APIConnectionError('already completed')
    assert buy(verified, during_expiry).status_code == 400
    assert verified.expire.call_count == int(during_expiry)
    verified.create.assert_called_once()


def test_stale_request_cannot_return_or_expire_newer_receipt(verified):
    assert_allowed(verified)
    receipt(verified)

    def publish(**kwargs):
        verified.store.rows['users', UID][checkout_intents.CHECKOUT_INTENT_FIELD]['session'] = 'cs_later'
        return verified.sessions.return_value

    verified.sessions.side_effect = publish
    response = buy(verified)
    assert response.status_code == 409 and 'refresh' in response.json()['detail'].lower()
    verified.expire.assert_not_called()
    verified.create.assert_called_once()


@pytest.mark.parametrize('current', ['open', 'expired', 'completed', 'outage'])
def test_lost_response_rechecks_attempt_before_using_cached_checkout(verified, current):
    create = verified.create.side_effect
    verified.create.side_effect = stripe.APIConnectionError('lost response')
    assert buy(verified).status_code == 500
    verified.create.side_effect = create
    verified.sessions.return_value.data = [receipt(verified)]
    if current == 'expired':
        receipt(verified, status='expired')
    if current == 'completed':
        verified.payload['customer'] = 'cus_pending'
        receipt(verified, status='complete', subscription='sub_existing')
    if current == 'outage':
        stripe.checkout.Session.retrieve.side_effect = stripe.APIConnectionError('down')
    response = buy(verified)
    if current == 'completed':
        assert response.status_code == 400
        verified.create.assert_called_once()
    elif current == 'open':
        assert response.json()['session_id'] == 'cs_1'
        verified.create.assert_called_once()
    else:
        assert response.json()['session_id'] == 'cs_2'
        assert len({call.kwargs['idempotency_key'] for call in verified.create.call_args_list}) == 2
    verified.expire.assert_not_called()


def test_live_plan_found_after_earlier_search_outage_precedes_reuse(verified):
    verified.search.side_effect = [stripe.APIConnectionError('down'), SimpleNamespace(data=[verified.payload])]
    assert_allowed(verified)
    receipt(verified)
    assert buy(verified).status_code == 409
    stripe.checkout.Session.retrieve.assert_not_called()
    verified.create.assert_called_once()
    verified.expire.assert_not_called()


def test_live_customer_plan_still_blocks_when_search_cannot_see_it(verified, monkeypatch):
    verified.store.rows['users', UID]['stripe_customer_id'] = 'cus_other'
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda _: 'cus_other')
    verified.list_subscriptions.return_value.data = [verified.payload]
    assert buy(verified).status_code == 400
    verified.retrieve.assert_called_once_with('sub_existing')
    verified.create.assert_not_called()


def test_verified_pending_cancel_still_uses_existing_reactivation(verified, monkeypatch):
    verified.store.rows['users', UID]['stripe_customer_id'] = 'cus_other'
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda _: 'cus_other')
    verified.payload.update(cancel_at_period_end=True, cancel_at=verified.payload['current_period_end'])
    verified.list_subscriptions.return_value.data = [verified.payload]
    assert buy(verified).json()['status'] == 'reactivated'
    verified.modify.assert_called_once_with('sub_existing', cancel_at_period_end=False)
    verified.create.assert_not_called()


@pytest.mark.parametrize('stored', [False, True])
@pytest.mark.parametrize('other', ['linked', 'other-payer', 'stale', 'unavailable', 'off'])
def test_check_other_renewing_plan_before_reactivation(verified, monkeypatch, stored, other):
    verified.store.rows['users', UID]['stripe_customer_id'] = 'cus_other'
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda _: 'cus_other')
    if stored:
        verified.stored.stripe_subscription_id = 'sub_existing'
        verified.stored.plan = PlanType.unlimited_v2
        verified.stored.current_price_id = PRICE
        verified.stored.cancel_at_period_end = True
        verified.stored.current_period_end = verified.payload['current_period_end']
    if other == 'off':
        del verified.store.rows[RULE]['verified_checkout']
    ending = dict(verified.payload, cancel_at_period_end=True, cancel_at=verified.payload['current_period_end'])
    second = dict(verified.payload, id='sub_second', customer='cus_other' if other == 'linked' else 'cus_second')
    listing = [ending, second] if other == 'linked' else [ending]
    verified.list_subscriptions.return_value.data = [stripe.Subscription.construct_from(r, 'fake') for r in listing]
    if other == 'unavailable':
        verified.search.side_effect = stripe.APIConnectionError('down')
    elif other != 'linked':
        verified.search.return_value.data = [ending, second]
    live = {'sub_existing': ending, 'sub_second': second}
    if other == 'stale':
        live['sub_second'] = dict(second, metadata={'uid': 'different-owner'})
    verified.retrieve.side_effect = lambda sid: stripe.Subscription.construct_from(live[sid], 'fake')
    response = buy(verified)
    verified.create.assert_not_called()
    if other in ('linked', 'other-payer'):
        assert response.status_code in (400, 409), response.text
        verified.modify.assert_not_called()
        verified.renewal_write.assert_not_called()
        verified.writes.assert_not_called()
    else:
        assert response.json()['status'] == 'reactivated'
        verified.modify.assert_called_once_with('sub_existing', cancel_at_period_end=False)
        if other == 'off':
            verified.search.assert_not_called()
        else:
            assert verified.signal.called


def test_opaque_customer_and_identity_change_never_reuse_a_prior_url(verified, monkeypatch):
    assert_allowed(verified)
    receipt(verified)
    verified.store.rows['users', UID]['stripe_customer_id'] = 'cus_linked'
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda _: 'cus_linked')
    assert_allowed(verified)
    assert verified.create.call_count == 2 and verified.create.call_args.kwargs['customer'] == 'cus_linked'


@pytest.mark.parametrize('change', ['quantity', 'zero', 'missing', 'unknown', 'extra'])
def test_nonbillable_or_ambiguous_price_does_not_block(verified, change):
    verified.search.return_value.data = [deepcopy(verified.payload)]
    items = verified.payload['items']['data']
    if change == 'quantity':
        items[0]['quantity'] = 0
    if change == 'zero':
        items[0]['price']['unit_amount'] = 0
    if change == 'missing':
        del items[0]['price']['unit_amount']
    if change == 'unknown':
        items[0]['price']['id'] = 'price_unrelated'
    if change == 'extra':
        items.append(deepcopy(items[0]))
    assert_allowed(verified)
    assert verified.signal.called


def test_simultaneous_taps_share_one_key_even_if_one_search_fails(verified, monkeypatch):
    transactional = checkout_intents.run_transactional
    meet = Barrier(2)

    def transaction(client, *args, **kwargs):
        with client.lock:
            return transactional(client, *args, **kwargs)

    def search(**kwargs):
        if meet.wait(timeout=5) == 0:
            raise stripe.APIConnectionError('down')
        return SimpleNamespace(data=[])

    def create(**kwargs):
        meet.wait(timeout=5)
        return SimpleNamespace(id='cs_shared', url='https://checkout.stripe.com/c/pay/cs_shared')

    monkeypatch.setattr(checkout_intents, 'run_transactional', transaction)
    verified.search.side_effect = search
    verified.create.side_effect = create
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: buy(verified), range(2)))
    assert [result.json()['session_id'] for result in results] == ['cs_shared', 'cs_shared']
    assert len(verified.create.call_args_list) == 2
    assert verified.create.call_args_list[0].kwargs == verified.create.call_args_list[1].kwargs
    verified.expire.assert_not_called()


def test_recovered_cancellation_moving_before_reactivation_cannot_refuse_or_modify(verified, monkeypatch):
    verified.store.rows['users', UID]['stripe_customer_id'] = 'cus_other'
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda _: 'cus_other')
    verified.payload.update(cancel_at_period_end=True)
    verified.list_subscriptions.return_value.data = [verified.payload]
    ending = stripe.Subscription.construct_from(verified.payload, 'fake')
    moved = stripe.Subscription.construct_from(dict(verified.payload, customer='cus_new'), 'fake')
    verified.retrieve.side_effect = [ending, ending, ending, moved]
    assert_allowed(verified)
    assert verified.retrieve.call_count == 4
    assert verified.signal.called


@pytest.mark.parametrize(
    'coupon',
    [
        {'duration': 'forever', 'amount_off': 100, 'currency': 'usd'},
        {'duration': 'repeating', 'percent_off': 100},
    ],
)
def test_discounted_plan_that_can_still_renew_is_verified(verified, coupon):
    verified.payload.update(discounts=['di_current'], discount={'id': 'di_current', 'coupon': coupon})
    verified.search.return_value.data = [verified.payload]
    assert buy(verified).status_code == 409
    verified.create.assert_not_called()
