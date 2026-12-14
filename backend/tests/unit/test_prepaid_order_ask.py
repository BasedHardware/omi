"""Checkout's prepaid-plan ask: refuse a new trial or plan once when the account already paid on Shopify for Omi Pro
that Support's hourly job will switch on; a second attempt within 24 h goes through; every order or account the job
would skip, and any lookup failure, lets the purchase through."""

import json
import os
import re
import sys
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeoutError
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

import config.prepaid_order_ask as ask_config  # noqa: E402
import database.prepaid_order_ask as asked_db  # noqa: E402
import routers.payment as payment  # noqa: E402
import utils.prepaid_order_ask as ask  # noqa: E402
from routers.payment import CreateCheckoutRequest  # noqa: E402

EMAIL = 'buyer@example.com'
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
DELIVERED = (
    'You already paid for a year of Omi Pro with order #12345, so please don\'t pay again. '
    'We\'ll switch it on for you, usually within an hour. If it isn\'t on by then, write to help@omi.me.'
)
BEFORE_DELIVERY = (
    'You already paid for a year of Omi Pro with order #12345, so please don\'t pay again. '
    'We\'ll switch it on for you after your Omi is delivered. If it isn\'t on a day after delivery, write to help@omi.me.'
)
PRESUMED = (
    'You already paid for a year of Omi Pro with order #12345, so please don\'t pay again. '
    'We\'ll switch it on for you, or write to you if something is missing.'
)


