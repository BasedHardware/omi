"""When a removed app is back in time its subscriptions go on, billed once, except for a person who said no."""

import copy
import os
import time
from datetime import datetime, timedelta, timezone

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
import stripe  # noqa: E402

import database.apps as apps_db  # noqa: E402
import routers.payment as payment_routes  # noqa: E402
import utils.app_subscription_stops as stops  # noqa: E402
import utils.apps as apps_utils  # noqa: E402
from tests.unit._app_subscription_world import (
    DAY,
    PERIOD_END,
    UID,
    _cancel,
    _open_app_page,
    _open_list,
    approve,
    client,
    later,
    paid,
    reject,
    world,
)  # noqa: E402,F401

# --- the app comes back ---


def test_an_app_back_before_the_period_ends_goes_on_without_a_second_bill(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_stranger', uid='other payer')
    before = copy.deepcopy(world.stripe.subs)
    reject(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert 'next_try_at' not in world.store.order()  # the stop is long done when the app comes back
    world.stripe.writes.clear()
    approve(world)
    assert stops.run_due(later()) == {'recheck': 1}
    goes_on = {'cancel_at_period_end': False, 'metadata': {'going_on_with_app': '1'}}
    back = {
        'metadata': {
            'ended_with_app': '',
            'going_on_with_app': '',
            'went_on_with_app': world.store.order()['requested_at'].isoformat(),
        }
    }
    # The only change is the end that is taken back: no new subscription, price, period or invoice.
    assert world.stripe.writes == [
        ('sub_1', goes_on),
        ('sub_1', back),
        ('sub_stranger', goes_on),
        ('sub_stranger', back),
    ]
    for sub_id, was in before.items():
        assert {**world.sub(sub_id), 'metadata': was['metadata']} == was
    assert stops.run_due(later(days=2)) == {'offered_again': 1}
    assert len(world.stripe.writes) == 4 and world.store.order()['changes'] == {'went_on': 2}


def test_an_app_back_before_the_first_pass_stops_nobody(world):
    world.stripe.add('sub_1')
    reject(world)
    world.stripe.down = True
    assert stops.run_due(later()) == {'failed': 1}
    approve(world)
    world.stripe.down = False
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert world.stripe.writes == []


def test_a_persons_own_cancellation_is_never_taken_back(world):
    world.stripe.add('sub_own_cancel', cancel_at_period_end=True, cancel_at=PERIOD_END)
    world.stripe.add('sub_later', uid='other payer')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_own_cancel'}
    world.sub('sub_later')['cancel_at'] = PERIOD_END  # the person cancels once the app is back
    stops.run_due(later(days=2))
    assert world.stripe.ending() == {'sub_own_cancel', 'sub_later'}


@pytest.mark.parametrize('ask', [_cancel, _open_app_page, _open_list])
def test_we_stopped_it_and_the_person_said_no_so_the_return_charges_nobody(world, client, ask):
    """The cancel request finds that the subscription ends already and writes nothing to Stripe."""
    world.stripe.add('sub_1')
    world.stripe.add('sub_silent', uid='other payer')
    reject(world)
    stops.run_due(later())
    before = len(world.stripe.writes)
    ask(client)
    assert len(world.stripe.writes) == before
    approve(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert world.stripe.ending() == {'sub_1'}
    assert world.store.order()['changes'] == {'went_on': 1, 'left_stopped': 1}


def test_the_no_still_counts_after_another_round(world, client):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    _cancel(client)
    for _ in range(2):
        approve(world)
        reject(world)
        stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_a_no_from_an_earlier_round_does_not_end_a_later_purchase(world, client):
    world.stripe.add('sub_1')
    world.store.docs[('users', UID)]['app_subscription_asked_at'] = {'app': datetime.now(timezone.utc) - DAY}
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == set()


def test_a_cancel_request_during_the_return_wins(world, client):
    """It reads "already ending" and so writes nothing, just before our change lets the subscription go on."""
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.before['modify'] = lambda: _cancel(client)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}
    stops.run_due(later(days=2))
    assert world.stripe.ending() == {'sub_1'}


def test_a_cancel_request_during_the_stop_is_not_taken_for_ours(world, client):
    world.stripe.add('sub_1')
    reject(world)
    world.stripe.before['modify'] = lambda: _cancel(client)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_a_return_that_died_half_way_is_finished_and_never_against_a_no(world, client):
    world.stripe.add('sub_1')
    world.stripe.add('sub_2', uid='other payer')
    reject(world)
    stops.run_due(later())
    approve(world)
    for sub_id in ('sub_1', 'sub_2'):  # both go on, and the process died before the mark was taken off
        world.sub(sub_id).update(cancel_at=None, cancel_at_period_end=False)
        world.sub(sub_id)['metadata']['going_on_with_app'] = '1'
    apps_db.record_app_subscription_ask(UID, 'app')
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}
    assert 'ended_with_app' not in world.sub('sub_2')['metadata']


@pytest.mark.parametrize(
    'change',
    [
        lambda world: world.sub()['metadata'].pop('uid'),
        lambda world: world.sub()['metadata'].update(ended_with_app=f'1x:rejected:{int(time.time())}'),
        lambda world: world.sub()['metadata'].update(ended_with_app='1:rejected'),
        lambda world: world.sub()['metadata'].pop('ended_with_app'),  # what Support does for a person who wrote
        lambda world: world.sub()['cancellation_details'].update(comment='asked support to cancel'),
        lambda world: world.sub()['cancellation_details'].update(feedback='too_expensive'),
        lambda world: world.sub().update(cancel_at_period_end=False),  # an end date somebody else set
        lambda world: world.sub().update(canceled_at=int(time.time()) + 3600),  # cancelled again in Stripe's pages
        lambda world: world.sub().update(canceled_at=None),
        lambda world: world.sub().update(latest_invoice=paid(amount_refunded=100)),
        lambda world: world.sub().update(latest_invoice=paid(amount_refunded=1)),
        lambda world: world.sub().update(latest_invoice=paid(disputed=True)),
        lambda world: world.sub().update(latest_invoice={**paid(), 'post_payment_credit_notes_amount': 100}),
        lambda world: world.sub().update(earlier_invoices=[paid(disputed=True)]),  # banks take weeks
        lambda world: world.sub().update(latest_invoice={**paid(), 'charge': None}),
        lambda world: world.sub().update(latest_invoice=None),
        lambda world: world.sub().update(latest_invoice={**paid(), 'status': 'open'}),
        lambda world: world.sub()['latest_invoice']['charge'].pop('disputed'),
        lambda world: world.sub()['latest_invoice']['charge'].pop('amount_refunded'),
        lambda world: world.store.docs.pop(('users', UID)),
    ],
)
def test_whoever_cannot_be_told_apart_from_a_no_stays_stopped(world, change):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    change(world)
    approve(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_payments_that_cannot_be_read_take_nothing_back(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.before['invoices'] = lambda: (_ for _ in ()).throw(stripe.APIConnectionError('down'))
    assert stops.run_due(later()) == {'failed': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_a_refund_during_the_return_wins(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.before['modify'] = lambda: world.sub().update(latest_invoice=paid(amount_refunded=100))
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert world.stripe.ending() == {'sub_1'} and 'going_on_with_app' not in world.sub()['metadata']


def test_an_older_payment_without_a_charge_is_no_obstacle(world):
    world.stripe.add('sub_1')
    world.sub()['earlier_invoices'] = [paid(), {**paid(), 'charge': None}]  # the first month was free
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == set()


def test_whoever_was_let_go_on_by_hand_is_not_ended_by_the_return(world, client):
    """The person looked at the list and then asked Support to keep the subscription."""
    world.stripe.add('sub_1')
    world.stripe.add('sub_twice', current_period_end=PERIOD_END + 1)
    reject(world)
    stops.run_due(later())
    _open_list(client)
    world.stripe.modify('sub_1', cancel_at_period_end=False)
    approve(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert world.stripe.ending() == {'sub_twice'} and 'ended_with_app' not in world.sub()['metadata']


def test_a_half_finished_return_gives_the_person_no_second_one(world):
    world.stripe.add('sub_a')
    world.stripe.add('sub_b')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.sub('sub_a').update(cancel_at=None, cancel_at_period_end=False)
    world.sub('sub_a')['metadata']['going_on_with_app'] = '1'
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_b'}


def test_a_second_subscription_does_not_follow_one_that_was_ended_after_the_return(world):
    world.stripe.add('sub_a', current_period_end=PERIOD_END + 1)
    world.stripe.add('sub_b')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_b'}
    world.sub('sub_a')['status'] = 'canceled'  # ended at once by Support
    stops.run_due(later(days=2))
    assert world.stripe.ending() == {'sub_a', 'sub_b'}


@pytest.mark.parametrize('before, stays', [(timedelta(minutes=4), True), (timedelta(minutes=6), False)])
def test_a_visit_just_before_the_stop_counts_as_after_it(world, before, stays):
    """The two times come from different machines."""
    world.stripe.add('sub_1')
    reject(world)
    asked = world.store.order()['requested_at'] - before
    world.store.docs[('users', UID)]['app_subscription_asked_at'] = {'app': asked}
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == ({'sub_1'} if stays else set())


def test_a_half_finished_return_without_an_account_label_is_ended_again(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.sub().update(cancel_at=None, cancel_at_period_end=False)
    world.sub()['metadata'].update(going_on_with_app='1')
    world.sub()['metadata'].pop('uid')
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_a_cancel_request_that_cannot_be_recorded_is_refused(world, client, monkeypatch):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())

    def down(*args):
        raise RuntimeError('Firestore is down')

    monkeypatch.setattr(apps_utils, 'record_app_subscription_ask', down)
    monkeypatch.setattr(stops, 'record_app_subscription_ask', down)
    assert client.delete('/v1/apps/app/subscription').status_code == 500
    assert client.get('/v1/app-subscriptions').status_code == 500


def test_a_record_that_cannot_be_read_takes_nothing_back(world, monkeypatch):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)

    def down(*args):
        raise RuntimeError('Firestore is down')

    monkeypatch.setattr(stops, 'asked_about_app_subscription', down)
    assert stops.run_due(later()) == {'failed': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_a_cancel_request_without_a_user_record_still_works(world, client):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    world.store.docs.pop(('users', UID))
    monkey = pytest.MonkeyPatch()
    monkey.setattr(payment_routes.apps_db, 'get_paid_app_subscription_ids', lambda *a: [])
    _cancel(client)
    monkey.undo()


def test_seeing_the_list_after_everything_ended_is_no_answer(world, client):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    world.sub()['status'] = 'canceled'
    assert client.get('/v1/app-subscriptions').json() == {'subscriptions': []}
    assert world.store.docs[('users', UID)] == {}


def test_looking_at_an_app_that_was_never_away_records_nothing(world, client):
    world.stripe.add('sub_1')
    _open_app_page(client)
    client.get('/v1/app-subscriptions')
    assert world.store.docs[('users', UID)] == {}


def test_nobody_runs_two_subscriptions_after_the_return(world):
    world.store.docs[('users', 'double')] = {}
    world.stripe.add('sub_old')
    world.stripe.add('sub_double_1', uid='double', current_period_end=PERIOD_END + 1)
    world.stripe.add('sub_double_2', uid='double', current_period_end=PERIOD_END + 2)
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.add('sub_new')  # the same person bought again before the pass
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_old', 'sub_double_1'}


def test_a_person_who_ended_one_of_two_gets_none_back(world):
    world.stripe.add('sub_own_cancel', cancel_at=PERIOD_END, cancel_at_period_end=True)
    world.stripe.add('sub_ours')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_own_cancel', 'sub_ours'}


def test_an_earlier_subscription_that_ended_long_ago_is_no_obstacle(world):
    world.stripe.add('sub_years_ago', status='canceled')
    world.stripe.add('sub_ours')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    assert world.sub('sub_ours')['cancel_at'] is None


def test_a_subscription_somebody_else_just_let_go_on_is_left_alone(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    writes = len(world.stripe.writes)

    def went_on():
        world.sub().update(cancel_at=None, cancel_at_period_end=False)
        world.sub()['metadata'].pop('ended_with_app')

    world.stripe.before['retrieve'] = went_on
    assert stops.run_due(later()) == {'recheck': 1}
    assert len(world.stripe.writes) == writes


def test_what_has_ended_stays_ended(world):
    world.stripe.add('sub_failed_payment', status='past_due', invoice='open')
    world.stripe.add('sub_period_over', uid='other payer')
    world.stripe.add('sub_failed_since', uid='creator')
    world.store.docs[('users', 'creator')] = {}
    reject(world)
    stops.run_due(later())
    world.sub('sub_period_over')['status'] = 'canceled'
    world.sub('sub_failed_since')['status'] = 'past_due'
    world.stripe.writes.clear()
    approve(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.writes == []


def test_a_period_that_ends_during_the_return_closes_the_order_cleanly(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.before['modify'] = lambda: world.sub().update(status='canceled')
    assert stops.run_due(later()) == {'recheck': 1}
    assert stops.run_due(later(days=2)) == {'offered_again': 1}
    assert world.sub()['status'] == 'canceled'


def test_a_refused_return_is_retried(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.refuse = {'sub_1'}
    assert stops.run_due(later()) == {'failed': 1}
    world.stripe.refuse = set()
    assert stops.run_due(later(minutes=6)) == {'recheck': 1}
    assert world.stripe.ending() == set()


def test_an_edit_under_review_after_the_return_stops_nobody(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    world.app().update(status='under-review', approved=False)
    assert stops.run_due(later(days=2)) == {'in_review': 1}
    assert world.stripe.ending() == set()


def test_a_second_rejection_covers_those_taken_back_and_the_new_buyers(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    world.stripe.add('sub_after', uid='other payer')
    reject(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1', 'sub_after'}
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == set()


def test_approving_an_app_that_stays_hidden_takes_nothing_back(world):
    world.stripe.add('sub_1')
    reject(world)
    world.app()['private'] = True
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_an_app_that_is_still_away_gets_nothing_back(world):
    reject(world)
    apps_db.order_subscriptions_back('app', world.app())
    world.app().update(approved=True, private=True)
    apps_db.order_subscriptions_back('app', world.app())
    assert world.store.order()['reoffered_at'] is None


@pytest.mark.parametrize(
    'bad',
    [paid(amount_refunded=1), paid(disputed=True), {**paid(), 'charge': None, 'post_payment_credit_notes_amount': 1}],
)
def test_a_refund_on_either_purchase_prevents_both_returns(world, bad):
    world.stripe.add('sub_1')
    world.stripe.add('sub_2', current_period_end=PERIOD_END + 86400)
    reject(world)
    stops.run_due(later())
    world.sub()['earlier_invoices'] = [bad]
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1', 'sub_2'}


@pytest.mark.parametrize('when', ['during_stop', 'same_second', 'two_minutes', 'no_event'])
def test_the_current_stop_needs_an_unambiguous_transition_by_us(world, when):
    world.stripe.add('sub_1')
    if when == 'during_stop':
        world.stripe.before['modify'] = lambda: world.stripe.modify('sub_1', cancel_at_period_end=True)
    reject(world)
    stops.run_due(later())
    if when == 'no_event':
        world.stripe.updates.clear()
    if when in ('same_second', 'two_minutes'):
        at = world.sub()['canceled_at'] + (120 if when == 'two_minutes' else 0)
        world.stripe.modify('sub_1', cancel_at_period_end=False)
        world.stripe.modify('sub_1', cancel_at_period_end=True)
        world.sub()['canceled_at'] = world.stripe.updates[-1]['created'] = at
    approve(world)
    stops.run_due(later())
    assert world.stripe.ending() == {'sub_1'}


def test_cancel_before_worker_cannot_leave_a_draft_renewal_collectible(world, client):
    world.stripe.add('sub_1', invoice='draft')
    world.sub()['latest_invoice'].update(attempted=False, charge=None, payment_intent=None)
    reject(world)
    _cancel(client)
    stops.run_due(later())
    assert world.sub()['status'] == 'canceled'
    assert world.stripe.writes[-1][1]['invoice_now'] is False
    assert world.stripe.writes[-1][1]['prorate'] is False


def test_late_return_after_another_rejection_stays_off(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)

    def reject_again():
        reject(world)
        assert stops.run_due(later()) == {'recheck': 1}

    world.stripe.before['modify'] = reject_again
    assert stops.run_due(later()) == {'replaced': 1}
    assert world.stripe.ending() == {'sub_1'}
    assert stops.run_due(later(minutes=5)) == {'recheck': 1}


@pytest.mark.parametrize(
    'error', [stripe.APIConnectionError('down'), stripe.InvalidRequestError('missing', 'id', http_status=404)]
)
def test_unreadable_second_invoice_check_restores_the_stop_immediately(world, error):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)

    def fail():
        raise error

    def refund():
        world.sub()['latest_invoice'] = paid(amount_refunded=1)
        world.stripe.before['invoices'] = fail

    world.stripe.before['modify'] = refund
    assert stops.run_due(later()) == {'failed': 1}
    assert world.stripe.ending() == {'sub_1'}
