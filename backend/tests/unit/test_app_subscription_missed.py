"""What a pass of the app subscription timer could miss: payment links, late stops and lost answers."""

import os
from datetime import timedelta

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
import stripe  # noqa: E402

import database.app_subscription_stops as stops_db  # noqa: E402
import utils.app_subscription_stops as stops  # noqa: E402
from tests.unit._app_subscription_world import (
    Ref,
    approve,
    later,
    lose_answer,
    reject,
    world,
)  # noqa: E402,F401


def test_a_link_that_cannot_be_switched_off_keeps_no_payer_waiting(world):
    world.stripe.link('link_stuck')
    world.stripe.link('link_fine')
    world.stripe.add('sub_1')
    world.stripe.refuse = {'link_stuck'}
    reject(world)
    assert stops.run_due(later()) == {'failed': 1}  # it is tried again and logged as an error
    assert world.stripe.ending() == {'sub_1'} and world.stripe.on() == {'link_stuck'}
    world.stripe.refuse = set()
    assert stops.run_due(later(minutes=6)) == {'recheck': 1}
    assert world.stripe.on() == set()


def test_links_that_cannot_be_listed_keep_no_payer_waiting(world):
    world.stripe.add('sub_1')
    reject(world)
    world.stripe.before['list_links'] = lambda: (_ for _ in ()).throw(stripe.APIConnectionError('down'))
    assert stops.run_due(later()) == {'failed': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_a_link_that_cannot_be_read_is_tried_again(world):
    world.app()['payment_link_id'] = 'link'
    world.stripe.link('link')
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.before['retrieve_link'] = lambda: (_ for _ in ()).throw(stripe.InvalidRequestError('odd', 'id'))
    assert stops.run_due(later()) == {'failed': 1}
    assert world.stripe.ending() == set() and world.stripe.on() == set()
    assert stops.run_due(later(minutes=6)) == {'recheck': 1}
    assert world.stripe.on() == {'link'}


def test_a_link_stripe_does_not_know_keeps_nobody_from_going_on(world):
    world.app()['payment_link_id'] = 'gone'
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.ending() == set()


@pytest.mark.parametrize('first', [True, False])
def test_a_link_made_while_a_pass_runs_is_switched_off_too(world, first):
    reject(world)
    if not first:
        stops.run_due(later())

    def edit():
        world.stripe.link('link_new')
        stops_db.look_again('app')

    world.stripe.before['prices'] = edit  # the links were read already
    stops.run_due(later(days=0 if first else 2))
    assert world.stripe.on() == {'link_new'}
    stops.run_due(later(days=0 if first else 2))
    assert world.stripe.on() == set()
    assert ('next_try_at' in world.store.order()) is first  # the look a day later still comes


def test_a_link_made_between_two_looks_does_not_wait_a_day(world):
    reject(world)
    stops.run_due(later())
    world.stripe.link('link_new')
    stops_db.look_again('app')
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.on() == set()
    assert stops.run_due(later(hours=24)) == {} and stops.run_due(later(hours=26)) == {'stopped': 1}


def test_a_link_made_long_after_the_last_look_gets_both_looks(world):
    reject(world)
    stops.run_due(later())
    stops.run_due(later(days=2))
    world.store.order()['first_done_at'] -= timedelta(days=9)
    stops_db.look_again('app')
    assert stops.run_due(later()) == {'recheck': 1}


def test_a_note_to_look_again_is_never_lost_to_a_pass_that_ends(world, monkeypatch):
    reject(world)
    real = Ref.update

    def update(self, data, option=None):
        monkeypatch.setattr(Ref, 'update', real)
        assert stops.run_due(later()) == {'recheck': 1}  # its first look ends between the read and the write
        real(self, data, option)

    monkeypatch.setattr(Ref, 'update', update)
    stops_db.look_again('app')
    assert world.store.order()['next_try_at'] < later()


@pytest.mark.parametrize('others', [0, 1])
def test_a_stop_that_lands_after_the_return_is_taken_back_at_once(world, others):
    """The call hangs at Stripe while the app comes back and the pass for the return is already done."""
    world.stripe.add('sub_1')
    if others:
        world.stripe.add('sub_2', uid='other payer')
    reject(world)
    now = later()

    def back():
        approve(world)
        assert stops.run_due(later()) == {'recheck': 1}

    world.stripe.before['modify'] = back
    assert stops.run_due(now) == {'replaced': 1}
    assert world.stripe.ending() == {'sub_1'}
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.ending() == set()


@pytest.mark.parametrize('name', ['modify', 'cancel'])
def test_a_stop_whose_answer_is_lost_is_done_once(world, monkeypatch, name):
    world.stripe.add('sub_1', **({'status': 'past_due', 'invoice': 'open'} if name == 'cancel' else {}))
    reject(world)
    lose_answer(world, monkeypatch, name)
    stops.run_due(later())
    stops.run_due(later(minutes=6))
    stops.run_due(later(days=2))
    assert len(world.stripe.writes) == 1 and world.store.order()['outcome'] == 'stopped'


def test_a_return_whose_answer_is_lost_is_finished(world, monkeypatch):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    lose_answer(world, monkeypatch, 'modify')
    assert stops.run_due(later()) == {'failed': 1}
    assert stops.run_due(later(minutes=6)) == {'recheck': 1}
    marks = world.sub()['metadata']
    assert world.stripe.ending() == set() and 'went_on_with_app' in marks and 'ended_with_app' not in marks
