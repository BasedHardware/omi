"""Checkout's prepaid-year ask: refuse a new trial or plan once when the account already paid for a Shopify Pro year
whose code looks unused; a second attempt within 24 h goes through; any lookup failure lets the purchase through."""

import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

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


def _iso(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def _line(title='Omi Pro: 1st Year', amount='199.00', quantity=1, ships=False):
    return {
        'title': title,
        'requiresShipping': ships,
        'currentQuantity': quantity,
        'discountedTotalSet': {'shopMoney': {'amount': amount}},
    }


def _order(name='#12345', status='PAID', email=EMAIL, lines=None, cancelled=None, created='2026-11-20T10:00:00Z'):
    return {
        'name': name,
        'email': email,
        'createdAt': created,
        'cancelledAt': cancelled,
        'displayFinancialStatus': status,
        'lineItems': {'nodes': lines if lines is not None else [_line(), _line('Omi', '89.00', ships=True)]},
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
        self.shopify_calls = 0
        self.stripe_calls = 0

    def shopify(self, email):
        self.shopify_calls += 1
        return self.orders

    def stripe(self, uid):
        self.stripe_calls += 1
        return self.subscriptions


@pytest.fixture
def world():
    state = World([_order()])
    with (
        patch.object(ask.auth_db, 'get_email_and_verified', side_effect=lambda uid: (state.email, state.verified)),
        patch.object(ask, '_shopify_orders', side_effect=lambda email: state.shopify(email)),
        patch.object(ask, '_stripe_subscriptions', side_effect=lambda uid: state.stripe(uid)),
    ):
        yield state


def _count(outcome):
    return ask.CHECKS.labels(outcome=outcome)._value.get()


# ---------------------------------------------------------------- the ask, once


def test_first_attempt_is_refused_with_the_order_number(switch_on, redis, world):
    assert ask.checkout_refusal('uid_1') == {
        'detail': (
            'You already paid for a year of Omi Pro with order #12345. Use the code from your order email and pay '
            'nothing. If that year is for someone else, tap again to continue.'
        ),
        'code': 'prepaid_year_unused',
    }
    assert redis.exists('prepaid_order_ask:uid_1')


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
    assert ask.checkout_refusal('uid_2')


def test_code_already_used_passes(switch_on, redis, world):
    world.subscriptions = [
        {'status': 'trialing', 'metadata': {'uid': 'uid_1', 'redeemed_promotion_code_id': 'promo_x'}}
    ]
    before = _count('code_used')
    assert ask.checkout_refusal('uid_1') is None
    assert _count('code_used') == before + 1
    assert not redis.exists('prepaid_order_ask:uid_1')


@pytest.mark.parametrize('status', ['PARTIALLY_PAID', 'PARTIALLY_REFUNDED', 'REFUNDED', 'PENDING', 'AUTHORIZED'])
def test_order_not_fully_paid_or_refunded_passes(switch_on, redis, world, status):
    world.orders = [_order(status=status)]
    assert ask.checkout_refusal('uid_1') is None
    assert world.stripe_calls == 0


def test_refunded_year_line_passes(switch_on, redis, world):
    world.orders = [_order(lines=[_line(quantity=0)])]
    assert ask.checkout_refusal('uid_1') is None


def test_order_younger_than_a_day_passes(switch_on, redis, world):
    world.orders = [_order(created=_iso(datetime.now(timezone.utc) - timedelta(hours=23, minutes=59)))]
    before = _count('no_paid_year')
    assert ask.checkout_refusal('uid_1') is None
    assert _count('no_paid_year') == before + 1
    assert world.stripe_calls == 0
    assert not redis.exists('prepaid_order_ask:uid_1')


def test_order_a_day_old_asks(switch_on, redis, world):
    world.orders = [_order(created=_iso(datetime.now(timezone.utc) - timedelta(hours=24)))]
    assert ask.checkout_refusal('uid_1')['code'] == 'prepaid_year_unused'


def test_unverified_email_gets_the_sentence_without_the_order_number(switch_on, redis, world):
    world.verified = False
    detail = ask.checkout_refusal('uid_1')['detail']
    assert detail == (
        'You already paid for a year of Omi Pro. Use the code from your order email and pay nothing. '
        'If that year is for someone else, tap again to continue.'
    )
    assert '12345' not in detail


def test_account_without_email_passes(switch_on, redis, world):
    world.email = None
    assert ask.checkout_refusal('uid_1') is None
    assert world.shopify_calls == 0


def test_prepaid_year_code_typed_at_checkout_is_the_code_being_used(switch_on, redis, world):
    typed = {'id': 'promo_1', 'coupon': {'id': 'omi_shopify_pro_year_20261102'}}
    assert ask.checkout_refusal('uid_1', promotion=typed) is None
    assert world.shopify_calls == 0
    other = {'id': 'promo_2', 'promotion': {'coupon': 'some_other_coupon'}}
    assert ask.checkout_refusal('uid_1', promotion=other)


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


def test_unexpected_error_passes_and_is_counted(switch_on, redis, world):
    with (
        patch.object(ask.auth_db, 'get_email_and_verified', side_effect=RuntimeError('firebase down')),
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


def test_saturated_pool_passes_and_is_counted(switch_on, redis, world):
    with (
        patch.object(ask.prepaid_order_ask_executor, 'submit', side_effect=ask.ExecutorSaturatedError('full')),
        patch.object(ask, 'record_fallback') as fallback,
    ):
        assert ask.checkout_refusal('uid_1') is None
    assert fallback.call_args.kwargs['reason'] == 'capacity_full'


# ---------------------------------------------------------------- the rule (pure)


def test_only_fully_paid_pro_year_lines_count():
    assert ask_config.year_units(_order()) == 1
    for title in ('Omi Unlimited: 1st Year', 'Omi Pro Yearly Plan', 'Omi Unlimited Yearly Plan (Bundle)'):
        assert ask_config.year_units(_order(lines=[_line(title)])) == 1
    for title in ('Omi Pro: 1st Month', 'Omi Pro: First 3 Months', 'Omi Pro: Free Month (Q4 offer)', 'Omi Gift Card'):
        assert ask_config.year_units(_order(lines=[_line(title)])) == 0
    assert ask_config.year_units(_order(lines=[_line(amount='0.00')])) == 0
    assert ask_config.year_units(_order(lines=[_line(ships=True)])) == 0
    assert ask_config.year_units(_order(lines=[_line(quantity=2)])) == 2


def test_only_orders_at_least_a_day_old_count():
    assert ask_config.MIN_ORDER_AGE_SECONDS == 24 * 3600
    young = _order(created=_iso(NOW - timedelta(hours=23, minutes=59)))
    day_old = _order(created=_iso(NOW - timedelta(hours=24)))
    assert ask_config.paid_year_orders([young], EMAIL, NOW) == []
    assert ask_config.unused_order([young], [], EMAIL, NOW) is None
    assert ask_config.paid_year_orders([day_old], EMAIL, NOW) == [('#12345', 1)]
    assert ask_config.unused_order([day_old], [], EMAIL, NOW) == '#12345'
    # Shopify sends UTC with an offset; a time without one reads as UTC; an unreadable time counts as too new.
    assert ask_config.old_enough({'createdAt': '2026-12-12T04:00:00-08:00'}, NOW)
    assert not ask_config.old_enough({'createdAt': '2026-12-12T12:01:00'}, NOW)
    assert not ask_config.old_enough({'createdAt': 'yesterday'}, NOW)
    assert not ask_config.old_enough({}, NOW)


def test_a_young_second_order_does_not_ask_while_the_older_one_is_used():
    orders = [
        _order('#11111', created='2026-10-01T00:00:00Z'),
        _order('#22222', created=_iso(NOW - timedelta(hours=2))),
    ]
    used = [{'metadata': {'redeemed_promotion_code_id': 'promo_1'}}]
    assert ask_config.unused_order(orders, used, EMAIL, NOW) is None
    assert ask_config.unused_order(orders, used, EMAIL, NOW + timedelta(days=1)) == '#22222'


def test_cancelled_order_does_not_count():
    assert ask_config.paid_year_orders([_order(cancelled='2026-11-21T00:00:00Z')], EMAIL, NOW) == []


def test_only_the_exact_order_email_matches():
    # Shopify's order search matches loosely; the server compares the whole address.
    assert ask_config.paid_year_orders([_order(email='other.buyer@example.com')], EMAIL, NOW) == []
    assert ask_config.paid_year_orders([_order(email='Buyer@Example.com')], EMAIL, NOW) == [('#12345', 1)]


def test_a_subscription_carrying_the_order_holds_it():
    subscriptions = [{'status': 'trialing', 'metadata': {'shopify_order': '#12345', 'manual_extension': '1'}}]
    assert ask_config.unused_order([_order()], subscriptions, EMAIL, NOW) is None


def test_support_grant_with_prepaid_marker_holds_its_order_only():
    orders = [_order('#12345'), _order('#22222', created='2026-12-01T00:00:00Z')]
    subscriptions = [{'metadata': {'shopify_order': '#12345', 'prepaid_code_redemption': '1'}}]
    assert ask_config.unused_order(orders, subscriptions, EMAIL, NOW) == '#22222'


def test_prepaid_year_coupon_discount_counts_as_a_used_code():
    subscriptions = [{'discounts': [{'coupon': {'id': 'omi_shopify_pro_year_20261102'}}], 'metadata': {}}]
    assert ask_config.unused_order([_order()], subscriptions, EMAIL, NOW) is None
    other = [{'discounts': [{'coupon': {'id': 'some_other_coupon'}}], 'metadata': {}}]
    assert ask_config.unused_order([_order()], other, EMAIL, NOW) == '#12345'


def test_two_paid_years_and_one_used_code_still_asks_with_the_newest_order():
    orders = [_order('#11111', created='2026-10-01T00:00:00Z'), _order('#22222', created='2026-12-01T00:00:00Z')]
    subscriptions = [{'metadata': {'redeemed_promotion_code_id': 'promo_1'}}]
    assert ask_config.unused_order(orders, subscriptions, EMAIL, NOW) == '#22222'
    subscriptions.append({'metadata': {'manual_redemption': 'intercom-1'}})
    assert ask_config.unused_order(orders, subscriptions, EMAIL, NOW) is None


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
    assert sent['json']['query'].startswith('query(')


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


def test_stripe_read_is_a_search_by_uid_only(monkeypatch):
    calls = []

    class Subscriptions:
        def search(self, params):
            calls.append(params)
            return SimpleNamespace(data=[SimpleNamespace(to_dict=lambda: {'id': 'sub_1'})])

        def __getattr__(self, name):  # any write would land here
            raise AssertionError(f'unexpected Stripe call {name}')

    monkeypatch.setattr(ask.stripe, 'api_key', 'sk_test_read')
    with patch.object(ask, '_stripe_client', return_value=SimpleNamespace(subscriptions=Subscriptions())):
        assert ask._stripe_subscriptions("uid_1'") == [{'id': 'sub_1'}]
    assert calls == [{'query': "metadata['uid']:'uid_1\\''", 'limit': 100, 'expand': ['data.discounts']}]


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
    body = __import__('json').loads(result.body)
    assert body['code'] == 'prepaid_year_unused'
    assert body['detail'].startswith('You already paid for a year of Omi Pro with order #12345.')
    assert created == []
    result, created = _checkout()
    assert result['session_id'] == 'cs_test'
    assert len(created) == 1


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
