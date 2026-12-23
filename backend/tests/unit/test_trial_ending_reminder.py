"""A free trial's first charge is announced before it happens.

Support saw readers surprised by the full-price charge when a 7-day trial ended, and the in-app
30-day trial offer promises "We'll remind you before anything is charged". Stripe's
`customer.subscription.trial_will_end` (three days before the end) now sends that reminder once,
only to the account that owns the trial, and Checkout states the charge above its button.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, FastAPI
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
        'If you keep Annual, your card will be charged US$269.91 a year on Nov 9, 2026.'
    )


def test_monthly_trial_is_not_eligible_for_the_annual_reminder():
    monthly = _trial(trial_end=NOW + DAY // 2)
    monthly['items']['data'][0]['price'].update({'unit_amount': 2999, 'recurring': {'interval': 'month'}})
    assert trial_reminder.trial_ending_reminder_body('user-trial', monthly, NOW) is None


def test_reminder_uses_the_account_timezone_for_trial_end():
    body = trial_reminder.trial_ending_reminder_body('user-trial', _trial(), NOW, timezone_name='America/Los_Angeles')
    assert body == (
        'Your Omi Pro trial ends Nov 9, 2026 at 1:20 PM PST. '
        'If you keep Annual, your card will be charged US$269.91 a year on Nov 9, 2026.'
    )


@pytest.mark.parametrize(
    'changes',
    [
        {'status': 'active'},
        {'cancel_at_period_end': True},
        {'cancel_at': NOW + 3 * DAY},
        {'trial_end': NOW - 1},
        {'metadata': {'uid': 'someone-else'}},
        # An included-year code makes the next charge something other than the list price.
        {'discounts': ['di_123']},
        {'discount': {'id': 'di_123'}},
        {'collection_method': 'send_invoice'},
    ],
    ids=['not-trialing', 'cancelling', 'cancel-at', 'ended', 'foreign', 'discounts', 'discount', 'invoiced'],
)
def test_no_reminder_when_nothing_unexpected_will_be_charged(changes):
    assert trial_reminder.trial_ending_reminder_body('user-trial', _trial(**changes), NOW) is None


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
        'Your Omi Pro trial ends Nov 9, 2026 at 9:20 PM UTC. '
        'If you keep Annual, your card will be charged US$199 for the first year and US$269.91 a year after that '
        'on Nov 9, 2026.'
    )


def test_one_time_fixed_coupon_on_a_monthly_price():
    sub = _discounted(coupon={**ONCE_199, 'amount_off': 1000})
    sub['items']['data'][0]['price'].update({'unit_amount': 2999, 'recurring': {'interval': 'month'}})
    assert trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW) is None


def test_a_coupon_sent_as_an_id_is_read_from_stripe():
    asked = []

    def retrieve(coupon_id):
        asked.append(coupon_id)
        return ONCE_199

    sub = _discounted(coupon='omi-yearly-switch-first-year-199')
    body = trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW, retrieve_coupon=retrieve)
    assert asked == ['omi-yearly-switch-first-year-199'] and 'US$199 for the first year' in body


def test_a_coupon_that_cannot_be_read_sends_nothing():
    def fail(_coupon_id):
        raise ConnectionError('stripe down')

    sub = _discounted(coupon='omi-yearly-switch-first-year-199')
    assert trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW, retrieve_coupon=fail) is None
    assert trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW) is None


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
def test_any_other_discount_shape_sends_nothing(sub):
    assert (
        trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW, retrieve_coupon=lambda _id: ONCE_199) is None
    )


def test_an_item_level_discount_sends_nothing():
    sub = _discounted()
    sub['items']['data'][0]['discounts'] = ['di_item']
    assert trial_reminder.trial_ending_reminder_body('user-trial', sub, NOW) is None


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
        released=[],
        notifications=[],
        scheduled=[],
        claim_error=None,
    )

    async def run_blocking(executor, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def claim(uid, subscription_id, trial_end):
        if state.claim_error:
            raise state.claim_error
        marker = (uid, subscription_id, trial_end)
        if marker in state.claims:
            return None
        token = f'claim-{len(state.claims) + 1}'
        state.claims[marker] = token
        return token

    def release(uid, subscription_id, trial_end, token):
        marker = (uid, subscription_id, trial_end)
        if state.claims.get(marker) != token:
            return False
        del state.claims[marker]
        state.released.append(marker)
        return True

    monkeypatch.setattr(payment, 'run_blocking', run_blocking)
    monkeypatch.setattr(payment.users_db, 'get_user_subscription', lambda uid: state.stored)
    monkeypatch.setattr(payment, 'claim_trial_ending_notification', claim)
    monkeypatch.setattr(payment, 'release_trial_ending_notification', release)
    monkeypatch.setattr(payment.time, 'time', lambda: NOW)
    monkeypatch.setattr(payment.trial_reminder_tasks, 'enabled', lambda: True)
    monkeypatch.setattr(payment.notification_db, 'resolve_user_timezone', lambda _uid: 'UTC')
    monkeypatch.setattr(
        payment.trial_reminder_tasks,
        'schedule',
        lambda uid, subscription, now=None: state.scheduled.append((uid, subscription['id'], subscription['trial_end']))
        or 'scheduled',
    )
    monkeypatch.setattr(
        payment,
        'dispatch_notification',
        lambda intent: state.notifications.append((intent.user_id, intent.title, intent.body, intent.data)),
    )
    return state


def _event(sub=None):
    return {
        'id': 'evt-trial',
        'type': 'customer.subscription.trial_will_end',
        'data': {'object': sub or _trial()},
    }


def _deliver(event):
    async def run():
        tasks = BackgroundTasks()
        result = await payment._handle_stripe_event(event, tasks)
        await tasks()
        return result

    return asyncio.run(run())


def test_trial_will_end_schedules_instead_of_sending_immediately(lane):
    assert _deliver(_event())['status'] == 'success'
    _deliver(_event())
    assert lane.scheduled == [('user-trial', 'sub-trial', NOW + 3 * DAY)] * 2
    assert lane.notifications == []


def test_stale_subscription_or_missing_owner_is_not_scheduled(lane):
    lane.stored = Subscription(plan=PlanType.unlimited, stripe_subscription_id='sub-newer')
    _deliver(_event())
    _deliver(_event(_trial(metadata={})))
    assert lane.scheduled == []


def test_claim_failure_stays_retryable(lane, monkeypatch):
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda _subscription_id: _trial())
    lane.claim_error = ConnectionError('redis down')
    with pytest.raises(ConnectionError):
        asyncio.run(payment._deliver_trial_ending_notification('user-trial', 'sub-trial', NOW + 3 * DAY))
    assert lane.notifications == []


def test_worker_returns_shared_retry_response_for_dependency_failures(lane, monkeypatch):
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda _subscription_id: _trial())
    lane.claim_error = ConnectionError('redis down')
    response = asyncio.run(
        payment.run_trial_ending_reminder_task(
            payment.TrialEndingReminderTask(uid='user-trial', subscription_id='sub-trial', trial_end=NOW + 3 * DAY),
            _retry_count=0,
        )
    )
    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': 'dependency_warming'}


def test_worker_returns_retry_response_for_confirmed_zero_delivery(lane, monkeypatch):
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda _subscription_id: _trial())

    async def dispatch(_intent):
        return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=0)

    monkeypatch.setattr(payment, 'dispatch_notification_async', dispatch)
    response = asyncio.run(
        payment.run_trial_ending_reminder_task(
            payment.TrialEndingReminderTask(uid='user-trial', subscription_id='sub-trial', trial_end=NOW + 3 * DAY),
            _retry_count=0,
        )
    )

    assert response.status_code == 409
    assert json.loads(response.body) == {'status': 'retry', 'reason': 'dependency_warming'}
    assert lane.released == [('user-trial', 'sub-trial', NOW + 3 * DAY)]


def test_trial_reminder_claim_release_is_atomic_and_owner_bound(monkeypatch):
    class FakeRedis:
        def __init__(self):
            self.values = {}

        def set(self, key, value, *, nx, ex):
            assert nx and ex == redis_db.TRIAL_ENDING_NOTIFICATION_TTL_SECONDS
            if key in self.values:
                return None
            self.values[key] = value
            return True

        def eval(self, _script, numkeys, key, token):
            assert numkeys == 1
            if self.values.get(key) != token:
                return 0
            del self.values[key]
            return 1

    fake = FakeRedis()
    monkeypatch.setattr(redis_db, 'r', fake)

    token = redis_db.claim_trial_ending_notification('uid', 'sub', NOW)
    assert isinstance(token, str) and token
    assert redis_db.claim_trial_ending_notification('uid', 'sub', NOW) is None
    assert not redis_db.release_trial_ending_notification('uid', 'sub', NOW, 'another-owner')
    assert redis_db.release_trial_ending_notification('uid', 'sub', NOW, token)
    assert isinstance(redis_db.claim_trial_ending_notification('uid', 'sub', NOW), str)


def test_a_discounted_trial_gets_its_first_charge_and_a_coupon_id_is_read_off_the_event_loop(lane, monkeypatch):
    monkeypatch.setattr(payment.stripe.Coupon, 'retrieve', lambda coupon_id: ONCE_199)
    monkeypatch.setattr(
        payment.stripe.Subscription,
        'retrieve',
        lambda _subscription_id: _discounted(coupon='omi-yearly-switch-first-year-199'),
    )

    async def dispatch(intent):
        lane.notifications.append((intent.user_id, intent.title, intent.body, intent.data))
        return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=1)

    monkeypatch.setattr(payment, 'dispatch_notification_async', dispatch)
    assert (
        asyncio.run(payment._deliver_trial_ending_notification('user-trial', 'sub-trial', NOW + 3 * DAY))
        == 'dispatched'
    )
    assert [n[2] for n in lane.notifications] == [
        'Your Omi Pro trial ends Nov 9, 2026 at 9:20 PM UTC. '
        'If you keep Annual, your card will be charged US$199 for the first year and US$269.91 a year after that '
        'on Nov 9, 2026.'
    ]
    assert lane.notifications[0][1] == trial_reminder.TRIAL_ENDING_NOTIFICATION_TITLE
    assert lane.notifications[0][3]['navigate_to'] == f'/settings/trial-ending?trial_end={NOW + 3 * DAY}'


def test_worker_expands_local_currency_options_before_quoting_annual_charge(lane, monkeypatch):
    live = _trial(currency='gbp')
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda _subscription_id: live)
    looked_up = []

    def retrieve_with_options(price_id):
        looked_up.append(price_id)
        return {
            'id': price_id,
            'currency': 'usd',
            'unit_amount': 26991,
            'recurring': {'interval': 'year'},
            'currency_options': {
                'usd': {'unit_amount': 26991},
                'gbp': {'unit_amount': 20699},
            },
        }

    monkeypatch.setattr(payment.local_currency, 'retrieve_with_options', retrieve_with_options)

    async def dispatch(intent):
        lane.notifications.append((intent.user_id, intent.title, intent.body, intent.data))
        return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=1)

    monkeypatch.setattr(payment, 'dispatch_notification_async', dispatch)
    result = asyncio.run(payment._deliver_trial_ending_notification('user-trial', 'sub-trial', NOW + 3 * DAY))

    assert result == 'dispatched'
    assert looked_up == [PAID_PRICE]
    assert 'charged £206.99 a year' in lane.notifications[0][2]


def test_worker_releases_own_claim_when_no_device_accepted_and_can_retry(lane, monkeypatch):
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda _subscription_id: _trial())
    attempts = []

    async def dispatch(_intent):
        attempts.append(None)
        if len(attempts) == 1:
            return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=0)
        return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=1)

    monkeypatch.setattr(payment, 'dispatch_notification_async', dispatch)
    first = asyncio.run(payment._deliver_trial_ending_notification('user-trial', 'sub-trial', NOW + 3 * DAY))
    marker = ('user-trial', 'sub-trial', NOW + 3 * DAY)
    assert first == 'delivery_retry'
    assert marker not in lane.claims
    assert lane.released == [marker]

    second = asyncio.run(payment._deliver_trial_ending_notification('user-trial', 'sub-trial', NOW + 3 * DAY))
    assert second == 'dispatched'
    assert len(attempts) == 2
    assert marker in lane.claims


def test_worker_keeps_claim_after_ambiguous_delivery_to_prevent_duplicate(lane, monkeypatch):
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda _subscription_id: _trial())
    attempts = []

    async def dispatch(_intent):
        attempts.append(None)
        return NotificationDispatchOutcome(NotificationDispatchStatus.FAILED, reason='delivery_failed')

    monkeypatch.setattr(payment, 'dispatch_notification_async', dispatch)
    first = asyncio.run(payment._deliver_trial_ending_notification('user-trial', 'sub-trial', NOW + 3 * DAY))
    second = asyncio.run(payment._deliver_trial_ending_notification('user-trial', 'sub-trial', NOW + 3 * DAY))

    assert first == 'delivery_retry'
    assert second == 'duplicate'
    assert len(attempts) == 1
    assert lane.released == []


def test_a_trial_extended_gets_a_new_durable_task_key(lane, monkeypatch):
    _deliver(_event())
    monkeypatch.setattr(payment.time, 'time', lambda: NOW + 14 * DAY)
    _deliver(_event(_trial(trial_end=NOW + 17 * DAY)))
    assert lane.scheduled == [
        ('user-trial', 'sub-trial', NOW + 3 * DAY),
        ('user-trial', 'sub-trial', NOW + 17 * DAY),
    ]
    assert lane.notifications == []


def test_worker_rechecks_live_subscription_and_claims_once(lane, monkeypatch):
    live = _trial(trial_end=NOW + 2 * DAY)
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda _subscription_id: live)

    async def dispatch(intent):
        lane.notifications.append((intent.user_id, intent.title, intent.body, intent.data))
        return NotificationDispatchOutcome(NotificationDispatchStatus.DISPATCHED, delivered=1)

    monkeypatch.setattr(payment, 'dispatch_notification_async', dispatch)
    assert (
        asyncio.run(payment._deliver_trial_ending_notification('user-trial', 'sub-trial', NOW + 2 * DAY))
        == 'dispatched'
    )
    assert (
        asyncio.run(payment._deliver_trial_ending_notification('user-trial', 'sub-trial', NOW + 2 * DAY)) == 'duplicate'
    )
    assert len(lane.notifications) == 1


@pytest.mark.parametrize(
    'uid, subscription_id, trial_end, live',
    [
        ('user-trial', 'sub-trial', NOW + 3 * DAY, _trial(metadata={'uid': 'someone-else'})),
        ('user-trial', 'sub-trial', NOW + 4 * DAY, _trial()),
        ('user-trial', 'sub-trial', NOW + 3 * DAY, _trial(cancel_at_period_end=True)),
        ('user-trial', 'sub-trial', NOW + 3 * DAY, _trial(status='active')),
    ],
    ids=['wrong-owner', 'stale-trial-end', 'cancelled', 'already-converted'],
)
def test_worker_suppresses_wrong_or_stale_live_state(lane, monkeypatch, uid, subscription_id, trial_end, live):
    monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', lambda _subscription_id: live)
    result = asyncio.run(payment._deliver_trial_ending_notification(uid, subscription_id, trial_end))
    assert result in {'wrong_owner', 'stale_trial_end', 'ineligible'}
    assert lane.notifications == []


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
        'annual_first_charge_terms': 'US$269.91 a year',
        'monthly_terms': 'US$29.99 a month',
        'monthly_price_id': 'price_monthly',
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