def _iso(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def _line(title='Omi Pro: 1st Year', amount='199.00', quantity=1, ships=False):
    return {
        'title': title,
        'requiresShipping': ships,
        'currentQuantity': quantity,
        'discountedTotalSet': {'shopMoney': {'amount': amount}},
    }


def _omi(quantity=1):
    return _line('Omi', '89.00', quantity=quantity, ships=True)


def _fulfillment(
    status='DELIVERED', delivered_at='2026-11-25T00:00:00Z', created='2026-11-22T00:00:00Z', ships=True, title='Omi'
):
    return {
        'displayStatus': status,
        'deliveredAt': delivered_at,
        'createdAt': created,
        'fulfillmentLineItems': {'nodes': [{'lineItem': {'title': title, 'requiresShipping': ships}}]},
    }


def _order(
    name='#12345',
    status='PAID',
    email=EMAIL,
    lines=None,
    cancelled=None,
    created='2026-11-20T10:00:00Z',
    refunded='0.00',
    disputes=(),
    fulfillments=None,
    billing='Doe',
    shipping='Doe',
    returns=(),
    tags=(),
):
    return {
        'name': name,
        'email': email,
        'createdAt': created,
        'cancelledAt': cancelled,
        'displayFinancialStatus': status,
        'disputes': list(disputes),
        'tags': list(tags),
        'returns': {'nodes': list(returns)},
        'customer': {'email': email, 'lastName': billing},
        'billingAddress': {'lastName': billing},
        'shippingAddress': {'lastName': shipping} if shipping is not None else None,
        'totalRefundedSet': {'shopMoney': {'amount': refunded}},
        'fulfillments': fulfillments if fulfillments is not None else [_fulfillment()],
        'lineItems': {'nodes': lines if lines is not None else [_line(), _omi()]},
    }


class FakeRedis:
    """SET NX EX and EXISTS with a controllable clock."""

    def __init__(self):
        self.now = 0.0
        self.values = {}

    def _live(self, key):
        value = self.values.get(key)
        if value is None:
            return None
        if value[1] is not None and value[1] <= self.now:
            del self.values[key]
            return None
        return value

    def exists(self, key):
        return 1 if self._live(key) else 0

    def set(self, key, value, nx=False, ex=None):
        if nx and self._live(key):
            return None
        self.values[key] = (value, self.now + ex if ex else None)
        return True


@pytest.fixture
def switch_on(monkeypatch):
    monkeypatch.setenv('PREPAID_ORDER_ASK_ENABLED', 'on')
    monkeypatch.setenv('PREPAID_ORDER_ASK_OWNERS', ask_config.owner_tag('uid_1'))
    monkeypatch.delenv('PREPAID_ORDER_ASK_PERCENT', raising=False)


@pytest.fixture
def redis():
    fake = FakeRedis()
    with patch.object(asked_db.redis_db, 'request_deadline_redis_client', return_value=fake):
        yield fake


class World:
    def __init__(self, orders, subscriptions=(), email=EMAIL, verified=True):
        self.orders = list(orders)
        self.subscriptions = list(subscriptions)
        self.email = email
        self.verified = verified
        self.accounts = None  # None: exactly this enabled account
        self.profile = (True, 'basic', None)
        self.live_on_email = False
        self.discounted = False
        self.discount_reads = []
        self.shopify_calls = 0
        self.stripe_calls = 0
        self.account_calls = 0

    def shopify(self, email):
        self.shopify_calls += 1
        return self.orders

    def stripe(self, uid):
        self.stripe_calls += 1
        return self.subscriptions

    def discounted_since(self, subscriptions, since):
        self.discount_reads.append(since)
        return self.discounted

    def accounts_with_email(self, email):
        self.account_calls += 1
        return self.accounts if self.accounts is not None else [('uid_1', False)]


@pytest.fixture
def world():
    state = World([_order(created=_iso(datetime.now(timezone.utc) - timedelta(days=20)))])
    with (
        patch.object(ask.auth_db, 'get_email_and_verified', side_effect=lambda uid: (state.email, state.verified)),
        patch.object(ask, '_shopify_orders', side_effect=lambda email: state.shopify(email)),
        patch.object(ask, '_stripe_subscriptions', side_effect=lambda uid: state.stripe(uid)),
        patch.object(ask.auth_db, 'accounts_with_email', side_effect=lambda email: state.accounts_with_email(email)),
        patch.object(ask.asked_db, 'app_profile_plan', side_effect=lambda uid: state.profile),
        patch.object(ask, '_live_plan_on_email', side_effect=lambda email: state.live_on_email),
        patch.object(ask, '_discounted_since', side_effect=state.discounted_since),
    ):
        yield state


def _count(outcome):
    return ask.CHECKS.labels(outcome=outcome)._value.get()


def _judge(orders, subscriptions=(), now=NOW):
    return ask_config.judge(orders, list(subscriptions), EMAIL, now)


# ---------------------------------------------------------------- the ask, once


def test_first_attempt_is_refused_with_supports_sentence(switch_on, redis, world):
    before = _count('asked')
    assert ask.checkout_refusal('uid_1') == {'detail': DELIVERED, 'code': 'prepaid_year_unused'}
    assert _count('asked') == before + 1
    assert redis.exists('prepaid_order_ask:uid_1')


def test_omi_not_delivered_yet_gets_the_before_delivery_sentence(switch_on, redis, world):
    recent = _iso(datetime.now(timezone.utc) - timedelta(days=3))
    world.orders = [_order(created=recent, fulfillments=[_fulfillment('IN_TRANSIT', None, recent)])]
    before = _count('asked_undelivered')
    assert ask.checkout_refusal('uid_1') == {'detail': BEFORE_DELIVERY, 'code': 'prepaid_year_unused'}
    assert _count('asked_undelivered') == before + 1


def test_an_omi_only_the_21_days_call_delivered_gets_the_sentence_without_a_time(switch_on, redis, world):
    # Checkout cannot see the carrier's tracker, so it cannot promise that the job acts within the hour.
    old = _iso(datetime.now(timezone.utc) - timedelta(days=25))
    world.orders = [_order(created=old, fulfillments=[_fulfillment('IN_TRANSIT', None, old)])]
    before = _count('asked_presumed')
    assert ask.checkout_refusal('uid_1') == {'detail': PRESUMED, 'code': 'prepaid_year_unused'}
    assert 'hour' not in PRESUMED
    assert _count('asked_presumed') == before + 1


def test_only_the_plan_bought_gets_the_timed_sentence(switch_on, redis, world):
    old = _iso(datetime.now(timezone.utc) - timedelta(days=2))
    world.orders = [_order(created=old, lines=[_line()], fulfillments=[])]
    assert ask.checkout_refusal('uid_1') == {'detail': DELIVERED, 'code': 'prepaid_year_unused'}


def test_second_attempt_within_24h_goes_through_without_a_lookup(switch_on, redis, world):
    assert ask.checkout_refusal('uid_1')
    redis.now += 23 * 3600
    shopify_calls = world.shopify_calls
    assert ask.checkout_refusal('uid_1') is None
    assert ask.checkout_refusal('uid_1') is None
    assert world.shopify_calls == shopify_calls


def test_after_24h_it_asks_again(switch_on, redis, world):
    assert ask.checkout_refusal('uid_1')
    redis.now += 24 * 3600 + 1
    assert ask.checkout_refusal('uid_1')


def test_another_account_is_asked_on_its_own(switch_on, redis, world, monkeypatch):
    monkeypatch.setenv('PREPAID_ORDER_ASK_OWNERS', '*')
    assert ask.checkout_refusal('uid_1')
    world.accounts = [('uid_2', False)]
    assert ask.checkout_refusal('uid_2')


def test_a_concurrent_attempt_that_lost_the_marker_race_goes_through(switch_on, redis, world):
    # Both attempts saw no marker; only the one that set it is refused.
    before = _count('asked_before')
    with (
        patch.object(asked_db, 'asked', return_value=False),
        patch.object(asked_db, 'mark_asked', return_value=False),
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert _count('asked_before') == before + 1


def test_unverified_email_passes_without_reading_orders(switch_on, redis, world):
    world.verified = False
    before = _count('email_unverified')
    assert ask.checkout_refusal('uid_1') is None
    assert _count('email_unverified') == before + 1
    assert world.shopify_calls == 0
    assert not redis.exists('prepaid_order_ask:uid_1')


def test_account_without_email_passes(switch_on, redis, world):
    world.email = None
    assert ask.checkout_refusal('uid_1') is None
    assert world.shopify_calls == 0


def test_no_plan_order_passes_without_reading_stripe(switch_on, redis, world):
    world.orders = [_order(lines=[_omi()])]
    before = _count('no_paid_plan')
    assert ask.checkout_refusal('uid_1') is None
    assert _count('no_paid_plan') == before + 1
    assert world.stripe_calls == 0


@pytest.mark.parametrize(
    'typed',
    [
        {'id': 'promo_1', 'coupon': {'id': 'omi_shopify_pro_year_20261102'}},
        {'id': 'promo_1', 'coupon': 'B5XN4vco'},
        {'id': 'promo_1', 'promotion': {'coupon': '31HHBoYp'}},
        SimpleNamespace(to_dict=lambda: {'id': 'promo_1', 'coupon': {'id': 'PchpQw20'}}),
    ],
)
def test_shopify_plan_code_typed_at_checkout_is_the_code_being_used(switch_on, redis, world, typed):
    before = _count('using_code')
    assert ask.checkout_refusal('uid_1', promotion=typed) is None
    assert _count('using_code') == before + 1
    assert world.shopify_calls == 0


def test_another_typed_code_still_asks(switch_on, redis, world):
    other = {'id': 'promo_2', 'promotion': {'coupon': 'some_other_coupon'}}
    assert ask.checkout_refusal('uid_1', promotion=other)


# ---------------------------------------------------------------- the job's account checks


@pytest.mark.parametrize(
    'accounts',
    [[('uid_1', False), ('uid_9', False)], [('uid_1', True)], [('uid_9', False)], []],
    ids=['two accounts with the email', 'disabled', 'another account', 'none'],
)
def test_account_the_job_cannot_use_passes(switch_on, redis, world, accounts):
    world.accounts = accounts
    before = _count('account_not_usable')
    assert ask.checkout_refusal('uid_1') is None
    assert _count('account_not_usable') == before + 1
    assert not redis.exists('prepaid_order_ask:uid_1')


def test_account_without_an_app_profile_passes(switch_on, redis, world):
    world.profile = (False, None, None)
    before = _count('no_app_profile')
    assert ask.checkout_refusal('uid_1') is None
    assert _count('no_app_profile') == before + 1


def test_account_being_deleted_passes(switch_on, redis, world):
    # tests/conftest.py stubs the deletion reader to "none" for unit tests once they start, so patch it here.
    before = _count('account_deleting')
    with patch.object(ask.account_deletion_marker, 'get_user_deletion_wipe_status', return_value='pending'):
        assert ask.checkout_refusal('uid_1') is None
    assert _count('account_deleting') == before + 1


@pytest.mark.parametrize('plan', ['unlimited', 'unlimited_v2', 'operator'])
def test_account_with_an_app_plan_in_firestore_passes(switch_on, redis, world, plan):
    world.profile = (True, plan, None)
    assert ask.checkout_refusal('uid_1') is None


@pytest.mark.parametrize('plan', [None, 'basic'])
def test_basic_or_unset_plan_asks(switch_on, redis, world, plan):
    world.profile = (True, plan, None)
    assert ask.checkout_refusal('uid_1')


def test_live_plan_on_another_customer_with_the_email_passes(switch_on, redis, world):
    world.live_on_email = True
    before = _count('has_plan')
    assert ask.checkout_refusal('uid_1') is None
    assert _count('has_plan') == before + 1


def test_discounted_invoice_after_the_order_is_a_used_code(switch_on, redis, world):
    world.discounted = True
    before = _count('code_used')
    assert ask.checkout_refusal('uid_1') is None
    assert _count('code_used') == before + 1
    assert world.discount_reads == [ask_config._time(world.orders[0]['createdAt'])]


def test_the_profiles_own_live_plan_passes(switch_on, redis, world):
    # The plan the app profile points to may sit on a customer with another email and without metadata.uid.
    world.profile = (True, 'basic', 'sub_own')
    retrieved = []

    def retrieve(subscription_id):
        retrieved.append(subscription_id)
        return SimpleNamespace(to_dict=lambda: {'id': subscription_id, 'status': 'trialing'})

    before = _count('has_plan')
    with (
        patch.object(ask.stripe, 'api_key', 'sk_test_read'),
        patch.object(
            ask, '_stripe_client', return_value=SimpleNamespace(subscriptions=SimpleNamespace(retrieve=retrieve))
        ),
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert _count('has_plan') == before + 1
    assert retrieved == ['sub_own']


def test_account_reads_run_side_by_side(switch_on, redis, world):
    # Read one after another, the first read would wait for the others until the barrier breaks.
    barrier = threading.Barrier(5, timeout=1)

    def meet(value):
        def read(*args):
            barrier.wait()
            return value

        return read

    with (
        patch.object(ask, '_discounted_since', side_effect=meet(False)),
        patch.object(ask.auth_db, 'accounts_with_email', side_effect=meet([('uid_1', False)])),
        patch.object(ask.asked_db, 'app_profile_plan', side_effect=meet((True, 'basic', None))),
        patch.object(ask.account_deletion_marker, 'get_user_deletion_wipe_status', side_effect=meet(None)),
        patch.object(ask, '_live_plan_on_email', side_effect=meet(False)),
    ):
        assert ask.checkout_refusal('uid_1') == {'detail': DELIVERED, 'code': 'prepaid_year_unused'}


def test_the_first_check_that_skips_decides_over_a_later_failed_read(switch_on, redis, world):
    world.accounts = [('uid_9', False)]
    before = _count('account_not_usable')
    with (
        patch.object(ask, '_live_plan_on_email', side_effect=ask.LookupFailed('unavailable')),
        patch.object(ask, 'record_fallback') as fallback,
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert _count('account_not_usable') == before + 1
    fallback.assert_not_called()


def test_reads_still_waiting_are_cancelled_once_a_check_decides(switch_on, redis, world):
    submitted = []

    def submit(read, *args):
        future = Future()
        if read is ask._discounted_since:
            future.set_result(True)
        submitted.append(future)
        return future

    with patch.object(ask.prepaid_order_ask_reads_executor, 'submit', side_effect=submit):
        assert ask.checkout_refusal('uid_1') is None
    assert len(submitted) == 5
    assert [future.cancelled() for future in submitted] == [False, True, True, True, True]


def test_a_failed_read_before_any_skip_passes_and_is_counted(switch_on, redis, world):
    with (
        patch.object(ask.asked_db, 'app_profile_plan', side_effect=RuntimeError('firestore down')),
        patch.object(ask, 'record_fallback') as fallback,
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert fallback.call_args.kwargs['reason'] == 'unavailable'
    assert not redis.exists('prepaid_order_ask:uid_1')


def test_account_checks_run_only_for_an_order_that_would_ask(switch_on, redis, world):
    world.orders = [_order(status='PARTIALLY_REFUNDED')]
    assert ask.checkout_refusal('uid_1') is None
    assert world.account_calls == 0


# ---------------------------------------------------------------- never lose a sale


def test_switch_off_does_no_lookup_at_all(monkeypatch, redis, world):
    monkeypatch.delenv('PREPAID_ORDER_ASK_ENABLED', raising=False)
    monkeypatch.setenv('PREPAID_ORDER_ASK_OWNERS', '*')
    with patch.object(ask.prepaid_order_ask_executor, 'submit') as submit:
        assert ask.checkout_refusal('uid_1') is None
    submit.assert_not_called()
    assert world.shopify_calls == 0 and world.stripe_calls == 0


def test_owner_not_admitted_does_no_lookup(monkeypatch, redis, world):
    monkeypatch.setenv('PREPAID_ORDER_ASK_ENABLED', 'on')
    monkeypatch.setenv('PREPAID_ORDER_ASK_OWNERS', 'abcdefabcdef')
    monkeypatch.setenv('PREPAID_ORDER_ASK_PERCENT', '0')
    assert ask.checkout_refusal('uid_1') is None
    assert world.shopify_calls == 0


def test_lookup_timeout_passes_and_is_counted(switch_on, redis, world, monkeypatch):
    monkeypatch.setattr(ask_config, 'LOOKUP_TIMEOUT_SECONDS', 0.05)
    release = threading.Event()

    def slow(email):
        release.wait(2)
        return world.orders

    before = _count('failed_open')
    with (
        patch.object(ask, '_shopify_orders', side_effect=slow),
        patch.object(ask, 'record_fallback') as fallback,
    ):
        started = time.monotonic()
        assert ask.checkout_refusal('uid_1') is None
        assert time.monotonic() - started < 1.0
        release.set()
    assert _count('failed_open') == before + 1
    assert fallback.call_args.kwargs['component'] == 'checkout_prepaid_ask'
    assert fallback.call_args.kwargs['reason'] == 'timeout'
    assert not redis.exists('prepaid_order_ask:uid_1')


def test_timeout_cancels_the_waiting_lookup(switch_on, redis, world):
    future = MagicMock()
    future.result.side_effect = FutureTimeoutError()
    with (
        patch.object(ask.prepaid_order_ask_executor, 'submit', return_value=future),
        patch.object(ask, 'record_fallback'),
    ):
        assert ask.checkout_refusal('uid_1') is None
    future.result.assert_called_once_with(timeout=ask_config.LOOKUP_TIMEOUT_SECONDS)
    future.cancel.assert_called_once_with()
    future.add_done_callback.assert_called_once()


def _late(outcome):
    return ask.LATE.labels(outcome=outcome)._value.get()


@pytest.mark.parametrize(
    'answer, outcome',
    [('orders', 'late_ask'), ('nothing', 'late_pass'), ('error', 'late_failed')],
)
def test_a_lookup_that_answers_late_counts_what_it_would_have_decided(
    switch_on, redis, world, monkeypatch, answer, outcome
):
    monkeypatch.setattr(ask_config, 'LOOKUP_TIMEOUT_SECONDS', 0.05)
    release = threading.Event()

    def slow(email):
        release.wait(2)
        if answer == 'error':
            raise ask.LookupFailed('http_error')
        return world.orders if answer == 'orders' else []

    before = {name: _late(name) for name in ('late_ask', 'late_pass', 'late_failed')}
    with (
        patch.object(ask, '_shopify_orders', side_effect=slow),
        patch.object(ask, 'record_fallback'),
    ):
        assert ask.checkout_refusal('uid_1') is None
        release.set()
        deadline = time.monotonic() + 2
        while _late(outcome) == before[outcome] and time.monotonic() < deadline:
            time.sleep(0.01)
    assert {name: _late(name) - before[name] for name in before} == {name: int(name == outcome) for name in before}
    assert not redis.exists('prepaid_order_ask:uid_1')


def test_a_lookup_cancelled_before_it_ran_is_not_counted_late():
    future = Future()
    future.cancel()
    before = {name: _late(name) for name in ('late_ask', 'late_pass', 'late_failed')}
    ask._count_late('uid_1', future)
    assert {name: _late(name) for name in before} == before


@pytest.mark.parametrize('reason', ['http_error', 'transport_error', 'unconfigured', 'malformed', 'unavailable'])
def test_lookup_error_passes_and_is_counted(switch_on, redis, world, reason):
    before = _count('failed_open')
    with (
        patch.object(ask, '_stripe_subscriptions', side_effect=ask.LookupFailed(reason)),
        patch.object(ask, 'record_fallback') as fallback,
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert _count('failed_open') == before + 1
    assert fallback.call_args.kwargs['reason'] == reason


@pytest.mark.parametrize(
    'target', ['get_email_and_verified', 'accounts_with_email'], ids=['firebase email', 'firebase accounts']
)
def test_unexpected_error_passes_and_is_counted(switch_on, redis, world, target):
    with (
        patch.object(ask.auth_db, target, side_effect=RuntimeError('firebase down')),
        patch.object(ask, 'record_fallback') as fallback,
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert fallback.call_args.kwargs['reason'] == 'unavailable'


def test_redis_read_failure_passes_and_is_counted(switch_on, world):
    broken = SimpleNamespace(exists=lambda key: (_ for _ in ()).throw(ConnectionError('redis')))
    with (
        patch.object(asked_db.redis_db, 'request_deadline_redis_client', return_value=broken),
        patch.object(ask, 'record_fallback') as fallback,
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert fallback.call_args.kwargs['reason'] == 'unavailable'


def test_marker_write_failure_lets_the_purchase_through(switch_on, redis, world):
    with (
        patch.object(asked_db, 'mark_asked', side_effect=ConnectionError('redis')),
        patch.object(ask, 'record_fallback') as fallback,
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert fallback.call_args.kwargs['reason'] == 'marker_failed'


def test_saturated_reads_pool_passes_and_is_counted(switch_on, redis, world):
    with (
        patch.object(ask.prepaid_order_ask_reads_executor, 'submit', side_effect=ask.ExecutorSaturatedError('full')),
        patch.object(ask, 'record_fallback') as fallback,
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert fallback.call_args.kwargs['reason'] == 'capacity_full'


def test_account_reads_past_their_bound_free_the_lookup(switch_on, redis, world, monkeypatch):
    # The request waits longer here, so only the reads' own bound can end this lookup.
    monkeypatch.setattr(ask_config, 'LOOKUP_TIMEOUT_SECONDS', 5)
    monkeypatch.setattr(ask, '_CALL_TIMEOUT_SECONDS', 0.05)
    release = threading.Event()

    def stalled(email):
        release.wait(2)
        return [('uid_1', False)]

    try:
        with (
            patch.object(ask.auth_db, 'accounts_with_email', side_effect=stalled),
            patch.object(ask, 'record_fallback') as fallback,
        ):
            started = time.monotonic()
            assert ask.checkout_refusal('uid_1') is None
            assert time.monotonic() - started < 1.0
        assert fallback.call_args.kwargs['reason'] == 'timeout'
    finally:
        release.set()


def test_saturated_pool_passes_and_is_counted(switch_on, redis, world):
    with (
        patch.object(ask.prepaid_order_ask_executor, 'submit', side_effect=ask.ExecutorSaturatedError('full')),
        patch.object(ask, 'record_fallback') as fallback,
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert fallback.call_args.kwargs['reason'] == 'capacity_full'


def test_pool_that_cannot_take_work_passes_and_is_counted(switch_on, redis, world):
    # A shut-down executor raises RuntimeError from submit: that must not become a 500 at Checkout.
    before = _count('failed_open')
    with (
        patch.object(
            ask.prepaid_order_ask_executor,
            'submit',
            side_effect=RuntimeError('cannot schedule new futures after shutdown'),
        ),
        patch.object(ask, 'record_fallback') as fallback,
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert _count('failed_open') == before + 1
    assert fallback.call_args.kwargs['reason'] == 'enqueue_failed'


# ---------------------------------------------------------------- the rule (pure)


@pytest.mark.parametrize(
    'title, term',
    [
        ('Omi Pro: 1st Year', 'year'),
        ('Omi Unlimited: 1st Year', 'year'),
        ('Omi Pro Yearly Plan', 'year'),
        ('Omi Unlimited Yearly Plan (Bundle)', 'year'),
        ('Omi Pro: First 3 Months', '3 months'),
        ('Omi Pro: 1st Month', 'month'),
        ('Omi Unlimited: 1st Month (2nd Device)', 'month'),
    ],
)
def test_paid_terms_from_real_line_titles(title, term):
    verdict = _judge([_order(lines=[_line(title), _omi()])])
    assert (verdict.outcome, verdict.term) == ('unused', term)


@pytest.mark.parametrize('term, words', [('year', 'a year'), ('3 months', '3 months'), ('month', 'a month')])
@pytest.mark.parametrize('omi_delivery', [ask_config.DELIVERED, ask_config.PRESUMED, ask_config.NOT_DELIVERED])
def test_sentence_names_the_term(term, words, omi_delivery):
    assert ask_config.ask_detail('#12345', term, omi_delivery).startswith(
        f'You already paid for {words} of Omi Pro with order #12345,'
    )


def test_free_month_never_counts():
    assert _judge([_order(lines=[_line('Omi Pro: Free Month (Q4 offer)', '0.00'), _omi()])]).outcome == 'no_paid_plan'
    assert ask_config.term(['Omi Pro: Free Month (Q4 offer)']) is None
    # Even a priced free-month line is not a paid term (switch_on.py ``pro`` and "free plan only").
    priced = [_line('Omi Pro: Free Month (Q4 offer)', '5.00'), _omi()]
    assert _judge([_order(lines=priced)]).outcome == 'no_paid_plan'
    # A paid term next to a free month is left to a person (switch_on.py "also has a free month").
    both = [_line(), _line('Omi Pro: Free Month (Q4 offer)', '0.00'), _omi()]
    assert _judge([_order(lines=both)]).outcome == 'free_month'


def test_free_plan_only_and_unknown_term_pass():
    assert _judge([_order(lines=[_line(amount='0.00'), _omi()])]).outcome == 'no_paid_plan'
    assert _judge([_order(lines=[_line('Omi Wrist Band', '19.00')])]).outcome == 'term_unknown'


def test_plan_line_follows_the_jobs_test():
    assert ask_config.is_plan_line(_line())
    # requiresShipping missing or None counts as digital, as `not l['requiresShipping']` does.
    assert ask_config.is_plan_line({**_line(), 'requiresShipping': None})
    assert ask_config.is_plan_line({k: v for k, v in _line().items() if k != 'requiresShipping'})
    for line in (
        _line(ships=True),
        _line(quantity=0),
        _line('Omi Protection Plan (2 Years)'),
        _line('Omi Gift Card'),
        _line('Pro: 1st Year'),
    ):
        assert not ask_config.is_plan_line(line)


@pytest.mark.parametrize(
    'changes',
    [
        {'status': 'PARTIALLY_PAID'},
        {'status': 'PARTIALLY_REFUNDED'},
        {'status': 'REFUNDED'},
        {'status': 'VOIDED'},
        {'status': 'PENDING'},
        {'status': 'AUTHORIZED'},
        {'refunded': '10.00'},
        {'cancelled': '2026-11-21T00:00:00Z'},
    ],
)
def test_order_not_fully_paid_or_refunded_passes(changes):
    assert _judge([_order(**changes)]).outcome == 'not_paid'


def test_disputed_order_passes():
    assert _judge([_order(disputes=[{'status': 'NEEDS_RESPONSE'}])]).outcome == 'disputed'
    assert _judge([_order(disputes=[{'status': 'WON'}])]).outcome == 'disputed'


@pytest.mark.parametrize(
    'lines',
    [
        [_line('Omi Gift Bundle: Omi + 12 Months of Omi Pro', '249.00', ships=True), _line()],
        [_line(), _line('Gift wrap', '5.00', ships=True), _omi()],
        [_line(), _omi(quantity=2)],
        [_line(), _omi(), _omi()],
        [_line(quantity=2), _omi()],
        [_line(), _line('Omi Pro: 1st Month'), _omi()],
    ],
    ids=['gift bundle', 'gift item', 'two Omis', 'two Omi lines', 'two plans', 'two plan lines'],
)
def test_gift_signs_pass(lines):
    assert _judge([_order(lines=lines)]).outcome == 'gift'


def test_shipped_to_another_surname_is_a_gift_sign():
    assert _judge([_order(billing='Doe', shipping='Smith')]).outcome == 'gift'
    # Any shared word, accents and case aside, is the same family (daily.py ``norm``).
    assert _judge([_order(billing='García López', shipping='lopez')]).outcome == 'unused'
    # The customer's surname stands in for a missing billing one (switch_on.py ``own``).
    order = _order(billing=None, shipping='Smith')
    order['customer']['lastName'] = 'Doe'
    assert _judge([order]).outcome == 'gift'
    order['customer']['lastName'] = None
    assert _judge([order]).outcome == 'unused'


def test_unreadable_shipping_surname_passes():
    # The server cannot run the job's surname check, so it does not promise.
    assert _judge([_order(shipping=None)]).outcome == 'surname_unknown'
    assert _judge([_order(shipping='')]).outcome == 'surname_unknown'
    # Nothing shipped: no surname to compare, as in the job.
    assert _judge([_order(shipping=None, lines=[_line()], fulfillments=[])]).outcome == 'unused'


def test_several_open_plan_orders_on_one_email_is_a_gift_sign():
    orders = [_order('#11111', created='2026-10-05T00:00:00Z'), _order('#22222', created='2026-11-01T00:00:00Z')]
    assert _judge(orders).outcome == 'gift'
    # Support's own grant for one of them leaves a single open order (switch_on.py counts only unhandled orders).
    held = [{'status': 'canceled', 'metadata': {'shopify_order': '#11111', 'source': 'omi-support-agent'}}]
    verdict = _judge(orders, held)
    assert (verdict.outcome, verdict.order_name) == ('unused', '#22222')


def test_only_orders_since_the_jobs_start_count():
    assert ask_config.SUPPORT_JOB_SINCE == datetime(2026, 10, 1, tzinfo=timezone.utc)
    assert _judge([_order(created='2026-09-30T23:59:59Z')]).outcome == 'no_paid_plan'
    assert _judge([_order(created='2026-10-01T00:00:00Z')]).outcome == 'unused'


def test_only_orders_at_least_a_day_old_count():
    assert ask_config.MIN_ORDER_AGE_SECONDS == 24 * 3600
    young = _order(created=_iso(NOW - timedelta(hours=23, minutes=59)), fulfillments=[])
    day_old = _order(created=_iso(NOW - timedelta(hours=24)), fulfillments=[])
    assert _judge([young]).outcome == 'too_new'
    assert _judge([day_old]).outcome == 'unused'
    # Shopify sends UTC with an offset; a time without one reads as UTC; an unreadable time counts as too new.
    assert ask_config.old_enough({'createdAt': '2026-12-12T04:00:00-08:00'}, NOW)
    assert not ask_config.old_enough({'createdAt': '2026-12-12T12:01:00'}, NOW)
    assert not ask_config.old_enough({'createdAt': 'yesterday'}, NOW)
    assert not ask_config.old_enough({}, NOW)


def test_only_the_exact_order_email_matches():
    # Shopify's order search matches loosely; the server compares the whole address.
    assert _judge([_order(email='other.buyer@example.com')]).outcome == 'no_paid_plan'
    assert _judge([_order(email='Buyer@Example.com')]).outcome == 'unused'
    # The customer's email stands in for an empty order email (switch_on.py ``cache``).
    order = _order(email=None)
    order['customer']['email'] = EMAIL
    assert _judge([order]).outcome == 'unused'


def _delivery(**changes):
    return ask_config.delivery(_order(**changes), NOW)


def test_shopify_delivery_is_the_only_confirmed_one():
    two_days_ago = _iso(NOW - timedelta(days=2))
    assert _delivery() == ask_config.DELIVERED
    assert _delivery(fulfillments=[_fulfillment('IN_TRANSIT', '2026-12-12T00:00:00Z', two_days_ago)]) == 'delivered'
    assert _delivery(fulfillments=[_fulfillment('DELIVERED', None, two_days_ago)]) == 'delivered'
    assert _delivery(lines=[_line()], fulfillments=[]) == 'delivered'  # only the plan bought
    assert _delivery(fulfillments=[_fulfillment('IN_TRANSIT', None, two_days_ago)]) == ask_config.NOT_DELIVERED
    assert _delivery(fulfillments=[]) == 'not_delivered'  # not shipped yet
    # A delivered fulfillment of digital lines only, or a cancelled one, says nothing about the Omi (arrived.py).
    assert _delivery(fulfillments=[_fulfillment(ships=False)]) == 'not_delivered'
    assert _delivery(fulfillments=[_fulfillment('CANCELED')]) == 'not_delivered'


def test_shipped_more_than_21_days_ago_is_presumed():
    assert ask_config.DELIVERED_AFTER_SECONDS == 21 * 24 * 3600
    stale = _iso(NOW - timedelta(days=21, seconds=1))
    assert _delivery(fulfillments=[_fulfillment('IN_TRANSIT', None, stale)]) == ask_config.PRESUMED
    assert _delivery(fulfillments=[_fulfillment('IN_TRANSIT', None, _iso(NOW - timedelta(days=21)))]) == 'not_delivered'
    assert _delivery(fulfillments=[_fulfillment('IN_TRANSIT', None, 'soon')]) == 'not_delivered'
    # A carrier that says it failed is never presumed (arrived.py).
    for status in ('NOT_DELIVERED', 'FAILURE'):
        assert _delivery(fulfillments=[_fulfillment(status, None, stale)]) == 'not_delivered'


def test_a_band_that_came_first_is_not_the_omi():
    band = _line('Omi Wrist Band', '19.00', ships=True)
    first = _fulfillment(title='Omi Wrist Band')
    assert _delivery(lines=[_line(), _omi(), band], fulfillments=[first]) == 'not_delivered'
    assert _delivery(lines=[_line(), _omi(), band], fulfillments=[first, _fulfillment()]) == 'delivered'
    # No Omi on the order: whatever ships is what arrives.
    assert _delivery(lines=[_line(), band], fulfillments=[first]) == 'delivered'
    bundle = 'Pendant Gift Bundle'
    assert _delivery(lines=[_line(bundle, ships=True)], fulfillments=[_fulfillment(title=bundle)]) == 'delivered'
    assert _delivery(lines=[_line(bundle, ships=True), band], fulfillments=[first]) == 'not_delivered'


def _return(status='OPEN', age=timedelta(days=5)):
    return {'status': status, 'createdAt': _iso(NOW - age)}


@pytest.mark.parametrize('status', ['OPEN', 'REQUESTED', 'CANCELED'])
def test_an_open_return_passes(status):
    assert _judge([_order(returns=[_return(status)])]).outcome == 'return_open'
    assert _judge([_order(returns=[_return('CLOSED'), _return(status)])]).outcome == 'return_open'


@pytest.mark.parametrize('status', ['CLOSED', 'DECLINED'])
def test_a_finished_return_still_asks(status):
    assert _judge([_order(returns=[_return(status)])]).outcome == 'unused'


def test_a_return_counts_for_45_days():
    assert ask_config.RETURN_OPEN_SECONDS == 45 * 24 * 3600
    assert _judge([_order(returns=[_return(age=timedelta(days=45))])]).outcome == 'unused'
    assert _judge([_order(returns=[_return(age=timedelta(days=45) - timedelta(seconds=1))])]).outcome == 'return_open'
    assert _judge([_order(returns=[{'status': 'OPEN', 'createdAt': None}])]).outcome == 'return_open'


def test_the_jobs_hold_tag_passes():
    assert ask_config.JOB_HOLD_TAG == 'pro-switch-hold'
    assert _judge([_order(tags=['vip', 'pro-switch-hold'])]).outcome == 'job_hold'
    assert _judge([_order(tags=['vip'])]).outcome == 'unused'


def test_every_outcome_starts_at_zero_only_where_the_switch_is_on(monkeypatch):
    # A counter that first appears at 1 is invisible to increase(); the ramp reads a few events a day.
    for env, started in (('on', len(ask.OUTCOMES) + len(ask.LATE_OUTCOMES)), ('', 0)):
        monkeypatch.setenv('PREPAID_ORDER_ASK_ENABLED', env)
        with patch.object(ask, 'CHECKS') as checks, patch.object(ask, 'LATE') as late:
            ask.start_counters()
        assert checks.labels.call_count + late.labels.call_count == started
    source = Path(ask_config.__file__).read_text() + Path(ask.__file__).read_text()
    judged = set(re.findall(r"Verdict\('([a-z_]+)'", source)) | set(re.findall(r"return '([a-z_]+)'\n", source))
    counted = set(re.findall(r"CHECKS\.labels\(outcome='([a-z_]+)'", source))
    assert (judged - {'unused', 'year', 'month'}) | counted <= set(ask.OUTCOMES)


def test_a_subscription_carrying_the_order_holds_it():
    subscriptions = [{'status': 'canceled', 'metadata': {'shopify_order': '#12345', 'manual_extension': '1'}}]
    assert _judge([_order()], subscriptions).outcome == 'code_used'


@pytest.mark.parametrize('marker', ['redeemed_promotion_code_id', 'prepaid_code_redemption', 'manual_redemption'])
def test_any_redeemed_code_on_the_account_counts_as_used(marker):
    assert _judge([_order()], [{'status': 'canceled', 'metadata': {marker: 'x'}}]).outcome == 'code_used'


@pytest.mark.parametrize('coupon', ['omi_shopify_pro_year_20261102', 'PchpQw20', 'B5XN4vco', '31HHBoYp', '7Yu36kA7'])
def test_shopify_plan_coupon_discount_counts_as_a_used_code(coupon):
    for shape in ({'coupon': {'id': coupon}}, {'source': {'coupon': coupon}}):
        assert _judge([_order()], [{'status': 'canceled', 'discounts': [shape], 'metadata': {}}]).outcome == 'code_used'
    assert _judge([_order()], [{'status': 'canceled', 'discount': {'coupon': coupon}}]).outcome == 'code_used'


def test_another_coupon_is_not_a_used_code():
    other = [{'status': 'canceled', 'discounts': [{'coupon': {'id': 'some_other_coupon'}}], 'metadata': {}}]
    assert _judge([_order()], other).outcome == 'unused'


@pytest.mark.parametrize('status', ['active', 'trialing', 'past_due', 'unpaid', 'paused'])
def test_live_subscription_passes(status):
    assert _judge([_order()], [{'status': status, 'metadata': {}}]).outcome == 'has_plan'
    # Support's own live grant for an older order still means the account has a plan (switch_on.py ``live``).
    grant = {'status': status, 'metadata': {'shopify_order': '#11111'}}
    assert _judge([_order(), _order('#11111', created='2026-10-05T00:00:00Z')], [grant]).outcome == 'has_plan'


@pytest.mark.parametrize('status', ['canceled', 'incomplete', 'incomplete_expired'])
def test_ended_subscription_without_a_code_still_asks(status):
    assert _judge([_order()], [{'status': status, 'metadata': {}}]).outcome == 'unused'


def test_owner_admission(monkeypatch):
    monkeypatch.delenv('PREPAID_ORDER_ASK_ENABLED', raising=False)
    monkeypatch.setenv('PREPAID_ORDER_ASK_OWNERS', '*')
    assert not ask_config.owner_admitted('uid_1')
    monkeypatch.setenv('PREPAID_ORDER_ASK_ENABLED', 'on')
    assert ask_config.owner_admitted('uid_1')
    monkeypatch.setenv('PREPAID_ORDER_ASK_OWNERS', '')
    monkeypatch.setenv('PREPAID_ORDER_ASK_PERCENT', '100')
    assert ask_config.owner_admitted('uid_1')
    monkeypatch.setenv('PREPAID_ORDER_ASK_PERCENT', 'nan')
    assert not ask_config.owner_admitted('uid_1')


# ---------------------------------------------------------------- reads


def test_shopify_read_is_one_query_by_exact_email(monkeypatch):
    monkeypatch.setenv('SHOPIFY_STORE_DOMAIN', 'shop.example')
    monkeypatch.setenv('SHOPIFY_ORDERS_READ_TOKEN', 'token')
    sent = {}

    def post(url, headers, json):
        sent.update(url=url, headers=headers, json=json)
        return httpx.Response(200, json={'data': {'orders': {'nodes': [_order()]}}})

    with patch.object(ask, '_http_client', return_value=SimpleNamespace(post=post)):
        assert ask._shopify_orders(EMAIL) == [_order()]
    assert sent['url'] == 'https://shop.example/admin/api/2026-10/graphql.json'
    assert sent['headers']['X-Shopify-Access-Token'] == 'token'
    assert sent['json']['variables'] == {'q': f'email:"{EMAIL}"'}
    query = sent['json']['query']
    assert query.startswith('query(') and 'mutation' not in query
    for field in (
        'disputes',
        'tags',
        'returns(first: 10, reverse: true) { nodes { status createdAt } }',
        'lineItem { title requiresShipping }',
        'totalRefundedSet',
        'deliveredAt',
        'createdAt',
        'shippingAddress',
        'billingAddress',
    ):
        assert field in query


@pytest.mark.parametrize('email', ['a"b@example.com', 'a\\b@example.com'])
def test_email_that_would_break_the_search_reads_nothing(monkeypatch, email):
    monkeypatch.setenv('SHOPIFY_STORE_DOMAIN', 'shop.example')
    monkeypatch.setenv('SHOPIFY_ORDERS_READ_TOKEN', 'token')
    with patch.object(ask, '_http_client') as client:
        assert ask._shopify_orders(email) == []
    client.assert_not_called()


@pytest.mark.parametrize(
    'response, reason',
    [
        (httpx.Response(429, json={}), 'http_error'),
        (httpx.Response(200, json={'errors': [{'message': 'Throttled'}]}), 'http_error'),
        (httpx.Response(200, json={'data': None}), 'malformed'),
    ],
)
def test_shopify_failures_are_lookup_failures(monkeypatch, response, reason):
    monkeypatch.setenv('SHOPIFY_STORE_DOMAIN', 'shop.example')
    monkeypatch.setenv('SHOPIFY_ORDERS_READ_TOKEN', 'token')
    with patch.object(ask, '_http_client', return_value=SimpleNamespace(post=lambda *a, **k: response)):
        with pytest.raises(ask.LookupFailed) as excinfo:
            ask._shopify_orders(EMAIL)
    assert excinfo.value.reason == reason


def test_shopify_unconfigured_is_a_lookup_failure(monkeypatch):
    monkeypatch.delenv('SHOPIFY_STORE_DOMAIN', raising=False)
    monkeypatch.delenv('SHOPIFY_ORDERS_READ_TOKEN', raising=False)
    with pytest.raises(ask.LookupFailed) as excinfo:
        ask._shopify_orders(EMAIL)
    assert excinfo.value.reason == 'unconfigured'


class _ReadOnly:
    """A Stripe resource service that only answers reads; any write lands in __getattr__."""

    def __init__(self, **reads):
        self.calls = []
        for name, result in reads.items():
            setattr(self, name, self._record(name, result))

    def _record(self, name, result):
        def call(params):
            self.calls.append((name, params))
            return result

        return call

    def __getattr__(self, name):
        raise AssertionError(f'unexpected Stripe call {name}')


def test_stripe_read_is_a_search_by_uid_only(monkeypatch):
    subscriptions = _ReadOnly(search=SimpleNamespace(data=[SimpleNamespace(to_dict=lambda: {'id': 'sub_1'})]))
    monkeypatch.setattr(ask.stripe, 'api_key', 'sk_test_read')
    with patch.object(ask, '_stripe_client', return_value=SimpleNamespace(subscriptions=subscriptions)):
        assert ask._stripe_subscriptions("uid_1'") == [{'id': 'sub_1'}]
    assert subscriptions.calls == [
        ('search', {'query': "metadata['uid']:'uid_1\\''", 'limit': 100, 'expand': ['data.discounts']})
    ]


@pytest.mark.parametrize(
    'statuses, live',
    [([], False), (['canceled', 'incomplete_expired'], False), (['canceled', 'past_due'], True), (['paused'], True)],
)
def test_live_plan_on_email_reads_customers_by_the_lowercased_email(monkeypatch, statuses, live):
    customer = {'id': 'cus_1', 'subscriptions': {'data': [{'status': status} for status in statuses]}}
    customers = _ReadOnly(list=SimpleNamespace(data=[SimpleNamespace(to_dict=lambda: customer)]))
    monkeypatch.setattr(ask.stripe, 'api_key', 'sk_test_read')
    with patch.object(ask, '_stripe_client', return_value=SimpleNamespace(customers=customers)):
        assert ask._live_plan_on_email(' Buyer@Example.com ') is live
    assert customers.calls == [('list', {'email': EMAIL, 'limit': 20, 'expand': ['data.subscriptions']})]


def test_discounted_since_reads_each_customers_invoices_after_the_order(monkeypatch):
    since = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)
    pages = {
        'cus_1': [{'total_discount_amounts': [{'amount': 0}]}, {'total_discount_amounts': []}],
        'cus_2': [{'total_discount_amounts': [{'amount': 2999, 'discount': 'di_1'}]}],
    }

    class Invoices(_ReadOnly):
        def list(self, params):
            self.calls.append(('list', params))
            return SimpleNamespace(data=[SimpleNamespace(to_dict=lambda i=i: i) for i in pages[params['customer']]])

    monkeypatch.setattr(ask.stripe, 'api_key', 'sk_test_read')
    invoices = Invoices()
    subscriptions = [{'customer': 'cus_2'}, {'customer': 'cus_1'}, {'customer': 'cus_1'}, {'customer': None}]
    with patch.object(ask, '_stripe_client', return_value=SimpleNamespace(invoices=invoices)):
        assert ask._discounted_since(subscriptions, since) is True
        assert invoices.calls == [
            ('list', {'customer': 'cus_1', 'created': {'gt': int(since.timestamp())}, 'limit': 100}),
            ('list', {'customer': 'cus_2', 'created': {'gt': int(since.timestamp())}, 'limit': 100}),
        ]
        assert ask._discounted_since([{'customer': 'cus_1'}], since) is False
        invoices.calls.clear()
        assert ask._discounted_since([], since) is False
        assert invoices.calls == []


def test_stripe_reads_without_a_key_are_unconfigured(monkeypatch):
    monkeypatch.setattr(ask.stripe, 'api_key', None)
    monkeypatch.delenv('STRIPE_API_KEY', raising=False)
    for read in (lambda: ask._stripe_subscriptions('uid_1'), lambda: ask._live_plan_on_email(EMAIL)):
        with pytest.raises(ask.LookupFailed) as excinfo:
            read()
        assert excinfo.value.reason == 'unconfigured'


def test_app_profile_plan_reads_two_fields_of_the_user_document():
    reads = []
    documents = {
        'uid_1': {'subscription': {'plan': 'basic', 'stripe_subscription_id': 'sub_own'}},
        'uid_bare': {'subscription': {'plan': 7, 'stripe_subscription_id': ''}},
        'uid_none': {},
    }

    def document(uid):
        def get(fields):
            reads.append((uid, fields))
            return SimpleNamespace(exists=uid in documents, to_dict=lambda: documents[uid])

        return SimpleNamespace(get=get)

    fake_db = SimpleNamespace(collection=lambda name: SimpleNamespace(document=document) if name == 'users' else None)
    with patch.object(asked_db, 'db', fake_db):
        assert asked_db.app_profile_plan('uid_1') == (True, 'basic', 'sub_own')
        assert asked_db.app_profile_plan('uid_bare') == (True, None, None)
        assert asked_db.app_profile_plan('uid_none') == (True, None, None)
        assert asked_db.app_profile_plan('uid_gone') == (False, None, None)
    assert reads[0] == ('uid_1', ['subscription.plan', 'subscription.stripe_subscription_id'])
    assert len(reads) == 4


def test_marker_is_set_once_and_expires(redis):
    # SET NX: of two attempts racing past the read, only one sets the marker and is refused.
    assert asked_db.mark_asked('uid_1', 60) is True
    assert asked_db.mark_asked('uid_1', 60) is False
    assert asked_db.asked('uid_1')
    redis.now += 60
    assert not asked_db.asked('uid_1')
    assert asked_db.mark_asked('uid_1', 60) is True


def test_own_plan_is_read_by_id_only_when_the_uid_search_lacks_it(monkeypatch):
    retrieved = []

    def retrieve(subscription_id):
        retrieved.append(subscription_id)
        if subscription_id == 'sub_gone':
            raise ask.stripe.InvalidRequestError('No such subscription', 'id')
        return SimpleNamespace(to_dict=lambda: {'id': subscription_id, 'status': 'active'})

    monkeypatch.setattr(ask.stripe, 'api_key', 'sk_test_read')
    found = [{'id': 'sub_old', 'status': 'canceled'}, {'id': 'sub_live', 'status': 'past_due'}]
    with patch.object(
        ask, '_stripe_client', return_value=SimpleNamespace(subscriptions=SimpleNamespace(retrieve=retrieve))
    ):
        assert ask._own_plan_live(None, found) is False
        assert ask._own_plan_live('sub_old', found) is False
        assert ask._own_plan_live('sub_live', found) is True
        assert retrieved == []
        assert ask._own_plan_live('sub_other', found) is True
        assert retrieved == ['sub_other']
        with pytest.raises(ask.LookupFailed) as excinfo:
            ask._own_plan_live('sub_gone', found)
        assert excinfo.value.reason == 'unavailable'


# ---------------------------------------------------------------- the endpoint


def _checkout(promotion_code=None):
    created = []

    def create_session(uid, price_id, idempotency_key, **options):
        created.append(options)
        return SimpleNamespace(url='https://checkout.stripe.com/c/pay/cs_test', id='cs_test')

    with (
        patch.object(payment, 'is_purchasable_price_id', return_value=True),
        patch.object(payment.subscription_utils, 'can_user_make_payment', return_value=(True, '')),
        patch.object(payment.subscription_utils, 'new_buyer_single_plan_violation', return_value=None),
        patch.object(payment, '_try_reactivate_subscription', return_value=None),
        patch.object(payment.users_db, 'get_stripe_customer_id', return_value=None),
        patch.object(payment.play_subscriptions_db, 'is_play_customer', return_value=False),
        patch.object(payment.stripe_utils, 'create_subscription_checkout_session', side_effect=create_session),
    ):
        result = payment.create_checkout_session_endpoint(
            CreateCheckoutRequest(price_id='price_1', trial_days=7, promotion_code=promotion_code), uid='uid_1'
        )
    return result, created


def test_endpoint_refuses_the_first_tap_and_opens_checkout_on_the_second(switch_on, redis, world):
    result, created = _checkout()
    assert result.status_code == 400
    assert json.loads(result.body) == {'detail': DELIVERED, 'code': 'prepaid_year_unused'}
    assert created == []
    result, created = _checkout()
    assert result['session_id'] == 'cs_test'
    assert len(created) == 1


def test_endpoint_tells_an_unverified_account_nothing(switch_on, redis, world, caplog):
    # Signing up with someone else's address must not reveal that person's order.
    world.verified = False
    with caplog.at_level('DEBUG'):
        result, created = _checkout()
    assert result['session_id'] == 'cs_test' and len(created) == 1
    shown = json.dumps(result, default=str) + caplog.text
    for leak in ('12345', 'already paid', 'a year', 'prepaid_year_unused', EMAIL):
        assert leak not in shown
    assert world.shopify_calls == 0
    world.verified = True
    result, _ = _checkout()
    assert json.loads(result.body)['detail'] == DELIVERED


def test_endpoint_with_the_switch_off_opens_checkout(monkeypatch, redis, world):
    monkeypatch.delenv('PREPAID_ORDER_ASK_ENABLED', raising=False)
    result, created = _checkout()
    assert result['session_id'] == 'cs_test'
    assert world.shopify_calls == 0


def test_endpoint_passes_the_typed_code_coupon(switch_on, redis, world):
    promo = SimpleNamespace(id='promo_1', coupon={'id': 'omi_shopify_pro_year_20261102'})
    promo.to_dict = lambda: {'id': 'promo_1', 'coupon': {'id': 'omi_shopify_pro_year_20261102'}}
    with patch.object(payment.stripe.PromotionCode, 'list', return_value=SimpleNamespace(data=[promo])):
        result, created = _checkout(promotion_code='OMI-AAAA-BBBB')
    assert result['session_id'] == 'cs_test'
    assert world.shopify_calls == 0
