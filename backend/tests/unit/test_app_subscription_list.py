"""The list of app subscriptions a person pays for."""

import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')


import utils.app_subscription_stops as stops  # noqa: E402
import utils.stripe as stripe_utils  # noqa: E402
from tests.unit._app_subscription_world import PERIOD_END, UID, client, later, reject, world  # noqa: E402,F401

# --- the list a payer sees ---


def test_a_payer_sees_a_subscription_of_a_rejected_and_of_a_deleted_app(world, client):
    world.stripe.add('sub_1')
    world.stripe.add('sub_twice', cancel_at=PERIOD_END + 50, cancel_at_period_end=True)
    world.stripe.add('sub_gone', app_id='gone', status='past_due')
    world.sub('sub_gone')['items']['data'][0]['quantity'] = 3
    world.stripe.add('sub_ended', app_id='ended', status='canceled')
    world.stripe.add('sub_stranger', uid='someone else')
    world.stripe.add('sub_plan', app_id=None)
    world.app().update(status='rejected', approved=False)
    rows = client.get('/v1/app-subscriptions').json()['subscriptions']
    assert [(r['app_id'], r['name'], r['amount'], r['ends'], r['current_period_end']) for r in rows] == [
        ('app', 'Sleep Coach', 200, False, PERIOD_END + 50),
        ('gone', 'Sleep Coach', 300, False, PERIOD_END),
    ]
    assert client.limited == [(UID, 'payments:app_subscriptions')]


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


def test_the_list_shows_the_state_after_it_recorded_the_visit(world, client):
    """The app returns while the list is read: the person sees that the subscription goes on."""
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
