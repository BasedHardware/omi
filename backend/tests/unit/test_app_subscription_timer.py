"""The timer behind app subscription stops: one process per order, retries and limits on time."""

import asyncio
import copy
import os
from datetime import timedelta

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402
import stripe  # noqa: E402

import database.app_subscription_stops as stops_db  # noqa: E402
import database.apps as apps_db  # noqa: E402
import utils.app_subscription_stops as stops  # noqa: E402
import utils.stripe as stripe_utils  # noqa: E402
from tests.unit._app_subscription_world import (
    Ref,
    approve,
    later,
    reject,
    world,
)  # noqa: E402,F401

# --- one process, retries, time ---


def test_two_processes_at_the_same_moment_do_the_work_once(world, monkeypatch):
    world.stripe.add('sub_1', status='past_due', invoice='open')
    world.stripe.add('sub_2', uid='other payer')
    reject(world)
    real, second = stops_db.due_orders, []

    def both_read_first(now):
        orders = real(now)
        monkeypatch.setattr(stops_db, 'due_orders', lambda _: copy.deepcopy(orders))
        second.append(stops.run_due(now))
        return orders

    monkeypatch.setattr(stops_db, 'due_orders', both_read_first)
    assert stops.run_due(later()) == {}
    assert second == [{'recheck': 1}]
    assert [sub_id for sub_id, _ in world.stripe.writes] == ['sub_1', 'sub_2']
    assert world.store.order()['last_error'] is None


def test_an_order_is_kept_from_the_others_while_it_is_carried_out(world):
    world.stripe.add('sub_1')
    reject(world)
    now, inside = later(), []
    world.stripe.before['prices'] = lambda: inside.append(stops.run_due(now + timedelta(minutes=5)))
    stops.run_due(now)
    assert inside == [{}]


def test_an_order_left_by_a_process_that_died_is_taken_up_again(world):
    world.stripe.add('sub_1')
    reject(world)
    assert stops_db.claim(stops_db.due_orders(later())[0], later())
    assert stops.run_due(later(minutes=9)) == {}
    assert stops.run_due(later(minutes=10)) == {'recheck': 1}


