"""Checkout must prove a stored Stripe subscription ended before creating another.

Refs #21869. These tests execute the real HTTP checkout, eligibility, reactivation
and Checkout-session builder with fake persistence and real Stripe SDK objects.
Stripe status contract: https://docs.stripe.com/api/subscriptions/object#subscription_object-status
"""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
import stripe

from models.users import PlanType, Subscription, SubscriptionStatus
from database import checkout_intents
from routers import payment
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import checkout_plan_check

UID = 'checkout-owner'
# The default checkout target is the new-buyer single plan (Omi Pro /
# unlimited_v2): a buyer with no current paid subscription and no platform
# header may only start on it (2026-10-24 ruling), so the eligibility flows
# below are exercised through the plan a header-less first-time buyer can
# actually buy. OTHER_PRICE (Plus) remains a legal plan-change target.
PRICE = 'price_checkout_current'
OTHER_PRICE = 'price_checkout_other'


@pytest.fixture
def checkout(monkeypatch):
    now = int(datetime.now(timezone.utc).timestamp())
    state = SimpleNamespace(
        stored=Subscription(
            plan=PlanType.unlimited,
            status=SubscriptionStatus.active,
            current_period_end=now - 86400,
            stripe_subscription_id='sub_existing',
            current_price_id=PRICE,
        ),
        payload={
            'id': 'sub_existing',
            'object': 'subscription',
            'status': 'active',
            'current_period_end': now + 86400,
            'cancel_at_period_end': False,
            'customer': 'cus_existing',
            'metadata': {'uid': UID},
            'items': {'data': [{'price': {'id': PRICE, 'recurring': {'interval': 'month'}}}]},
        },
    )
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', PRICE)
    monkeypatch.setenv('STRIPE_PLUS_MONTHLY_PRICE_ID', OTHER_PRICE)
    monkeypatch.setattr(payment, 'is_purchasable_price_id', lambda price: price in (PRICE, OTHER_PRICE))
    monkeypatch.setattr(payment.users_db, 'get_user_subscription', lambda uid, **kwargs: state.stored)
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: None)
    monkeypatch.setattr(
        payment.users_db,
        'get_existing_user_subscription_and_fields',
        lambda uid, fields: (state.stored, {'stripe_customer_id': None}),
    )
    # No Google Play history or pending Play purchase for these Stripe readers.
    monkeypatch.setattr(payment.subscription_utils.play_subscriptions_db, 'get_user_fields', lambda uid: {})
    monkeypatch.setattr(payment.play_subscriptions_db, 'is_play_customer', lambda uid: False)
    state.writes = MagicMock()
    state.store = StrictFirestore({('users', UID): {}})
    monkeypatch.setattr(checkout_intents, 'get_data_plane_firestore_client', lambda: state.store)
    monkeypatch.setattr(checkout_intents, 'rollout', lambda _: 'qa')
    state.expire = MagicMock(return_value={'status': 'expired'})
    monkeypatch.setattr(stripe.checkout.Session, 'expire', state.expire)
    state.search = MagicMock(return_value=SimpleNamespace(data=[]))
    state.customer = MagicMock(return_value=SimpleNamespace(id='cus_pending'))
    state.sessions = MagicMock(return_value=SimpleNamespace(data=[]))
    monkeypatch.setattr(stripe.Subscription, 'search', state.search)
    monkeypatch.setattr(stripe.Customer, 'create', state.customer)
    monkeypatch.setattr(stripe.checkout.Session, 'list', state.sessions)
    monkeypatch.setattr(
        stripe.checkout.Session,
        'retrieve',
        MagicMock(return_value=stripe.checkout.Session.construct_from({'id': 'cs_test', 'status': 'expired'}, 'fake')),
    )
    state.customer_writes = MagicMock()
    monkeypatch.setattr(payment.users_db, 'update_user_subscription', state.writes)
    monkeypatch.setattr(payment.users_db, 'set_stripe_customer_id', state.customer_writes)
    monkeypatch.setattr(payment, 'set_credits_invalidation_signal', MagicMock())
    state.retrieve = MagicMock(
        side_effect=lambda subscription_id: stripe.Subscription.construct_from(state.payload, 'sk_test_not_real')
    )
    state.modify = MagicMock(return_value={'status': 'active', 'cancel_at_period_end': False})
    state.renewal_write = MagicMock(return_value=True)
    monkeypatch.setattr(payment.users_db, 'set_stripe_renewal_state', state.renewal_write)
    state.list_subscriptions = MagicMock(return_value=SimpleNamespace(data=[]))
    state.create = MagicMock(return_value=SimpleNamespace(id='cs_test', url='https://checkout.stripe.test/session'))
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', state.retrieve)
    monkeypatch.setattr(payment.stripe.Subscription, 'modify', state.modify)
    monkeypatch.setattr(payment.stripe.Subscription, 'list', state.list_subscriptions)
    monkeypatch.setattr(payment.stripe.Price, 'retrieve', MagicMock(return_value=SimpleNamespace(currency='usd')))
    monkeypatch.setattr(payment.stripe.checkout.Session, 'create', state.create)
    monkeypatch.setattr(payment.stripe_utils, 'base_url', 'https://omi.test/')
    app = FastAPI()
    app.include_router(payment.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: UID
    with TestClient(app) as client:
        state.client = client
        yield state


def request_checkout(checkout, price=PRICE):
    return checkout.client.post('/v1/payments/checkout-session', json={'price_id': price})


def assert_no_new_billing(checkout):
    checkout.create.assert_not_called()
    checkout.customer_writes.assert_not_called()


@pytest.mark.parametrize('status', ['active', 'trialing', 'past_due', 'unpaid', 'paused', 'incomplete', 'unknown'])
@pytest.mark.parametrize('stored_plan', [PlanType.unlimited, PlanType.basic])
def test_checkout_first_never_creates_a_second_nonterminal_subscription(checkout, status, stored_plan):
    checkout.stored.plan = stored_plan
    checkout.payload['status'] = status
    # No subscription-read heal has run: the real validity projection still says Free.
    assert payment.users_db.get_user_valid_subscription(UID).plan == PlanType.basic
    response = request_checkout(checkout)
    assert response.status_code == 409
    assert_no_new_billing(checkout)
    checkout.modify.assert_not_called()
    checkout.writes.assert_not_called()
    checkout.list_subscriptions.assert_not_called()


@pytest.mark.parametrize('field', ['current_period_end', 'items', 'customer'])
def test_active_subscription_does_not_need_entitlement_fields_to_block_duplicate_checkout(checkout, field):
    checkout.payload.pop(field)
    assert request_checkout(checkout).status_code == 409
    assert_no_new_billing(checkout)


@pytest.mark.parametrize('status', ['canceled', 'incomplete_expired'])
def test_terminal_subscription_permits_a_new_checkout(checkout, status):
    checkout.payload['status'] = status
    response = request_checkout(checkout)
    assert response.status_code == 200
    assert response.json()['session_id'] == 'cs_test'
    checkout.create.assert_called_once()
    checkout.modify.assert_not_called()
    checkout.writes.assert_not_called()


def test_new_buyer_without_a_stored_subscription_id_keeps_checkout(checkout):
    checkout.stored = Subscription(plan=PlanType.basic, status=SubscriptionStatus.active)
    assert request_checkout(checkout).status_code == 200
    assert checkout.create.call_args.kwargs['currency'] == 'usd'
    checkout.create.assert_called_once()
    checkout.retrieve.assert_not_called()


def test_new_buyer_retired_price_rejected_on_every_platform_at_http_layer(checkout, monkeypatch):
    """Omi Pro is the only plan sold: a buyer with no current paid subscription
    posting a retired (Plus) price gets 400 on every platform, desktop and a
    missing header included. The kill switch restores the old checkout."""
    checkout.stored = Subscription(plan=PlanType.basic, status=SubscriptionStatus.active)

    for platform in ('ios', 'android', 'web', 'macos', 'windows'):
        response = checkout.client.post(
            '/v1/payments/checkout-session',
            json={'price_id': OTHER_PRICE},
            headers={'X-App-Platform': platform},
        )
        assert response.status_code == 400, platform
        assert 'Omi Pro' in response.json()['detail'], platform
    assert request_checkout(checkout, OTHER_PRICE).status_code == 400
    assert_no_new_billing(checkout)

    assert request_checkout(checkout, PRICE).status_code == 200

    monkeypatch.setenv('NEW_BUYER_SINGLE_PLAN_ENABLED', 'false')
    assert (
        checkout.client.post(
            '/v1/payments/checkout-session',
            json={'price_id': OTHER_PRICE},
            headers={'X-App-Platform': 'ios'},
        ).status_code
        == 200
    )


def test_referral_without_stripe_subscription_keeps_checkout(checkout):
    checkout.stored.stripe_subscription_id = None
    checkout.stored.current_period_end = checkout.payload['current_period_end']
    assert request_checkout(checkout, PRICE).status_code == 200
    checkout.create.assert_called_once()
    checkout.retrieve.assert_not_called()


def test_missing_local_id_still_recovers_cancel_scheduled_subscription(checkout, monkeypatch):
    checkout.stored = Subscription(plan=PlanType.basic, status=SubscriptionStatus.active)
    checkout.payload['cancel_at_period_end'] = True
    monkeypatch.setattr(payment.users_db, 'get_stripe_customer_id', lambda uid: 'cus_existing')
    checkout.list_subscriptions.return_value.data = [
        stripe.Subscription.construct_from(checkout.payload, 'sk_test_not_real')
    ]
    response = request_checkout(checkout)
    assert response.status_code == 200
    assert response.json()['status'] == 'reactivated'
    checkout.modify.assert_called_once_with('sub_existing', cancel_at_period_end=False)
    assert_no_new_billing(checkout)


def test_one_time_payment_intent_grant_is_not_treated_as_a_stripe_subscription(checkout):
    checkout.stored.stripe_subscription_id = 'pi_one_time_grant'
    assert request_checkout(checkout).status_code == 200
    checkout.create.assert_called_once()
    checkout.retrieve.assert_not_called()


def test_definitively_missing_subscription_permits_checkout(checkout):
    checkout.retrieve.side_effect = stripe.InvalidRequestError(
        'No such subscription', 'id', code='resource_missing', http_status=404
    )
    assert request_checkout(checkout).status_code == 200
    checkout.create.assert_called_once()


@pytest.mark.parametrize(
    'error',
    [
        stripe.APIConnectionError('secret-provider-response'),
        stripe.AuthenticationError('secret-provider-response'),
        stripe.InvalidRequestError('secret-provider-response', 'id', code='parameter_invalid', http_status=400),
        stripe.InvalidRequestError('secret-provider-response', 'id', code='different_error', http_status=404),
    ],
)
def test_stripe_uncertainty_is_retryable_and_never_falls_through_to_checkout(checkout, error, caplog):
    checkout.retrieve.side_effect = error
    response = request_checkout(checkout)
    assert response.status_code == 503
    assert 'try again' in response.json()['detail'].lower()
    assert 'secret-provider-response' not in response.text + caplog.text
    assert_no_new_billing(checkout)


def test_missing_status_is_unavailable_not_proof_the_subscription_ended(checkout):
    checkout.payload.pop('status')
    assert request_checkout(checkout).status_code == 503
    assert_no_new_billing(checkout)


def test_cancel_scheduled_same_price_reactivates_without_a_second_subscription(checkout):
    checkout.payload['cancel_at_period_end'] = True
    response = request_checkout(checkout)
    assert response.status_code == 200
    assert response.json()['status'] == 'reactivated'
    checkout.modify.assert_called_once_with('sub_existing', cancel_at_period_end=False)
    assert_no_new_billing(checkout)


def test_cancel_scheduled_different_price_cannot_fall_through_to_checkout(checkout):
    checkout.payload['cancel_at_period_end'] = True
    assert request_checkout(checkout, OTHER_PRICE).status_code == 409
    assert_no_new_billing(checkout)
    checkout.modify.assert_not_called()


def test_cancel_scheduled_legacy_price_reactivation_is_not_blocked_by_single_plan_rule(checkout):
    """2026-10-24 ruling preserves existing subscribers: a cancel-scheduled
    subscriber reactivating their own legacy (Plus) price succeeds even from a
    client with no platform header — the single-plan guard runs after this
    subscriber escape."""
    checkout.payload['cancel_at_period_end'] = True
    checkout.payload['items'] = {'data': [{'price': {'id': OTHER_PRICE, 'recurring': {'interval': 'month'}}}]}
    response = request_checkout(checkout, OTHER_PRICE)
    assert response.status_code == 200
    assert response.json()['status'] == 'reactivated'
    checkout.modify.assert_called_once_with('sub_existing', cancel_at_period_end=False)
    assert_no_new_billing(checkout)


@pytest.mark.parametrize('failure', ['modify', 'persist', 'modify_missing'])
def test_failed_reactivation_never_starts_fresh_checkout(checkout, failure):
    checkout.payload['cancel_at_period_end'] = True
    if failure == 'modify_missing':
        checkout.modify.side_effect = stripe.InvalidRequestError(
            'Missing during modification', 'id', code='resource_missing', http_status=404
        )
    elif failure == 'modify':
        checkout.modify.side_effect = stripe.APIConnectionError('Unavailable')
    else:
        checkout.renewal_write.side_effect = RuntimeError('Persistence unavailable')
    assert request_checkout(checkout).status_code == 503
    assert_no_new_billing(checkout)


def test_active_plan_change_must_use_upgrade_not_a_second_subscription(checkout):
    checkout.stored.current_period_end = checkout.payload['current_period_end']
    assert request_checkout(checkout, OTHER_PRICE).status_code == 409
    assert_no_new_billing(checkout)


def _plan_on_another_customer(checkout, **changes):
    """The stored subscription ended; a 13-day-old plan lives on a customer the account does not name."""
    now = int(datetime.now(timezone.utc).timestamp())
    ended = dict(checkout.payload, status='canceled')
    other = dict(
        checkout.payload,
        id='sub_other',
        customer='cus_other',
        created=now - 13 * 86400,
        current_period_end=now + 300 * 86400,
        **changes,
    )
    rows = {'sub_existing': ended, 'sub_other': other}
    checkout.retrieve.side_effect = lambda sid: stripe.Subscription.construct_from(rows[sid], 'fake')
    # The index can lag: it still calls the plan active, and the re-read by id decides.
    hit = dict(other, status='active')
    checkout.search.return_value = SimpleNamespace(data=[stripe.Subscription.construct_from(hit, 'fake')])


@pytest.mark.parametrize(
    'status,linked', [('active', PlanType.unlimited_v2), ('trialing', PlanType.unlimited_v2), ('past_due', 'basic')]
)
def test_plan_on_another_customer_blocks_a_second_one_and_is_linked(checkout, status, linked):
    _plan_on_another_customer(checkout, status=status)
    refused = checkout_plan_check.checkout_metrics.ATTEMPTS.labels('qa', 'guard_409')
    before = refused._value.get()
    response = request_checkout(checkout)
    assert response.status_code == 409
    assert response.json()['detail'] == payment.EXISTING_SUBSCRIPTION_DETAIL
    assert refused._value.get() == before + 1
    assert_no_new_billing(checkout)
    checkout.writes.assert_called_once()
    (uid, row), fence = checkout.writes.call_args.args, checkout.writes.call_args.kwargs['stripe_write']
    assert (uid, row['plan'], row['stripe_subscription_id']) == (UID, linked, 'sub_other')
    if status == 'past_due':
        # An unpaid renewal is linked without access, exactly as the webhook stores it.
        assert row == payment._build_subscription_from_stripe_object(checkout.retrieve('sub_other')).model_dump()
    assert (fence.previous, fence.customer, fence.previous_customer) == (checkout.stored, 'cus_other', None)


@pytest.mark.parametrize('access', ['grant', 'play'])
def test_refusal_never_replaces_other_access(checkout, access):
    _plan_on_another_customer(checkout)
    if access == 'grant':
        checkout.stored.stripe_subscription_id = 'pi_one_time_grant'
        checkout.stored.current_period_end = checkout.payload['current_period_end']
    else:
        checkout.stored.provider = 'play'
    assert request_checkout(checkout).status_code == 409
    checkout.writes.assert_not_called()


@pytest.mark.parametrize('failure', ['ownership', 'stripe', 'write'])
def test_refusal_stands_when_the_plan_cannot_be_linked(checkout, failure):
    _plan_on_another_customer(checkout)
    hits = checkout.search.return_value
    if failure == 'ownership':
        # Another customer between the search and the read by id is not proof.
        moved = SimpleNamespace(data=[stripe.Subscription.construct_from(dict(hits.data[0], customer='cus_x'), 'fake')])
        checkout.search.side_effect = [hits, moved]
    elif failure == 'stripe':
        checkout.search.side_effect = [hits, stripe.APIConnectionError('offline')]
    else:
        checkout.writes.side_effect = RuntimeError('database down')
    assert request_checkout(checkout).status_code == 409
    assert checkout.writes.call_count == int(failure == 'write')
    assert_no_new_billing(checkout)


@pytest.mark.parametrize(
    'changes',
    [
        {'status': 'canceled'},
        {'status': 'incomplete_expired'},
        {'cancel_at_period_end': True},
        {'cancel_at': 4102444800},
        {'metadata': {'uid': UID, 'app_id': 'creator-app'}},
        {'metadata': {'uid': 'someone-else'}},
        {'items': {'data': [{'price': {'id': 'price_not_a_plan'}}]}},
    ],
    ids=['canceled', 'expired', 'set-to-end', 'fixed-end', 'creator-app', 'other-owner', 'other-product'],
)
def test_nothing_renewing_on_another_customer_keeps_checkout(checkout, changes):
    _plan_on_another_customer(checkout, **changes)
    assert request_checkout(checkout).status_code == 200
    checkout.create.assert_called_once()
    checkout.writes.assert_not_called()


def test_guard_off_never_searches_for_other_plans(checkout, monkeypatch):
    monkeypatch.setattr(checkout_intents, 'rollout', lambda _: 'legacy')
    _plan_on_another_customer(checkout)
    assert request_checkout(checkout).status_code == 200
    checkout.search.assert_not_called()


def test_failed_plan_search_never_blocks_a_buyer_but_marks_the_purchase(checkout):
    checkout.payload['status'] = 'canceled'
    checkout.search.side_effect = stripe.APIConnectionError('offline')
    assert request_checkout(checkout).status_code == 200
    params = checkout.create.call_args.kwargs
    assert (
        params['metadata']['omi_plan_check'] == params['subscription_data']['metadata']['omi_plan_check'] == 'pending'
    )


@pytest.mark.parametrize('first_tap', ['searched', 'marked'])
def test_double_tap_in_a_partial_outage_gets_one_session(checkout, first_tap):
    """Stripe answered only one tap's plan search: both share a key, so the second must send the first one's mark."""
    checkout.payload['status'] = 'canceled'
    if first_tap == 'searched':
        checkout.search.side_effect = stripe.APIConnectionError('offline')
    session, sent = checkout.create.return_value, []

    def create(**params):
        marked = params['metadata'].get('omi_plan_check'), params['subscription_data']['metadata'].get('omi_plan_check')
        sent.append((params['idempotency_key'], marked))
        if marked != ((None, None) if first_tap == 'searched' else ('pending', 'pending')):
            raise stripe.IdempotencyError('Keys can only be used with the same parameters')
        return session

    checkout.create.side_effect = create
    response = request_checkout(checkout)
    assert (response.status_code, response.json()['session_id']) == (200, 'cs_test')
    assert len(sent) == 2 and sent[0][0] == sent[1][0], 'a second key would open a second payable checkout'


def test_different_terms_under_one_key_are_still_refused(checkout):
    checkout.payload['status'] = 'canceled'
    checkout.create.side_effect = stripe.IdempotencyError('Keys can only be used with the same parameters')
    assert request_checkout(checkout).status_code == 409
    assert checkout.create.call_count == 2


def test_answered_plan_search_leaves_no_mark(checkout):
    checkout.payload['status'] = 'canceled'
    assert request_checkout(checkout).status_code == 200
    assert 'omi_plan_check' not in checkout.create.call_args.kwargs['subscription_data']['metadata']


def _marked_event(mark='pending', status='active', kind='customer.subscription.updated', **metadata):
    row = {'id': 'sub_new', 'status': status, 'metadata': {'uid': UID, 'omi_plan_check': mark, **metadata}}
    return {'id': 'evt_1', 'type': kind, 'data': {'object': row}}


def test_only_a_live_marked_consumer_plan_is_checked_later():
    assert checkout_plan_check.wants(_marked_event())
    assert checkout_plan_check.wants(_marked_event(status='trialing', kind='customer.subscription.created'))
    assert not checkout_plan_check.wants(_marked_event(mark='clear'))
    assert not checkout_plan_check.wants(_marked_event(status='incomplete'))
    assert not checkout_plan_check.wants(_marked_event(app_id='creator-app'))
    assert not checkout_plan_check.wants(_marked_event(kind='customer.subscription.deleted'))


@pytest.mark.parametrize(
    'other,result',
    [
        ({'status': 'active'}, 'duplicate'),
        ({'status': 'past_due'}, 'duplicate'),
        ({'status': 'past_due', 'cancel_at_period_end': True}, 'duplicate'),
        ({'status': 'active', 'cancel_at': 4102444800}, 'clear'),
        ({'status': 'canceled'}, 'clear'),
    ],
    ids=['active', 'past-due', 'past-due-set-to-end', 'fixed-end', 'canceled'],
)
def test_later_check_records_the_answer_and_cancels_nothing(checkout, monkeypatch, other, result):
    _plan_on_another_customer(checkout, **other)
    # The search also returns the marked purchase itself; it is not its own duplicate.
    checkout.search.return_value.data.append(
        stripe.Subscription.construct_from(dict(checkout.payload, id='sub_new'), 'fake')
    )
    cancel = MagicMock()
    monkeypatch.setattr(stripe.Subscription, 'cancel', cancel)
    asyncio.run(checkout_plan_check.run(_marked_event()))
    checkout.modify.assert_called_once_with('sub_new', metadata={'omi_plan_check': result})
    cancel.assert_not_called()


@pytest.mark.parametrize('error', [stripe.APIConnectionError('offline'), RuntimeError('unexpected')])
def test_later_check_stays_pending_and_never_stops_the_webhook_tasks(checkout, error):
    checkout.search.side_effect = error
    asyncio.run(checkout_plan_check.run(_marked_event()))
    checkout.modify.assert_not_called()


def test_webhook_schedules_the_later_check(monkeypatch):
    async def dispatched(*args):
        return {'status': 'success'}

    async def observed(event):
        return None

    checked = MagicMock()

    async def run(event):
        checked(event['data']['object']['id'])

    monkeypatch.setattr(payment.stripe_utils, 'parse_event', lambda *args: _marked_event())
    monkeypatch.setattr(payment, 'dispatch_with_ledger', dispatched)
    monkeypatch.setattr(payment, 'observe_verified_event', observed)
    monkeypatch.setattr(payment.superwall_revenue, 'wants', lambda event: False)
    monkeypatch.setattr(checkout_plan_check, 'run', run)
    app = FastAPI()
    app.include_router(payment.router)
    assert TestClient(app).post('/v1/stripe/webhook', content=b'{}').status_code == 200
    checked.assert_called_once_with('sub_new')
