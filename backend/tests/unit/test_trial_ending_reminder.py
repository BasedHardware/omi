"""A free trial's first charge is announced before it happens.

Support saw readers surprised by the full-price charge when a 7-day trial ended, and the in-app
30-day trial offer promises "We'll remind you before anything is charged". Stripe's
`customer.subscription.trial_will_end` (three days before the end) now sends that reminder once,
only to the account that owns the trial, and Checkout states the charge above its button.
"""

import asyncio
from types import SimpleNamespace

import fakeredis
import pytest
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.testclient import TestClient

from config.plan_catalog import RECOGNIZED_STRIPE_PRICE_PLAN_TYPES
from database import redis_db
from models.users import PlanType, Subscription
from routers import payment
from utils import trial_reminder
from utils.notification_dispatch import NotificationDispatchOutcome, NotificationDispatchStatus
import utils.stripe as stripe_utils

NOW = 1_794_000_000
DAY = 86_400
PAID_PRICE = next(k for k, v in RECOGNIZED_STRIPE_PRICE_PLAN_TYPES.items() if v == PlanType.unlimited_v2)


def _trial(**changes):
    sub = {
        'id': 'sub-trial',
        'status': 'trialing',
        'trial_end': NOW + 3 * DAY,
        'cancel_at_period_end': False,
        'metadata': {'uid': 'user-trial'},
        'items': {
            'data': [
                {
                    'quantity': 1,
                    'price': {
                        'id': PAID_PRICE,
                        'currency': 'usd',
                        'unit_amount': 26991,
                        'recurring': {'interval': 'year'},
                    },
                }
            ]
        },
    }
    sub.update(changes)
    return sub


def test_trialing_paid_plan_names_the_charge_and_when():
    body = trial_reminder.trial_ending_reminder_body('user-trial', _trial(), NOW)
    assert body == (
        'Your Omi Pro trial ends Nov 9, 2026 at 9:20 PM UTC. '
        'You pay US$269.91 on Nov 9, 2026, then US$269.91 a year.'
    )


def test_monthly_trial_gets_the_existing_reminder_with_monthly_terms():
    monthly = _trial()
    monthly['items']['data'][0]['price'].update({'unit_amount': 2999, 'recurring': {'interval': 'month'}})
    assert trial_reminder.trial_ending_reminder_body('user-trial', monthly, NOW) == (
        'Your Omi Pro trial ends Nov 9, 2026 at 9:20 PM UTC. ' 'You pay US$29.99 on Nov 9, 2026, then US$29.99 a month.'
    )


def test_reminder_uses_the_account_timezone_for_trial_end():
    body = trial_reminder.trial_ending_reminder_body('user-trial', _trial(), NOW, timezone_name='America/Los_Angeles')
    assert body == (
        'Your Omi Pro trial ends Nov 9, 2026 at 1:20 PM PST. '
        'You pay US$269.91 on Nov 9, 2026, then US$269.91 a year.'
    )


@pytest.mark.parametrize(
    'changes',
    [
        {'status': 'active'},
        {'cancel_at_period_end': True},
        {'cancel_at': NOW + 3 * DAY},
        {'trial_end': NOW - 1},
        {'metadata': {'uid': 'someone-else'}},
        {'collection_method': 'send_invoice'},
    ],
    ids=['not-trialing', 'cancelling', 'cancel-at', 'ended', 'foreign', 'invoiced'],
)
def test_no_reminder_when_nothing_unexpected_will_be_charged(changes):
    assert trial_reminder.trial_ending_reminder_body('user-trial', _trial(**changes), NOW) is None


# A discount whose next charge we would have to guess: the reminder still goes, without an amount.
NO_AMOUNT = (
    'Your Omi Pro trial ends Nov 9, 2026 at 9:20 PM UTC. '
    'Your Annual plan starts then; future charges are US$269.91 a year.'
)

ONCE_199 = {
    'id': 'omi-yearly-switch-first-year-199',
    'amount_off': 7091,
    'percent_off': None,
    'currency': 'usd',
    'duration': 'once',
}


def _discounted(coupon=ONCE_199, **changes):
    return _trial(discount={'id': 'di_1', 'coupon': coupon}, discounts=['di_1'], **changes)