def test_a_newer_decision_stops_the_pass_that_is_running(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_2', uid='other payer')
    reject(world)
    world.stripe.before['modify'] = lambda: approve(world)
    assert stops.run_due(later()) == {'replaced': 1}
    assert world.stripe.ending() == {'sub_1'}  # its call was already on the way
    assert world.store.order()['reoffered_at'] and world.store.order()['next_try_at']
    stops.run_due(later())
    assert world.stripe.ending() == set()


@pytest.mark.parametrize('write', [stops_db.finish, lambda order, fields, now: stops_db.try_again(order, fields)])
def test_a_pass_never_writes_over_a_newer_order(world, monkeypatch, write):
    reject(world)
    running = {**world.store.order(), 'app_id': 'app'}
    approve(world)
    newer = copy.deepcopy(world.store.order())
    write(running, {'next_try_at': later(days=9)}, later())
    assert world.store.order() == newer
    # The same, when the newer order lands between the read and the write.
    running = {**world.store.order(), 'app_id': 'app'}
    real = Ref.update

    def update(self, data, option=None):
        monkeypatch.setattr(Ref, 'update', real)
        approve(world)
        real(self, data, option)

    monkeypatch.setattr(Ref, 'update', update)
    write(running, {'next_try_at': later(days=9)}, later())
    assert world.store.order()['next_try_at'] < later()


def test_a_long_pass_gives_its_thread_back_and_goes_on_later(world, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(stops.time, 'monotonic', lambda: clock[0])
    for number in range(3):
        world.stripe.add(f'sub_{number}')
    world.store.docs[('plugins_data', 'second')] = {**world.app()}
    reject(world)
    apps_db.change_app_approval_status('second', False)
    real = world.stripe.modify

    def slow(sub_id, **params):
        clock[0] += stops.PASS_SECONDS
        return real(sub_id, **params)

    monkeypatch.setattr(stripe.Subscription, 'modify', slow)
    assert stops.run_due(later()) == {'out_of_time': 1}
    assert len(world.stripe.ending()) == 1 and world.store.order()['changes'] == {'stopped': 1}
    assert world.store.order()['attempts'] == 0
    for _ in range(4):
        stops.run_due(later())
    assert len(world.stripe.ending()) == 3 and world.store.order()['changes'] == {'stopped': 3}


def test_a_slow_read_never_keeps_a_pass_from_getting_anywhere(world, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(stops.time, 'monotonic', lambda: clock[0])
    world.stripe.add('sub_1')
    world.stripe.add('sub_2')
    reject(world)
    for ending in (1, 2):
        world.stripe.before['prices'] = lambda: clock.__setitem__(0, clock[0] + 2 * stops.PASS_SECONDS)
        stops.run_due(later())
        assert len(world.stripe.ending()) == ending


def test_many_who_said_no_never_keep_the_others_from_going_on(world, monkeypatch):
    for number in range(9):
        world.store.docs[('users', f'user_{number}')] = {}
        world.stripe.add(f'sub_{number}', uid=f'user_{number}', current_period_end=1900000000 - number)
    reject(world)
    stops.run_due(later())
    approve(world)
    for number in range(8):
        apps_db.record_app_subscription_ask(f'user_{number}', 'app')
    looks: list[int] = []
    monkeypatch.setattr(stops.time, 'monotonic', lambda: looks.append(1) or len(looks) * stops.PASS_SECONDS / 4)
    assert stops.run_due(later()) == {'out_of_time': 1}
    assert world.store.order()['left_stopped'] == ['sub_0', 'sub_1', 'sub_2']
    assert [stops.run_due(later()) for _ in range(2)] == [{'out_of_time': 1}, {'recheck': 1}]
    assert world.stripe.ending() == {f'sub_{number}' for number in range(8)}
    assert world.store.order()['changes'] == {'went_on': 1, 'left_stopped': 8}
    assert world.store.order()['left_stopped'] == []  # the second look meets everybody again


def test_whoever_stays_stopped_is_remembered_when_another_one_fails(world):
    world.store.docs[('users', 'other payer')] = {}
    world.stripe.add('sub_1')
    world.stripe.add('sub_2', uid='other payer')
    reject(world)
    stops.run_due(later())
    approve(world)
    apps_db.record_app_subscription_ask('payer', 'app')
    world.stripe.refuse = {'sub_2'}
    assert stops.run_due(later()) == {'failed': 1}
    assert world.store.order()['left_stopped'] == ['sub_1']
    world.stripe.refuse = set()
    stops.run_due(later(minutes=6))
    assert world.store.order()['changes'] == {'went_on': 1, 'left_stopped': 1}


def test_stripe_down_is_retried_with_growing_pauses_and_visible(world, monkeypatch, caplog):
    counted = []
    monkeypatch.setattr(stops, 'record_fallback', lambda **fields: counted.append(fields['component']))
    world.stripe.add('sub_1')
    reject(world)
    world.stripe.down = True
    now, pauses = later(), []
    for _ in range(9):
        assert stops.run_due(now) == {'failed': 1}
        pauses.append((world.store.order()['next_try_at'] - now) / timedelta(minutes=1))
        assert stops.run_due(now) == {}  # not before the pause is over
        now = world.store.order()['next_try_at']
    assert pauses == [5, 10, 20, 40, 80, 160, 320, 360, 360]
    assert world.store.order()['last_error'] == 'APIConnectionError'
    assert any(r.levelname == 'ERROR' and 'app subscription stop failed' in r.message for r in caplog.records)
    assert counted == ['app_subscription_stop'] * 9
    world.stripe.down = False
    assert stops.run_due(now) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}
    assert world.store.order()['last_error'] is None and world.store.order()['attempts'] == 0


def test_a_missing_stripe_key_is_an_error_not_a_quiet_pass(world, monkeypatch, caplog):
    monkeypatch.setattr(stripe_utils.stripe, 'api_key', None)
    assert stops.run_due(later()) == {}  # nothing is due: nothing to complain about
    reject(world)
    assert stops.run_due(later()) == {'failed': 1}
    assert world.store.order()['last_error'] == 'AuthenticationError'
    assert any(r.levelname == 'ERROR' for r in caplog.records)


def test_one_refused_subscription_keeps_the_order_open_and_the_others_end(world):
    world.stripe.add('sub_1')
    world.stripe.add('sub_2')
    world.stripe.refuse = {'sub_1'}
    reject(world)
    assert stops.run_due(later(days=2)) == {'failed': 1}
    assert world.stripe.ending() == {'sub_2'} and world.store.order()['changes'] == {'stopped': 1}
    world.stripe.refuse = set()
    assert stops.run_due(later(days=3)) == {'recheck': 1}
    assert world.stripe.ending() == {'sub_1', 'sub_2'} and world.store.order()['changes'] == {'stopped': 2}


@pytest.mark.parametrize('status', ['active', 'past_due'])
def test_an_answer_that_does_not_confirm_the_end_counts_as_failed(world, monkeypatch, status):
    world.stripe.add('sub_1', status=status, invoice='open')
    reject(world)
    unchanged = copy.deepcopy(world.sub())
    monkeypatch.setattr(stripe.Subscription, 'modify', lambda *a, **k: unchanged)
    monkeypatch.setattr(stripe.Subscription, 'cancel', lambda *a, **k: unchanged)
    assert stops.run_due(later()) == {'failed': 1}


def test_an_answer_that_does_not_confirm_the_return_counts_as_failed(world, monkeypatch):
    world.stripe.add('sub_1')
    reject(world)
    stops.run_due(later())
    approve(world)
    unchanged = copy.deepcopy(world.sub())
    monkeypatch.setattr(stripe.Subscription, 'modify', lambda *a, **k: unchanged)
    assert stops.run_due(later()) == {'failed': 1}


def test_a_failure_that_cannot_be_recorded_does_not_hold_up_the_other_apps(world, monkeypatch):
    world.store.docs[('plugins_data', 'second')] = {**world.app(), 'payment_product_id': None, 'payment_link_id': 'l'}
    world.stripe.add('sub_1', app_id='second')
    reject(world)
    apps_db.change_app_approval_status('second', False)
    world.stripe.before['prices'] = lambda: (_ for _ in ()).throw(RuntimeError('odd'))
    real = stops_db.try_again
    monkeypatch.setattr(
        stops_db,
        'try_again',
        lambda order, fields: (
            (_ for _ in ()).throw(RuntimeError()) if order['app_id'] == 'app' else real(order, fields)
        ),
    )
    assert stops.run_due(later()) == {'failed': 1, 'recheck': 1}
    assert world.stripe.ending() == {'sub_1'}


def test_the_timer_outlives_a_failed_pass(monkeypatch):
    passes = []

    async def run_blocking(executor, work, now):
        assert work is stops.run_due
        passes.append(now)
        if len(passes) == 3:
            raise asyncio.CancelledError
        raise RuntimeError('no thread')

    monkeypatch.setattr(stops, 'run_blocking', run_blocking)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(stops.run_forever(0))
    assert len(passes) == 3


def test_one_slow_failure_does_not_starve_another_payer(world, monkeypatch):
    clock = [0]
    monkeypatch.setattr(stops.time, 'monotonic', lambda: clock[0])
    world.stripe.add('sub_1')
    world.stripe.add('sub_2', uid='other payer')
    reject(world)

    def slow():
        clock[0] += stops.PASS_SECONDS + 1
        raise stripe.APIConnectionError('timeout')

    for minute in (0, 6):
        world.stripe.before['retrieve'] = slow if not minute else lambda: None
        if minute:
            world.stripe.refuse.add('sub_1')
        assert stops.run_due(later(minutes=minute)) == {'failed': 1}
    assert world.store.order()['attempts'] == 2
    assert 'sub_2' in world.stripe.ending()
