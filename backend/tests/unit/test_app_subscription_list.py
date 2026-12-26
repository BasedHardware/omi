"""The list of app subscriptions a person pays for."""

import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
import stripe  # noqa: E402

import utils.app_subscription_stops as stops  # noqa: E402
import utils.stripe as stripe_utils  # noqa: E402
from tests.unit._app_subscription_world import PERIOD_END, UID, client, later, reject, world  # noqa: E402,F401

# --- the list a payer sees ---


def test_a_payer_sees_a_subscription_of_a_rejected_and_of_a_deleted_app(world, client):
    world.stripe.add('sub_1')
    world.stripe.add(
        'sub_twice', current_period_end=PERIOD_END + 50, cancel_at=PERIOD_END + 50, cancel_at_period_end=True
    )
    world.stripe.add('sub_gone', app_id='gone', status='past_due')
    world.sub('sub_gone')['items']['data'][0]['quantity'] = 3
    world.stripe.add('sub_ended', app_id='ended', status='canceled')
    world.stripe.add('sub_stranger', uid='someone else')
    world.stripe.add('sub_plan', app_id=None)
    world.app().update(status='rejected', approved=False)
    rows = client.get('/v1/app-subscriptions').json()['subscriptions']
    assert [(r['app_id'], r['name'], r['amount'], r['ends'], r['current_period_end']) for r in rows] == [
        ('app', 'Sleep Coach', 100, False, PERIOD_END),
        ('app', 'Sleep Coach', 100, True, PERIOD_END + 50),
        ('gone', 'Sleep Coach', 300, False, PERIOD_END),
    ]
    assert client.limited == [(UID, 'payments:app_subscriptions')]


@pytest.mark.parametrize('ends', [(PERIOD_END, PERIOD_END + 50), (PERIOD_END + 50, PERIOD_END)])
def test_two_subscriptions_of_one_app_keep_their_own_days(world, client, ends):
    for number, end in enumerate(ends):
        world.stripe.add(f'sub_{number}', current_period_end=end, cancel_at=end, cancel_at_period_end=True)
    rows = client.get('/v1/app-subscriptions').json()['subscriptions']
    assert [(r['ends'], r['current_period_end']) for r in rows] == [(True, day) for day in ends]


def test_prices_in_two_currencies_are_never_added_up(world, client):
    world.stripe.add('sub_1')
    world.stripe.add('sub_2')
    world.sub('sub_2')['items']['data'][0]['price'].update(currency='eur', unit_amount=90)
    rows = client.get('/v1/app-subscriptions').json()['subscriptions']
    assert [(r['app_id'], r['amount'], r['currency']) for r in rows] == [('app', 100, 'usd'), ('app', 90, 'eur')]


def test_a_name_that_cannot_be_read_hides_no_subscription(world, client, monkeypatch):
    world.stripe.add('sub_gone', app_id='gone')
    world.stripe.add('sub_other', app_id='other')
    world.stripe.add('sub_1')

    def down(product):
        raise stripe.APIConnectionError('down')

    monkeypatch.setattr(stripe.Product, 'retrieve', down)
    rows = client.get('/v1/app-subscriptions').json()['subscriptions']
    assert [(r['app_id'], r['name']) for r in rows] == [
        ('gone', 'App subscription · gone'),
        ('other', 'App subscription · other'),
        ('app', 'Sleep Coach'),
    ]


def test_an_end_date_of_its_own_shows_as_ending_on_that_day(world, client):
    world.stripe.add('sub_1', cancel_at=PERIOD_END - 1000)
    row = client.get('/v1/app-subscriptions').json()['subscriptions'][0]
    assert row['ends'] is True and row['current_period_end'] == PERIOD_END - 1000


def test_a_payer_without_a_label_in_stripe_is_found_by_the_receipt(world, client):
    world.stripe.add('sub_1', uid=None)
    world.stripe.add('sub_not_theirs', uid='someone else')
    world.stripe.add('sub_of_another_app', app_id='other', uid=None)
    receipts = ['sub_1', 'sub_not_theirs', 'sub_of_another_app', 'sub_unknown_to_stripe', None]
    world.store.docs[('users', UID)]['paid_app_subscription_ids'] = {'app': receipts}
    rows = client.get('/v1/app-subscriptions').json()['subscriptions']
    assert [(r['app_id'], r['amount']) for r in rows] == [('app', 100)]


def test_the_list_uses_the_final_state(world, client):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    world.stripe.before['retrieve'] = lambda: world.sub().update(cancel_at=None, cancel_at_period_end=False)
    assert client.get('/v1/app-subscriptions').json()['subscriptions'][0]['ends'] is False


def test_a_failed_read_or_a_missing_key_is_never_an_empty_list(world, client, monkeypatch):
    world.stripe.down = True
    assert client.get('/v1/app-subscriptions').status_code == 503
    world.stripe.down = False
    monkeypatch.setattr(stripe_utils.stripe, 'api_key', None)
    assert client.get('/v1/app-subscriptions').status_code == 503


@pytest.mark.parametrize(
    "labels", [dict(uid='other'), dict(app_id='other'), dict(uid='other', app_id='other'), dict(uid=None, app_id=None)]
)
def test_changed_owner_or_app_does_not_leak_the_new_price(world, client, labels):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())

    def reassign():
        world.sub()['metadata'].update(labels)
        world.sub()['items']['data'][0]['price']['unit_amount'] = 9876

    world.stripe.before['retrieve'] = reassign
    assert client.get('/v1/app-subscriptions').json()['subscriptions'] == []


def test_a_later_stop_does_not_hide_the_next_renewal(world, client):
    world.stripe.add('sub_1', cancel_at=PERIOD_END + 31 * 86400)
    row = client.get('/v1/app-subscriptions').json()['subscriptions'][0]
    assert not row['ends'] and row['current_period_end'] == PERIOD_END
    reject(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.sub()['cancel_at'] == PERIOD_END


def test_prepaid_time_is_preserved(world, client):
    end = PERIOD_END + 31 * 86400
    world.stripe.add('sub_1', cancel_at=end, discount={'coupon': 'omi_shopify_pro_year_20261102', 'end': end})
    row = client.get('/v1/app-subscriptions').json()['subscriptions'][0]
    assert row['ends'] and row['current_period_end'] == end
    reject(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert not world.stripe.writes


def test_cancelling_during_a_draft_renewal_promises_no_unpaid_month(world, client):
    world.stripe.add('sub_1', invoice='draft')
    world.sub()['latest_invoice'].update(attempted=False, charge=None, payment_intent=None)
    reject(world)
    assert client.get('/v1/app-subscriptions').json()['subscriptions'][0]['current_period_end'] is None
    assert client.delete('/v1/apps/app/subscription').json()['cancel_at_period_end']
    assert client.get('/v1/app-subscriptions').json()['subscriptions'][0]['current_period_end'] is None
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.sub()['status'] == 'canceled'
    assert all(world.stripe.writes[-1][1][key] is False for key in ('invoice_now', 'prorate'))
    assert client.get('/v1/app-subscriptions').json()['subscriptions'] == []