def test_one_time_fixed_coupon_names_the_discounted_first_charge_and_the_list_price_after():
    body = trial_reminder.trial_ending_reminder_body('user-trial', _discounted(), NOW)
    assert body == (
        'Your Omi Pro trial ends Nov 9, 2026 at 9:20 PM UTC. ' 'You pay US$199 on Nov 9, 2026, then US$269.91 a year.'
    )


def test_one_time_fixed_coupon_on_a_monthly_price():
    sub = _discounted(coupon={**ONCE_199, 'amount_off': 1000})
    sub['items']['data'][0]['price'].update({'unit_amount': 2999, 'recurring': {'interval': 'month'}})
    assert trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW) == (
        'Your Omi Pro trial ends Nov 9, 2026 at 9:20 PM UTC. ' 'You pay US$19.99 on Nov 9, 2026, then US$29.99 a month.'
    )


def test_a_coupon_sent_as_an_id_is_read_from_stripe():
    asked = []

    def retrieve(coupon_id):
        asked.append(coupon_id)
        return ONCE_199

    sub = _discounted(coupon='omi-yearly-switch-first-year-199')
    body = trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW, retrieve_coupon=retrieve)
    assert asked == ['omi-yearly-switch-first-year-199']
    assert 'You pay US$199 on Nov 9, 2026, then US$269.91 a year.' in body


def test_a_coupon_that_cannot_be_read_is_reminded_without_an_amount():
    def fail(_coupon_id):
        raise ConnectionError('stripe down')

    sub = _discounted(coupon='omi-yearly-switch-first-year-199')
    assert trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW, retrieve_coupon=fail) == NO_AMOUNT
    assert trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW) == NO_AMOUNT


@pytest.mark.parametrize(
    'sub',
    [
        _discounted(coupon={**ONCE_199, 'amount_off': None, 'percent_off': 100.0, 'duration': 'repeating'}),
        _discounted(coupon={**ONCE_199, 'amount_off': None, 'percent_off': 25.0}),
        _discounted(coupon={**ONCE_199, 'duration': 'repeating'}),
        _discounted(coupon={**ONCE_199, 'duration': 'forever'}),
        _discounted(coupon={**ONCE_199, 'currency': 'eur'}),
        _discounted(coupon={**ONCE_199, 'amount_off': 26991}),
        _discounted(coupon={**ONCE_199, 'amount_off': 30000}),
        _trial(discount={'id': 'di_1', 'coupon': ONCE_199}, discounts=['di_1', 'di_2']),
        _trial(discounts=['di_1']),
        _trial(discount={'id': 'di_1'}, discounts=['di_1']),
    ],
    ids=[
        'included-year',
        'percent-off',
        'repeating',
        'forever',
        'currency-mismatch',
        'amount-off-equals-price',
        'amount-off-above-price',
        'several-discounts',
        'ids-only-no-discount-object',
        'no-coupon',
    ],
)
def test_any_other_discount_shape_is_reminded_without_an_amount(sub):
    body = trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW, retrieve_coupon=lambda _id: ONCE_199)
    assert body == NO_AMOUNT


@pytest.mark.parametrize(
    'changes',
    [{'cancel_at_period_end': True}, {'status': 'active'}, {'trial_end': NOW}, {'metadata': {'uid': 'other'}}],
)
def test_a_discounted_trial_that_will_not_convert_still_sends_nothing(changes):
    sub = _discounted(coupon={**ONCE_199, 'amount_off': None, 'percent_off': 25.0}, **changes)
    assert trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW) is None


def test_an_item_level_discount_is_reminded_without_an_amount():
    sub = _discounted()
    sub['items']['data'][0]['discounts'] = ['di_item']
    assert trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW) == NO_AMOUNT


def test_unknown_price_sends_nothing():
    sub = _trial()
    sub['items']['data'][0]['price']['id'] = 'price_not_omi'
    assert trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW) is None


def test_checkout_terms_state_amount_and_interval():
    assert trial_reminder.checkout_trial_terms(7, 26991, 'usd', 'year') == (
        'No charge today. When your 7-day free trial ends, your card is charged US$269.91 a year, '
        'less any code you apply, until you cancel. Cancel in the Omi app before the trial ends and you pay nothing.'
    )
    assert trial_reminder.checkout_trial_terms(7, None, 'usd', None).startswith('No charge today.')


