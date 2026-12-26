"""Reopening checkout never changes an existing subscription."""

import copy
import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
import stripe  # noqa: E402

import database.apps as apps_db  # noqa: E402
import utils.app_subscription_stops as stops  # noqa: E402
from tests.unit._app_subscription_world import (
    PERIOD_END,
    approve,
    later,
    paid,
    reject,
    world,
)  # noqa: E402,F401


def test_an_app_back_before_the_first_pass_keeps_original_obligations(world):
    world.stripe.add('sub_1')
    reject(world)
    world.stripe.down = True
    assert stops.run_due(later()) == {'failed': 1}
    approve(world)
    world.stripe.down = False
    stops.run_due(later())
    stops.run_due(later(days=2))
    assert world.stripe.ending() == {'sub_1'}


def test_an_edit_under_review_after_the_return_stops_nobody(world):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    stops.run_due(later())
    world.app().update(status='under-review', approved=False)
    assert stops.run_due(later(days=2)) == {'in_review': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_a_second_rejection_covers_existing_purchases_and_the_new_buyers(world):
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
    assert world.stripe.ending() == {'sub_1', 'sub_after'}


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


@pytest.mark.parametrize('history', [paid(amount_refunded=1), paid(disputed=True)])
@pytest.mark.parametrize('invoice', ['paid', 'draft'])
def test_approval_changes_no_subscription_even_during_checkout_and_portal_cancel(world, monkeypatch, history, invoice):
    world.app()['payment_link_id'] = 'link'
    world.stripe.link('link')
    world.stripe.add('first', invoice=invoice, earlier_invoices=[history])
    world.stripe.add('second')
    reject(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert world.stripe.ending() == {'first', 'second'}
    if invoice == 'draft':
        assert world.sub('first')['status'] == 'canceled'
    world.stripe.writes.clear()
    expected = copy.deepcopy(world.stripe.subs)
    switch = stripe.PaymentLink.modify

    def reopen(*args, **kwargs):
        switch(*args, **kwargs)
        assert world.stripe.on() == {'link'}
        assert world.stripe.subs == expected
        world.stripe.add('new', created=PERIOD_END)
        world.stripe.modify('second', cancel_at_period_end=False)
        world.stripe.modify('second', cancel_at_period_end=True)
        expected.update(copy.deepcopy(world.stripe.subs))

    monkeypatch.setattr(stripe.PaymentLink, 'modify', reopen)
    approve(world)
    assert stops.run_due(later()) == {'recheck': 1}
    assert stops.run_due(later(hours=26)) == {'offered_again': 1}
    assert world.stripe.subs == expected
    assert set(expected) - world.stripe.ending() == {'new'}
    assert world.stripe.writes == [
        ('second', {'cancel_at_period_end': False}),
        ('second', {'cancel_at_period_end': True}),
    ]


def test_rejection_during_link_reopening_disables_checkout_again(world):
    world.app()['payment_link_id'] = 'link'
    world.stripe.link('link')
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    world.stripe.before['modify_link'] = lambda: reject(world)
    assert stops.run_due(later()) == {'replaced': 1}
    assert stops.run_due(later(minutes=5)) == {'recheck': 1}
    assert not world.stripe.on()
    assert world.stripe.ending() == {'sub_1'}


def test_worker_writes_only_stops_after_partial_pass(world, monkeypatch):
    change = world.stripe.modify

    def stop_only(sid, **params):
        assert params.get('cancel_at_period_end') is True or params.get('cancel_at', 0) > 0
        assert params.get('cancel_at_period_end') is not False
        return change(sid, **params)

    monkeypatch.setattr(stripe.Subscription, 'modify', stop_only)
    for sid in ['one', 'two']:
        world.stripe.add(sid)
    world.stripe.refuse.add('two')
    reject(world)
    assert stops.run_due(later()) == {'failed': 1}
    world.stripe.refuse.clear()
    approve(world)
    world.stripe.add('later', created=PERIOD_END)
    stops.run_due(later(minutes=6))
    stops.run_due(later(hours=27))
    assert world.stripe.ending() == {'one', 'two'}
    assert 'next_try_at' not in world.store.order()