def test_trial_checkout_session_carries_the_terms(monkeypatch):
    captured = {}
    price = SimpleNamespace(currency='usd', unit_amount=2999, recurring={'interval': 'month'})
    monkeypatch.setattr(stripe_utils.stripe.Price, 'retrieve', lambda price_id: price)
    monkeypatch.setattr(
        stripe_utils.stripe.checkout.Session,
        'create',
        lambda **params: captured.update(params) or SimpleNamespace(url='u', id='cs'),
    )
    stripe_utils.create_subscription_checkout_session('uid', PAID_PRICE, 'idem', trial_period_days=7)
    assert captured['subscription_data']['trial_period_days'] == 7
    assert captured['custom_text']['submit']['message'] == (
        'No charge today. When your 7-day free trial ends, your card is charged US$29.99 a month, '
        'less any code you apply, until you cancel. Cancel in the Omi app before the trial ends and you pay nothing. '
        'All amounts are in USD (US dollars).'
    )

    captured.clear()
    stripe_utils.create_subscription_checkout_session('uid', PAID_PRICE, 'idem')
    assert captured['custom_text']['submit']['message'] == 'All amounts are in USD (US dollars).'


@pytest.fixture
def lane(monkeypatch):
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', PAID_PRICE)
    state = SimpleNamespace(
        stored=Subscription(plan=PlanType.unlimited, stripe_subscription_id='sub-trial'),
        claims={},
        sent=set(),
        notifications=[],
        claim_error=None,
        live=None,
        delivery_status=NotificationDispatchStatus.DISPATCHED,
        delivered=1,
    )

    async def run_blocking(_executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def claim(uid, subscription_id, trial_end):
        if state.claim_error:
            raise state.claim_error
        marker = (uid, subscription_id, trial_end)
        if marker in state.sent:
            return 'sent', None
        if marker in state.claims:
            return 'pending', None
        token = f'claim-{trial_end}'
        state.claims[marker] = token
        return 'claimed', token

    def release(uid, subscription_id, trial_end, token):
        marker = (uid, subscription_id, trial_end)
        if state.claims.get(marker) != token:
            return False
        del state.claims[marker]
        return True

    def complete(uid, subscription_id, trial_end, token):
        marker = (uid, subscription_id, trial_end)
        if state.claims.get(marker) != token:
            return False
        del state.claims[marker]
        state.sent.add(marker)
        return True

    monkeypatch.setattr(payment, 'run_blocking', run_blocking)
    monkeypatch.setattr(payment.users_db, 'get_user_subscription', lambda _uid: state.stored)
    monkeypatch.setattr(payment, 'claim_trial_ending_notification', claim)
    monkeypatch.setattr(payment, 'release_trial_ending_notification_claim', release)
    monkeypatch.setattr(payment, 'complete_trial_ending_notification_claim', complete)
    monkeypatch.setattr(payment.time, 'time', lambda: NOW)
    monkeypatch.setattr(payment.notification_db, 'resolve_user_timezone', lambda _uid: 'UTC')
    monkeypatch.setattr(payment.prepaid_code_config, 'is_prepaid_subscription', lambda _subscription: False)

    def retrieve(_subscription_id):
        current = state.live or _trial()
        return SimpleNamespace(to_dict=lambda: current)

    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', retrieve)

    def dispatch(intent):
        if state.delivery_status == NotificationDispatchStatus.DISPATCHED and state.delivered:
            state.notifications.append((intent.user_id, intent.title, intent.body, intent.data))
        return NotificationDispatchOutcome(state.delivery_status, delivered=state.delivered)

    monkeypatch.setattr(payment, 'dispatch_notification', dispatch)
    return state


def _event(sub=None):
    return {
        'id': 'evt-trial',
        'type': 'customer.subscription.trial_will_end',
        'data': {'object': sub or _trial()},
    }


def _deliver(lane, event, live=None):
    lane.live = live if live is not None else event['data']['object']

    async def run():
        tasks = BackgroundTasks()
        result = await payment._handle_stripe_event(event, tasks)
        await tasks()
        return result

    return asyncio.run(run())


def test_trial_will_end_sends_the_existing_reminder_once_to_the_trial_page(lane):
    assert _deliver(lane, _event())['status'] == 'success'
    _deliver(lane, _event())

    assert len(lane.notifications) == 1
    assert lane.notifications[0][3]['navigate_to'] == f'/trial-ending?trial_end={NOW + 3 * DAY}'


def test_monthly_trial_remains_eligible_for_the_existing_reminder(lane):
    monthly = _trial()
    monthly['items']['data'][0]['price'].update({'unit_amount': 2999, 'recurring': {'interval': 'month'}})
    _deliver(lane, _event(monthly))

    assert len(lane.notifications) == 1
    assert 'You pay US$29.99' in lane.notifications[0][2]
    assert lane.notifications[0][3]['navigate_to'] == f'/trial-ending?trial_end={NOW + 3 * DAY}'


def test_stale_stored_or_live_subscription_is_not_reminded(lane):
    lane.stored = Subscription(plan=PlanType.unlimited, stripe_subscription_id='sub-newer')
    _deliver(lane, _event())
    assert lane.notifications == []

    lane.stored = Subscription(plan=PlanType.unlimited, stripe_subscription_id='sub-trial')
    _deliver(lane, _event(), live=_trial(trial_end=NOW + 4 * DAY))
    assert lane.notifications == []


def test_missing_owner_and_wrong_live_owner_are_not_reminded(lane):
    _deliver(lane, _event(_trial(metadata={})))
    _deliver(lane, _event(), live=_trial(metadata={}))
    _deliver(lane, _event(), live=_trial(metadata={'uid': 'someone-else'}))
    assert lane.notifications == []


def test_claim_failure_stays_retryable_by_the_stripe_webhook(lane):
    lane.claim_error = ConnectionError('redis down')
    with pytest.raises(ConnectionError):
        _deliver(lane, _event())
    assert lane.notifications == []


@pytest.mark.parametrize(
    ('delivery_status', 'delivered'),
    [(NotificationDispatchStatus.FAILED, None), (NotificationDispatchStatus.DISPATCHED, 0)],
)
def test_failed_delivery_releases_claim_and_keeps_stripe_webhook_retryable(lane, delivery_status, delivered):
    lane.delivery_status = delivery_status
    lane.delivered = delivered

    with pytest.raises(HTTPException) as error:
        _deliver(lane, _event())

    assert error.value.status_code == 503
    assert lane.notifications == []
    assert lane.claims == {}
    assert lane.sent == set()

    lane.delivery_status = NotificationDispatchStatus.DISPATCHED
    lane.delivered = 1
    assert _deliver(lane, _event())['status'] == 'success'
    assert len(lane.notifications) == 1
    assert lane.sent == {('user-trial', 'sub-trial', NOW + 3 * DAY)}


def test_inflight_reminder_claim_keeps_stripe_webhook_retryable(lane):
    lane.claims[('user-trial', 'sub-trial', NOW + 3 * DAY)] = 'another-worker'

    with pytest.raises(HTTPException) as error:
        _deliver(lane, _event())

    assert error.value.status_code == 503
    assert lane.notifications == []


def test_trial_notification_claim_can_retry_and_dedupes_only_after_completion(monkeypatch):
    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(redis_db, 'r', client)

    status, first_token = redis_db.claim_trial_ending_notification('uid', 'sub', 123)
    assert status == 'claimed' and first_token
    assert redis_db.claim_trial_ending_notification('uid', 'sub', 123) == ('pending', None)
    assert not redis_db.release_trial_ending_notification_claim('uid', 'sub', 123, 'wrong-token')
    assert redis_db.release_trial_ending_notification_claim('uid', 'sub', 123, first_token)

    status, retry_token = redis_db.claim_trial_ending_notification('uid', 'sub', 123)
    assert status == 'claimed' and retry_token and retry_token != first_token
    assert redis_db.complete_trial_ending_notification_claim('uid', 'sub', 123, retry_token)
    assert redis_db.claim_trial_ending_notification('uid', 'sub', 123) == ('sent', None)


def test_a_trial_extended_after_its_reminder_gets_one_reminder_for_the_new_end(lane):
    _deliver(lane, _event())
    extended = _trial(trial_end=NOW + 17 * DAY)
    _deliver(lane, _event(extended))

    assert len(lane.notifications) == 2
    assert lane.notifications[1][3]['navigate_to'] == f'/trial-ending?trial_end={NOW + 17 * DAY}'


def test_percentage_code_is_reminded_without_an_unverified_amount(lane):
    percent = _discounted(coupon={**ONCE_199, 'amount_off': None, 'percent_off': 25.0})
    _deliver(lane, _event(percent))
    _deliver(lane, _event(percent))

    assert len(lane.notifications) == 1
    assert 'future charges are US$269.91 a year' in lane.notifications[0][2]


def test_link_preview_gets_cannot_mutate_plan_actions():
    app = FastAPI()
    app.include_router(payment.router)
    client = TestClient(app)
    assert client.get('/v1/payments/upgrade-subscription').status_code == 405
    assert client.get('/v1/payments/subscription').status_code == 405


def test_authenticated_trial_preview_returns_live_terms_without_mutating(monkeypatch):
    app = FastAPI()
    app.include_router(payment.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: 'user-trial'
    client = TestClient(app)

    monkeypatch.setattr(
        payment.users_db,
        'get_user_subscription',
        lambda _uid, **_kwargs: SimpleNamespace(stripe_subscription_id='sub-trial', provider='stripe'),
    )
    monkeypatch.setattr(
        payment.stripe.Subscription,
        'retrieve',
        lambda _subscription_id: SimpleNamespace(to_dict=lambda: _trial()),
    )
    monkeypatch.setattr(payment.prepaid_code_config, 'is_prepaid_subscription', lambda _subscription: False)
    monkeypatch.setattr(payment.notification_db, 'resolve_user_timezone', lambda _uid: 'America/Los_Angeles')
    monkeypatch.setattr(payment.time, 'time', lambda: NOW)
    monkeypatch.setattr(
        payment,
        'get_paid_plan_definitions',
        lambda: [{'plan_type': PlanType.unlimited_v2, 'monthly_price_id': 'price_monthly'}],
    )
    monkeypatch.setattr(
        payment.stripe.Price,
        'retrieve',
        lambda _price_id, **_kwargs: SimpleNamespace(
            id='price_monthly',
            currency='usd',
            unit_amount=2999,
            active=True,
            livemode=False,
            recurring=SimpleNamespace(interval='month', interval_count=1),
        ),
    )

    response = client.get('/v1/payments/trial-ending-reminder/preview', params={'expected_trial_end': NOW + 3 * DAY})
    assert response.status_code == 200, response.text
    assert response.json() == {
        'trial_end': NOW + 3 * DAY,
        'trial_end_local_datetime': 'Nov 9, 2026 at 1:20 PM PST',
        'trial_end_local_date': 'Nov 9, 2026',
        'plan_interval': 'year',
        'first_charge_amount': 'US$269.91',
        'recurring_terms': 'US$269.91 a year',
        'monthly_terms': 'US$29.99 a month',
        'monthly_price_id': 'price_monthly',
    }


def test_authenticated_monthly_trial_preview_returns_only_its_monthly_terms(monkeypatch):
    app = FastAPI()
    app.include_router(payment.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: 'user-trial'
    client = TestClient(app)
    monthly_trial = _trial()
    monthly_trial['items']['data'][0]['price'].update({'unit_amount': 2999, 'recurring': {'interval': 'month'}})

    monkeypatch.setattr(
        payment.users_db,
        'get_user_subscription',
        lambda _uid, **_kwargs: SimpleNamespace(stripe_subscription_id='sub-trial', provider='stripe'),
    )
    monkeypatch.setattr(
        payment.stripe.Subscription,
        'retrieve',
        lambda _subscription_id: SimpleNamespace(to_dict=lambda: monthly_trial),
    )
    monkeypatch.setattr(payment.prepaid_code_config, 'is_prepaid_subscription', lambda _subscription: False)
    monkeypatch.setattr(payment.notification_db, 'resolve_user_timezone', lambda _uid: 'America/Los_Angeles')
    monkeypatch.setattr(payment.time, 'time', lambda: NOW)

    response = client.get('/v1/payments/trial-ending-reminder/preview', params={'expected_trial_end': NOW + 3 * DAY})

    assert response.status_code == 200, response.text
    assert response.json() == {
        'trial_end': NOW + 3 * DAY,
        'trial_end_local_datetime': 'Nov 9, 2026 at 1:20 PM PST',
        'trial_end_local_date': 'Nov 9, 2026',
        'plan_interval': 'month',
        'first_charge_amount': 'US$29.99',
        'recurring_terms': 'US$29.99 a month',
        'monthly_terms': 'US$29.99 a month',
        'monthly_price_id': None,
    }


def test_authenticated_trial_preview_uses_jpy_management_monthly_price(monkeypatch):
    app = FastAPI()
    app.include_router(payment.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: 'user-trial'
    client = TestClient(app)
    monthly_price_id = 'price_1ULq501F8wnoWYvwwN56CHzO'
    annual_price_id = 'price_1ULq5e1F8wnoWYvwQT8XQ4Uw'
    trial = _trial(currency='jpy')
    trial['items']['data'][0]['price'].update(
        id=annual_price_id,
        currency='jpy',
        unit_amount=48_000,
        recurring={'interval': 'year'},
    )
    retrieved_price_ids = []

    monkeypatch.setattr(
        payment.users_db,
        'get_user_subscription',
        lambda _uid, **_kwargs: SimpleNamespace(stripe_subscription_id='sub-trial', provider='stripe'),
    )
    monkeypatch.setattr(
        payment.stripe.Subscription,
        'retrieve',
        lambda _subscription_id: SimpleNamespace(to_dict=lambda: trial),
    )
    monkeypatch.setattr(payment.prepaid_code_config, 'is_prepaid_subscription', lambda _subscription: False)
    monkeypatch.setattr(payment.notification_db, 'resolve_user_timezone', lambda _uid: 'America/Los_Angeles')
    monkeypatch.setattr(payment.time, 'time', lambda: NOW)
    monkeypatch.setattr(
        payment,
        'get_paid_plan_definitions',
        lambda: [{'plan_type': PlanType.unlimited_v2, 'monthly_price_id': 'price_default_monthly'}],
    )

    def retrieve_price(price_id, **_kwargs):
        retrieved_price_ids.append(price_id)
        assert price_id == monthly_price_id
        return SimpleNamespace(
            id=monthly_price_id,
            currency='jpy',
            unit_amount=4_800,
            active=True,
            livemode=False,
            recurring=SimpleNamespace(interval='month', interval_count=1),
        )

    monkeypatch.setattr(payment.stripe.Price, 'retrieve', retrieve_price)

    response = client.get('/v1/payments/trial-ending-reminder/preview', params={'expected_trial_end': NOW + 3 * DAY})
    assert response.status_code == 200, response.text
    assert retrieved_price_ids == [monthly_price_id]
    assert response.json()['monthly_price_id'] == monthly_price_id
    assert response.json()['monthly_terms'] == trial_reminder.recurring_terms(
        4_800, 'jpy', 'month', payment.local_currency.display_money
    )


def test_authenticated_trial_preview_refuses_a_stale_trial(monkeypatch):
    app = FastAPI()
    app.include_router(payment.router)
    app.dependency_overrides[payment.auth.get_current_user_uid] = lambda: 'user-trial'
    client = TestClient(app)
    monkeypatch.setattr(
        payment.users_db,
        'get_user_subscription',
        lambda _uid, **_kwargs: SimpleNamespace(stripe_subscription_id='sub-trial', provider='stripe'),
    )
    monkeypatch.setattr(
        payment.stripe.Subscription,
        'retrieve',
        lambda _subscription_id: SimpleNamespace(to_dict=lambda: _trial()),
    )
    monkeypatch.setattr(payment.prepaid_code_config, 'is_prepaid_subscription', lambda _subscription: False)
    monkeypatch.setattr(payment.time, 'time', lambda: NOW)

    response = client.get('/v1/payments/trial-ending-reminder/preview', params={'expected_trial_end': NOW + 4 * DAY})
    assert response.status_code == 409
    assert 'Refresh Plans & Billing' in response.json()['detail']
