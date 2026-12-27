"""The automatic move to monthly as Stripe's ``invoice.payment_failed`` events drive it
(utils/auto_monthly_runner.py), and the pushes the notifications job sends at 10:00 local
(utils/other/auto_monthly_pushes.py).

Real rules, store (fakeredis) and runner; Stripe, the flag rule, the account and the push transport
are the fakes of tests/unit/fixtures/auto_monthly_world.py.
"""

from __future__ import annotations

import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import asyncio  # noqa: E402
import gzip  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

import pytest  # noqa: E402
import requests  # noqa: E402
import stripe  # noqa: E402

import database.auto_monthly as store  # noqa: E402
import database.trial_decline_deferred_push as owner_states  # noqa: E402
import utils.auto_monthly as am  # noqa: E402
import utils.auto_monthly_push as push  # noqa: E402
import utils.auto_monthly_runner as runner  # noqa: E402
import utils.monthly_switch as ms  # noqa: E402
import utils.other.auto_monthly_pushes as job  # noqa: E402
from utils import notification_dispatch, omi_flags, product_telemetry  # noqa: E402
from tests.unit.fixtures.auto_monthly_world import (  # noqa: E402
    DAY,
    HOUR,
    NOW,
    PRO_MONTHLY,
    UID,
    World,
    subscription,
    trial_subscription,
)

NIGHT = NOW + 12 * HOUR  # midnight in Los Angeles
NOTICE = {
    'title': 'Your yearly payment did not go through',
    'body': (
        'Your yearly payment of US$269.91 did not go through. On or after Dec 12 we will move you to the '
        'monthly plan at US$29.99 a month so you keep Omi Pro. To update your card and stay yearly, or to '
        'cancel, open Omi and tap Update, or write to help@omi.me.'
    ),
}
MOVED = {
    'title': 'You are now on the monthly plan',
    'body': (
        'US$29.99 was charged today and it renews monthly. Cancel in Settings > Plan & Usage. '
        'For a refund, write to help@omi.me.'
    ),
}


@pytest.fixture
def world(monkeypatch):
    world = World(monkeypatch)
    world.users = {UID: {'subscription': {'plan': 'basic'}, 'time_zone': 'America/Los_Angeles'}}

    async def run_blocking(_executor, fn, *args):
        return fn(*args)

    monkeypatch.setattr(job, 'run_blocking', run_blocking)
    monkeypatch.setattr(job.notification_db, 'get_silent_device_user', lambda uid: world.users.get(uid))
    return world


def _fail(world, attempts, at, **kwargs):
    return runner.handle_payment_failed(world.fail_attempt(attempts, at=at, **kwargs), now=at)


def _sent(world):
    return [{'title': intent.title, 'body': intent.body} for intent in world.pushes]


def _run_job(world, at):
    return asyncio.run(job.run_auto_monthly_pushes(datetime.fromtimestamp(at, tz=timezone.utc)))


def _noticed(world, at=NOW):
    """Attempt 4 failed at ``at`` and one device accepted the notice."""
    assert _fail(world, 4, at) == 'notice_sent'
    world.calls.clear()


# --- nobody enrolled: nothing happens -----------------------------------------------------------


@pytest.mark.parametrize('rule', ['absent', 'inactive'])
def test_without_an_active_rule_nothing_is_read_or_written(world, rule):
    if rule == 'absent':
        world.rule = None
    else:
        world.rule_active = False
    for attempts in range(1, 9):
        assert _fail(world, attempts, NOW + attempts * DAY) == 'no_rule'
    assert world.calls == [] and world.pushes == [] and world.events == []
    assert world.redis.dbsize() == 0 and world.paywall_reads == 0


def test_a_rule_that_does_not_enroll_this_account_changes_nothing(world):
    world.rule = omi_flags.Resolved(False)  # 0 %, or this uid outside the rollout
    for attempts in range(1, 9):
        assert _fail(world, attempts, NOW + attempts * DAY) == 'not_enrolled'
    assert world.writes() == [] and world.pushes == [] and world.redis.dbsize() == 0


def test_control_gets_exactly_todays_behaviour(monkeypatch):
    world = World(monkeypatch, arm=am.CONTROL)
    for attempts in range(1, 9):
        assert _fail(world, attempts, NOW + attempts * DAY) == am.CONTROL
    assert world.writes() == [] and world.pushes == [] and world.events == []
    assert world.redis.dbsize() == 0


@pytest.mark.parametrize(
    'event_over, expected',
    [({'billing_reason': 'subscription_create'}, 'not_a_renewal'), ({'subscription': None}, 'not_a_renewal')],
)
def test_other_invoices_are_ignored_without_a_stripe_call(world, event_over, expected):
    event = dict(world.fail_attempt(5), **event_over)
    assert runner.handle_payment_failed(event, now=NOW) == expected
    assert world.calls == []


def test_an_app_subscription_or_another_accounts_subscription_is_ignored(world):
    world.sub = subscription(metadata={'uid': UID, 'app_id': 'app_1'})
    assert _fail(world, 5, NOW) == 'not_a_plan'
    world.sub = subscription()
    world.stored_subscription_id = 'sub_other'
    assert _fail(world, 5, NOW) == 'not_the_stored_subscription'
    assert world.writes() == [] and world.pushes == []


# --- the arm, day by day ------------------------------------------------------------------------


def test_notice_after_attempt_four_then_the_move_after_attempt_five(world):
    for attempts in (1, 2, 3):
        assert _fail(world, attempts, NOW - (4 - attempts) * DAY) == 'too_early'
    assert world.pushes == [] and world.record() == {}

    assert _fail(world, 4, NOW) == 'notice_sent'
    assert _sent(world) == [NOTICE]
    intent = world.pushes[0]
    assert intent.kind == notification_dispatch.NotificationKind.PAYMENT_RECOVERY
    assert intent.source == 'stripe_auto_monthly_notice'
    assert dict(intent.data) == {'type': 'payment_issue', 'navigate_to': '/conversations'}
    record = world.record()
    assert record['notice_at'] == str(NOW) and record['not_before'] == str(NOW + 2 * DAY)
    assert world.writes() == []

    assert _fail(world, 5, NOW + 3 * DAY) == am.PAID
    assert world.writes() == ['pause', 'charge_monthly', 'void']
    assert _sent(world) == [NOTICE, MOVED]
    assert world.pushes[1].source == 'stripe_auto_monthly_moved'
    assert [event['event'] for event in world.events] == [
        'Subscription Auto Monthly Notice Sent',
        'Subscription Auto Monthly Paid',
    ]
    assert all(event['experiment'] == am.KEY for event in world.events)
    assert world.sub['status'] == 'active' and world.sub['items']['data'][0]['price']['id'] == PRO_MONTHLY
    assert world.invoices['in_yearly']['status'] == 'void'


def test_a_declined_first_charge_after_a_trial_moves_the_same_way(world):
    world.sub = trial_subscription()
    _noticed(world)
    assert _fail(world, 5, NOW + 3 * DAY) == am.PAID


def test_the_trial_end_is_judged_by_the_handlers_clock_not_the_wall_clock(world):
    """A Stripe test clock runs ahead of this machine: only the time the handler was given decides."""
    ahead = int(time.time()) + 30 * DAY
    world.sub = subscription(
        trial_start=ahead - 5 * DAY,
        trial_end=ahead - 2 * DAY,
        start_date=ahead - 5 * DAY,
        current_period_start=ahead - 2 * DAY,
    )
    assert _fail(world, 4, ahead - 3 * DAY) == 'trial'
    assert _fail(world, 4, ahead) in ('notice_sent', 'notice_deferred')


def test_an_attempt_inside_the_48_hours_waits_for_the_next_one(world):
    _noticed(world)
    assert _fail(world, 5, NOW + 2 * DAY - 60) == 'notice_too_recent'
    assert world.writes() == []
    assert _fail(world, 6, NOW + 4 * DAY) == am.PAID


def test_a_late_notice_still_gives_48_hours(world):
    # Attempts 1 to 5 failed before the rule existed; the first event the rule sees is attempt 6.
    assert _fail(world, 6, NOW) == 'notice_sent'
    assert _fail(world, 7, NOW + DAY) == 'notice_too_recent'
    assert _fail(world, 8, NOW + 3 * DAY) == am.PAID


def test_the_customers_own_failed_try_never_triggers_the_move(world):
    _noticed(world)
    # Three days later the customer retries the same card by hand: Stripe's count stays at 4.
    assert _fail(world, 4, NOW + 3 * DAY) == 'not_an_automatic_attempt'
    assert _fail(world, 5, NOW + 3 * DAY) == am.PAID
    # A repeated delivery of the same event does nothing more.
    world.calls.clear()
    assert runner.handle_payment_failed(dict(world.invoices['in_yearly'], status='open'), now=NOW + 3 * DAY) in (
        'no_payment_issue',
        'status',
    )
    assert world.writes() == []


def test_no_device_no_notice_no_move(world):
    world.devices = 0
    assert _fail(world, 4, NOW) == 'notice_no_device'
    for attempts, day in ((5, 3), (6, 6), (7, 9)):
        assert _fail(world, attempts, NOW + day * DAY) == 'no_notice'
    assert world.writes() == [] and len(world.pushes) == 1
    skipped = [event for event in world.events if event['event'] == 'Subscription Auto Monthly Skipped']
    assert [event['reason'] for event in skipped] == ['no_notice']  # counted once


def test_a_hard_decline_ends_the_move_for_this_invoice(world):
    _noticed(world)
    assert _fail(world, 5, NOW + 3 * DAY, error={'code': 'card_declined', 'decline_code': 'stolen_card'}) == (
        'skipped:hard_decline'
    )
    assert world.record()['cancelled'] == 'hard_decline'
    assert _fail(world, 6, NOW + 6 * DAY) == 'cancelled'  # a later soft decline does not revive it
    assert world.writes() == [] and _sent(world) == [NOTICE]


def test_a_changed_card_ends_the_move(world):
    _noticed(world)
    world.sub = subscription(default_payment_method='pm_new_card')
    assert _fail(world, 5, NOW + 3 * DAY) == 'skipped:card_changed'
    assert world.writes() == [] and world.record()['cancelled'] == 'card_changed'


def test_a_declined_monthly_charge_restores_collection_and_is_never_repeated(world):
    _noticed(world)
    world.decline = 'insufficient_funds'
    assert _fail(world, 5, NOW + 3 * DAY) == am.DECLINED
    assert world.writes() == ['pause', 'charge_monthly', 'resume']
    assert world.invoices['in_yearly']['auto_advance'] is True and world.sub['status'] == 'past_due'
    assert _sent(world) == [NOTICE]  # no second push
    assert world.events[-1] == {
        'event': 'Subscription Auto Monthly Declined',
        'experiment': am.KEY,
        'decline_class': am.FUNDS,
    }

    world.decline = None
    world.calls.clear()
    for attempts, day in ((6, 6), (7, 9), (8, 12)):
        assert _fail(world, attempts, NOW + day * DAY) == 'already_attempted'
    assert world.writes() == []


@pytest.mark.parametrize(
    'change, expected',
    [
        ({'cancel_at_period_end': True}, 'no_payment_issue'),
        ({'status': 'active'}, 'no_payment_issue'),
        ({'status': 'canceled'}, 'no_payment_issue'),
        ({'schedule': 'sub_sched_1'}, 'scheduled_change'),
    ],
)
def test_a_cancel_or_a_payment_since_the_notice_stops_the_move(world, change, expected):
    _noticed(world)
    world.sub = subscription(**change)
    assert _fail(world, 5, NOW + 3 * DAY) == expected
    assert world.writes() == []


def test_a_paid_yearly_invoice_is_left_alone(world):
    _noticed(world)
    world.invoices['in_yearly']['status'] = 'paid'
    assert _fail(world, 5, NOW + 3 * DAY) == 'no_payment_issue'
    assert world.writes() == []


def test_a_switch_already_running_for_the_user_wins(world):
    _noticed(world)
    assert ms.try_acquire_lock(UID, 'the-tap')
    assert _fail(world, 5, NOW + 3 * DAY) == 'busy'
    assert world.writes() == []
    ms.release_lock(UID, 'the-tap')
    assert _fail(world, 6, NOW + 6 * DAY) == am.PAID


def test_the_lock_is_released_after_every_outcome(world):
    _noticed(world)
    world.decline = 'do_not_honor'
    _fail(world, 5, NOW + 3 * DAY)
    assert ms.try_acquire_lock(UID, 'next')


def test_the_safety_stop_blocks_the_charge(world):
    _noticed(world)
    for n in range(10):
        world.invoices[f'in_m{n}'] = {'id': f'in_m{n}', 'charge': {'id': f'ch_{n}', 'refunded': n < 2}}
        store.record_moved(f'user-{n}', f'sub_{n}', f'in_m{n}', NOW)
    world.monkeypatch.setattr(am, '_deactivate_rule', lambda reason: None)
    assert _fail(world, 5, NOW + 3 * DAY) == 'stopped'
    assert world.writes() == []
    assert _fail(world, 6, NOW + 6 * DAY) == 'stopped'


def test_the_safety_check_reads_stripe_before_the_users_lock_is_taken(world):
    """Up to 200 invoice reads must not eat the 120-second lock that keeps a tap and the server apart."""
    _noticed(world)
    store.record_moved('user-0', 'sub_0', 'in_m0', NOW)
    world.invoices['in_m0'] = {'id': 'in_m0', 'charge': {'id': 'ch_0', 'refunded': False}}
    held = []
    real = am.safety_counts

    def counts(invoice_ids):
        held.append(world.redis.exists(ms.lock_key(UID)))
        return real(invoice_ids)

    world.monkeypatch.setattr(am, 'safety_counts', counts)
    assert _fail(world, 5, NOW + 3 * DAY) == 'paid'
    assert held == [0]


def test_no_safety_read_while_the_notice_is_younger_than_48_hours(world):
    _noticed(world)
    world.monkeypatch.setattr(am, 'safety_counts', lambda ids: pytest.fail('no read'))
    assert _fail(world, 5, NOW + DAY) == 'notice_too_recent'


def test_the_handler_never_raises(world):
    world.read_error = stripe.error.APIConnectionError('down')
    assert _fail(world, 5, NOW) == 'error'
    assert world.writes() == []


def test_an_interrupted_attempt_is_finished_by_a_later_event(world):
    _noticed(world)
    world.fail_attempt(5)
    # The process died between the pause and the charge.
    assert store.start_attempt(UID, 'sub_1', 'in_yearly', NOW + 3 * DAY)
    world._modify_invoice('in_yearly', auto_advance=False, metadata={am.ATTEMPT_KEY: '1'})
    world.calls.clear()

    # Any later failed payment, of any account, picks it up once it is ten minutes old.
    other = dict(world.fail_attempt(5), id='in_other', subscription='sub_other', billing_reason='manual')
    runner.handle_payment_failed(other, now=NOW + 3 * DAY + 60)
    assert world.writes() == []
    runner.handle_payment_failed(other, now=NOW + 3 * DAY + 700)
    assert world.writes() == ['resume']
    assert world.invoices['in_yearly']['auto_advance'] is True
    assert world.record()['outcome'] == 'interrupted'


# --- open attempts are finished whatever the rule says ------------------------------------------


def _died_mid_move(world, landed=False, started=NOW + 3 * DAY):
    """Attempt 5 failed, the move paused the yearly invoice, and the process died before an outcome."""
    _noticed(world)
    world.fail_attempt(5, at=started)
    store.note(UID, 'in_yearly', seen_attempts='5')
    assert store.start_attempt(UID, 'sub_1', 'in_yearly', started)
    world._modify_invoice('in_yearly', auto_advance=False, metadata={am.ATTEMPT_KEY: str(started)})
    if landed:
        world._land({'metadata': {ms.SUPERSEDED_INVOICE_KEY: 'in_yearly', am.AUTO_KEY: '1'}})
    world.calls.clear()
    world.pushes.clear()
    world.events.clear()


@pytest.mark.parametrize('switched_off', ['inactive', 'absent', 'safety_stop'])
def test_a_paused_invoice_is_resumed_after_the_test_is_switched_off(world, switched_off):
    _died_mid_move(world)
    if switched_off == 'inactive':
        world.rule_active = False
    elif switched_off == 'absent':
        world.rule = None
    else:
        store.stop('refunds_disputes 2/40', NOW)

    # No Stripe event arrives for this account again: only the backend's timer runs.
    assert runner.reconcile_interrupted(NOW + 3 * DAY + 60) == {}  # younger than ten minutes
    assert runner.reconcile_interrupted(NOW + 3 * DAY + 700) == {am.INTERRUPTED: 1}

    assert world.writes() == ['resume']
    assert world.invoices['in_yearly']['auto_advance'] is True
    assert store.unfinished_attempts(NOW + 30 * DAY) == []
    assert not world.redis.exists(ms.lock_key(UID))


def test_a_move_that_landed_before_the_crash_is_finished_and_announced_once(world):
    _died_mid_move(world, landed=True)
    world.rule_active = False

    assert runner.reconcile_interrupted(NOW + 3 * DAY + 700) == {am.PAID: 1}

    assert world.writes() == ['void'] and world.invoices['in_yearly']['status'] == 'void'
    assert world.stored_plans == [(UID, PRO_MONTHLY, 'active')]
    assert store.moved_charges(10) == ['in_monthly']
    assert _sent(world) == [MOVED]
    assert world.events == [{'event': push.MOVE_PAID_EVENT, 'experiment': am.KEY, 'attempt': 5}]
    assert am.monthly_move(UID).amount == 2999  # the app's confirmation, rule off or not
    # A second pass, or the handler seeing the same move, tells nobody twice.
    assert runner.reconcile_interrupted(NOW + 3 * DAY + 1400) == {}
    runner._after_paid(UID, 'in_yearly', world.sub, NOW + 3 * DAY + 1400)
    assert len(world.pushes) == 1 and len(world.events) == 1


def test_a_move_finished_at_night_is_confirmed_at_ten(world):
    _died_mid_move(world, landed=True, started=NIGHT + 3 * DAY - 700)
    assert runner.reconcile_interrupted(NIGHT + 3 * DAY) == {am.PAID: 1}
    assert world.pushes == []
    assert _run_job(world, NIGHT + 3 * DAY + 10 * HOUR)['moved_sent'] == 1


def test_one_account_that_cannot_be_reconciled_does_not_stop_the_others(world):
    _died_mid_move(world)
    store.plan_notice('user-2', 'in_two', {'created': str(NOW), 'plan': 'Omi Pro'})
    assert store.start_attempt('user-2', 'sub_2', 'in_two', NOW + 3 * DAY + 1)
    seen = []

    def reconcile(attempt, now):
        seen.append(attempt.uid)
        if attempt.uid == UID:
            raise stripe.error.APIConnectionError('down')
        return am.INTERRUPTED, None

    world.monkeypatch.setattr(am, 'reconcile', reconcile)
    assert runner.reconcile_interrupted(NOW + 4 * DAY) == {'error': 1, am.INTERRUPTED: 1}
    assert seen == [UID, 'user-2']
    assert [a.uid for a in store.unfinished_attempts(NOW + 30 * DAY)] == [UID, 'user-2']  # the fake closed neither


def test_reconciliation_waits_for_a_switch_that_holds_the_users_lock(world):
    _died_mid_move(world)
    assert ms.try_acquire_lock(UID, 'the-tap')
    assert runner.reconcile_interrupted(NOW + 4 * DAY) == {'busy': 1}
    assert world.writes() == [] and world.calls == []
    ms.release_lock(UID, 'the-tap')
    assert runner.reconcile_interrupted(NOW + 4 * DAY) == {am.INTERRUPTED: 1}


def test_the_backend_timer_runs_reconciliation_without_a_rule_or_an_event(world):
    _died_mid_move(world, started=1_000)  # long ago by the wall clock the timer uses
    world.rule = None
    ran = []

    async def run_blocking(_executor, fn, *args):
        ran.append(fn(*args))
        raise asyncio.CancelledError  # one tick is enough

    world.monkeypatch.setattr(runner, 'run_blocking', run_blocking)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(runner.reconcile_forever(0))
    assert ran == [{am.INTERRUPTED: 1}]
    assert world.invoices['in_yearly']['auto_advance'] is True


def test_the_backend_starts_the_timer():
    backend = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(backend, 'main.py')) as source:
        assert "start_background_task(auto_monthly_runner.reconcile_forever(), name='auto_monthly_reconcile')" in (
            source.read()
        )


def test_an_answer_that_never_came_is_neither_a_skip_nor_a_decline(world):
    _noticed(world)
    world.modify_error = stripe.error.APIConnectionError('timeout')
    assert _fail(world, 5, NOW + 3 * DAY) == 'unconfirmed:unknown'
    assert world.events == [{'event': push.NOTICE_SENT_EVENT, 'experiment': am.KEY, 'deferred': False}]
    assert world.invoices['in_yearly']['auto_advance'] is False
    # Ten minutes later Stripe still shows no move: collection goes back and the attempt is closed.
    world.modify_error = None
    assert runner.reconcile_interrupted(NOW + 3 * DAY + 700) == {am.INTERRUPTED: 1}
    assert world.invoices['in_yearly']['auto_advance'] is True


def test_the_plan_is_stored_right_after_the_automatic_charge(world):
    _noticed(world)
    assert _fail(world, 5, NOW + 3 * DAY) == am.PAID
    assert world.stored_plans == [(UID, PRO_MONTHLY, 'active')]


def test_a_plan_record_that_cannot_be_written_is_left_to_the_webhook(world):
    _noticed(world)
    world.store_error = ConnectionError('firestore down')
    assert _fail(world, 5, NOW + 3 * DAY) == am.PAID
    assert _sent(world)[-1] == MOVED  # the owner is still told


def test_a_tap_in_flight_holds_the_invoice_and_the_move_waits_for_the_next_attempt(world):
    _noticed(world)
    world.invoices['in_yearly']['auto_advance'] = False  # the one-tap switch paused it for its charge
    assert _fail(world, 5, NOW + 3 * DAY) == 'collection_paused'
    assert world.writes() == [] and 'started' not in world.record()
    world.invoices['in_yearly']['auto_advance'] = True  # the tap was declined and put collection back
    assert _fail(world, 6, NOW + 5 * DAY) == am.PAID


def test_a_late_event_close_to_stripes_next_attempt_moves_nothing(world):
    _noticed(world)
    event = world.fail_attempt(5, at=NOW + 3 * DAY)
    # Delivered 44 hours late: Stripe's own next attempt is four hours away.
    assert runner.handle_payment_failed(event, now=NOW + 3 * DAY + 44 * HOUR) == 'retry_too_close'
    assert world.writes() == [] and 'started' not in world.record()
    assert _fail(world, 6, NOW + 5 * DAY) == am.PAID


# --- Stripe dates its next attempt seconds after the event ----------------------------------------


@pytest.fixture
def follow(world, monkeypatch):
    """Runs the webhook's entry for attempt ``attempts``; Stripe dates its next one ``dated_after`` seconds later."""

    def run(attempts, at, *, dated_after, closes=False):
        clock = [at]
        event = world.fail_attempt(attempts, at=at)
        planned = world.invoices['in_yearly']['next_payment_attempt']
        world.invoices['in_yearly']['next_payment_attempt'] = None

        async def run_blocking(_executor, fn, *args, **kwargs):
            return fn(*args, **kwargs, now=clock[0])

        async def sleep(seconds):
            clock[0] += seconds
            if dated_after is not None and clock[0] - at >= dated_after:
                if closes:  # the last attempt: Stripe stops collecting and cancels
                    world.invoices['in_yearly']['auto_advance'] = False
                    world.sub['status'] = 'canceled'
                else:
                    world.invoices['in_yearly']['next_payment_attempt'] = planned

        monkeypatch.setattr(runner, 'run_blocking', run_blocking)
        monkeypatch.setattr(runner.asyncio, 'sleep', sleep)
        outcome = asyncio.run(runner.follow_payment_failed(dict(event, next_payment_attempt=None)))
        return outcome, clock[0] - at

    return run


def test_the_notice_and_the_move_wait_for_stripe_to_date_its_next_attempt(world, follow):
    """Live order, Dec 14-24 2026: the event and the invoice carry no next attempt for about 7 seconds."""
    assert follow(4, NOW, dated_after=7) == ('notice_sent', 10)
    assert _sent(world) == [NOTICE] and world.writes() == []
    assert follow(5, NOW + 3 * DAY, dated_after=13) == (am.PAID, 30)
    assert world.writes() == ['pause', 'charge_monthly', 'void']
    assert _sent(world) == [NOTICE, MOVED]


def test_an_undated_ask_sends_and_charges_nothing(world):
    _noticed(world)
    before = world.record()
    event = world.fail_attempt(5, at=NOW + 3 * DAY)
    planned = world.invoices['in_yearly']['next_payment_attempt']
    world.invoices['in_yearly']['next_payment_attempt'] = None
    wait = runner.Wait()
    assert runner.handle_payment_failed(event, now=NOW + 3 * DAY, wait=wait) == runner.UNDATED
    assert world.record() == {**before, 'seen_attempts': '5'}  # the attempt is taken, nothing else changed
    assert world.writes() == [] and world.events[1:] == []
    world.invoices['in_yearly']['next_payment_attempt'] = planned
    # A repeated delivery of the event cannot take the attempt again; the wait that took it goes on.
    assert runner.handle_payment_failed(event, now=NOW + 3 * DAY, wait=runner.Wait()) == 'not_an_automatic_attempt'
    assert world.writes() == []
    assert runner.handle_payment_failed(event, now=NOW + 3 * DAY, wait=wait) == am.PAID


def test_the_customers_own_try_during_the_wait_is_never_followed_by_the_move(world):
    _noticed(world)
    at = NOW + 3 * DAY
    event = world.fail_attempt(5, at=at)
    planned = world.invoices['in_yearly']['next_payment_attempt']
    world.invoices['in_yearly']['next_payment_attempt'] = None
    wait = runner.Wait()
    assert runner.handle_payment_failed(event, now=at, wait=wait) == runner.UNDATED
    world.invoices['in_yearly']['next_payment_attempt'] = planned
    own_try = world.customer_try_fails()
    assert runner.handle_payment_failed(own_try, now=at + 9, wait=runner.Wait()) == 'not_an_automatic_attempt'
    assert runner.handle_payment_failed(event, now=at + 10, wait=wait) == runner.OVERTAKEN
    assert world.writes() == [] and 'started' not in world.record()
    # Stripe's own next attempt still leads to the move.
    assert _fail(world, 6, NOW + 5 * DAY) == am.PAID


def test_a_customer_try_between_the_ask_and_the_lock_stops_the_move(world, monkeypatch):
    _noticed(world)
    at = NOW + 3 * DAY
    event = world.fail_attempt(5, at=at)
    wait = runner.Wait(attempt=5, charge='ch_attempt_5')
    take_lock = ms.try_acquire_lock
    monkeypatch.setattr(ms, 'try_acquire_lock', lambda uid, token: world.customer_try_fails() and take_lock(uid, token))
    assert runner.handle_payment_failed(event, now=at, wait=wait) == runner.OVERTAKEN
    assert world.writes() == []


def test_stripes_last_attempt_moves_nothing(world, follow):
    _noticed(world)
    outcome, waited = follow(9, NOW + 3 * DAY, dated_after=7, closes=True)
    assert outcome != am.PAID and waited == 10
    assert world.writes() == [] and 'started' not in world.record()


def test_a_date_that_never_comes_is_given_up_without_a_charge(world, follow):
    _noticed(world)
    assert follow(5, NOW + 3 * DAY, dated_after=None) == ('retry_too_close', sum(runner.RETRY_DATE_WAITS_SECONDS))
    assert world.writes() == [] and 'started' not in world.record()


def test_control_is_not_asked_twice(world, follow):
    world.paywall_tests[am.STORED_FIELD] = {'arm': am.CONTROL}
    assert follow(5, NOW, dated_after=7) == (am.CONTROL, 0)
    assert world.pushes == [] and world.record() == {}


# --- night: the pushes wait for 10:00 -----------------------------------------------------------


def test_a_notice_due_at_night_is_sent_at_ten_and_the_48_hours_count_from_then(world):
    assert _fail(world, 4, NIGHT) == 'notice_deferred'
    assert world.pushes == [] and 'notice_at' not in world.record()
    assert _run_job(world, NIGHT + 5 * HOUR)['not_send_hour'] == 1  # 05:00
    ten = NIGHT + 10 * HOUR
    assert _run_job(world, ten)['notice_sent'] == 1
    assert _sent(world) == [dict(NOTICE, body=NOTICE['body'].replace('Dec 12', 'Dec 13'))]
    assert world.record()['not_before'] == str(ten + 2 * DAY)
    assert _run_job(world, ten + 60) is None  # nothing waits any more

    assert _fail(world, 5, ten + 2 * DAY - HOUR) == 'notice_too_recent'
    assert _fail(world, 6, ten + 3 * DAY) == am.PAID


def test_an_attempt_before_the_deferred_notice_went_out_moves_nothing(world):
    assert _fail(world, 4, NIGHT) == 'notice_deferred'
    assert _fail(world, 5, NIGHT + HOUR) == 'no_notice'
    assert world.writes() == [] and world.events == []


@pytest.mark.parametrize(
    'change, reason',
    [
        (lambda world: world.users.update({UID: {'subscription': {'plan': 'unlimited_v2'}, 'time_zone': 'UTC'}}), None),
        (lambda world: owner_states.record_owner_state(UID, NIGHT + 60, 'active', False, None, 'in_yearly'), None),
        (lambda world: owner_states.record_owner_state(UID, NIGHT + 60, 'past_due', True, None, 'in_yearly'), None),
        (lambda world: owner_states.record_owner_state(UID, NIGHT + 60, 'past_due', False, None, 'in_next'), None),
        (lambda world: world.users.pop(UID), None),
        (lambda world: world.users[UID].update(time_zone=None), None),
    ],
)
def test_a_deferred_notice_is_dropped_when_it_no_longer_applies(world, change, reason):
    assert _fail(world, 4, NIGHT) == 'notice_deferred'
    change(world)
    for hour in range(24):
        _run_job(world, NIGHT + hour * HOUR)
    assert world.pushes == []
    assert not store.pushes_exist()
    assert 'notice_at' not in world.record() and world.record().get('notice_failed')
    assert _fail(world, 5, NIGHT + 3 * DAY) in ('no_notice', 'no_payment_issue')
    assert world.writes() == []


@pytest.mark.parametrize('switched_off', ['inactive', 'absent', 'safety_stop'])
def test_a_notice_held_for_the_night_is_dropped_once_the_test_is_off(world, switched_off):
    assert _fail(world, 4, NIGHT) == 'notice_deferred'
    if switched_off == 'inactive':
        world.rule_active = False
    elif switched_off == 'absent':
        world.rule = None
    else:
        store.stop('refunds_disputes 2/40', NIGHT + HOUR)
    runner.timer_pass(NIGHT + HOUR)  # the backend's timer tells the job, which has no flag store

    assert _run_job(world, NIGHT + 10 * HOUR) == {'test_off': 1}

    assert world.pushes == [] and not store.pushes_exist()
    assert 'notice_at' not in world.record() and world.record()['notice_failed'] == 'test_off'


def test_a_held_notice_waits_while_the_backend_has_said_nothing_about_the_rule(world):
    assert _fail(world, 4, NIGHT) == 'notice_deferred'
    assert store.rule_state() is True  # published when the notice was queued
    world.redis.delete('auto_monthly:rule_state')  # the backend's timer has been silent for an hour

    assert _run_job(world, NIGHT + 10 * HOUR) == {'rule_unknown': 1}
    assert world.pushes == [] and store.pushes_exist()  # neither sent on a guess nor lost

    runner.timer_pass(NIGHT + 10 * HOUR)
    assert _run_job(world, NIGHT + 10 * HOUR + 60) == {'notice_sent': 1}
    assert [sent['title'] for sent in _sent(world)] == [NOTICE['title']]


def test_the_backends_timer_publishes_the_rule_for_the_job(world):
    runner.timer_pass(NOW)
    assert store.rule_state() is True
    world.rule_active = False
    runner.timer_pass(NOW)
    assert store.rule_state() is False
    world.rule_active, world.rule = True, None
    runner.timer_pass(NOW)
    assert store.rule_state() is False  # no rule at all is off too


def test_the_job_that_sends_held_pushes_never_loads_the_flag_store():
    # The notifications job has no flag store settings: a rule read there would always say "off".
    backend = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(backend, 'utils', 'other', 'auto_monthly_pushes.py')) as source:
        text = source.read()
    assert 'omi_flags' not in text and 'auto_monthly_rule' not in text


def test_a_charge_already_made_is_still_confirmed_once_the_test_is_off(world):
    _noticed(world)
    moved_at = NIGHT + 3 * DAY
    assert _fail(world, 5, moved_at) == am.PAID
    world.rule_active = False
    runner.timer_pass(moved_at)
    assert _run_job(world, moved_at + 10 * HOUR)['moved_sent'] == 1
    assert _sent(world)[1] == MOVED


def test_a_notice_that_waited_past_twenty_hours_is_dropped(world):
    assert _fail(world, 4, NIGHT) == 'notice_deferred'
    assert _run_job(world, NIGHT + 34 * HOUR)['expired'] == 1  # 10:00 a day late
    assert world.pushes == [] and world.record()['notice_failed'] == 'expired'


def test_a_move_at_night_is_confirmed_at_ten_naming_the_day(world):
    _noticed(world)
    moved_at = NIGHT + 3 * DAY  # 00:00 on Dec 14 in Los Angeles
    assert _fail(world, 5, moved_at) == am.PAID
    assert _sent(world) == [NOTICE]
    assert _run_job(world, moved_at + 10 * HOUR)['moved_sent'] == 1
    assert _sent(world)[1] == MOVED
    assert not store.pushes_exist()


def test_a_confirmation_sent_a_day_later_says_which_day(world):
    _noticed(world)
    moved_at = NOW + 3 * DAY + 11 * HOUR  # 23:00 on Dec 13 in Los Angeles
    assert _fail(world, 5, moved_at) == am.PAID
    assert _run_job(world, moved_at + 11 * HOUR)['moved_sent'] == 1  # 10:00 on Dec 14
    assert _sent(world)[1]['body'].startswith('US$29.99 was charged on Dec 13 and it renews monthly.')


def test_two_job_passes_send_one_push(world):
    assert _fail(world, 4, NIGHT) == 'notice_deferred'
    (pending,) = store.pushes(10)
    now = datetime.fromtimestamp(NIGHT + 10 * HOUR, tz=timezone.utc)
    assert job.consider(pending, now) == 'notice_sent'
    assert job.consider(pending, now) in ('already_sent', 'taken')
    assert len(world.pushes) == 1


def test_no_waiting_push_costs_one_redis_read(world):
    world.monkeypatch.setattr(job.notification_db, 'get_silent_device_user', lambda uid: pytest.fail('no read'))
    assert _run_job(world, NOW) is None


# --- the job has no Stripe secret ---------------------------------------------------------------


@pytest.mark.parametrize(
    'module', ['utils.other.auto_monthly_pushes', 'utils.auto_monthly_push', 'database.auto_monthly']
)
def test_the_job_side_loads_no_stripe(module):
    backend = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    code = f"import sys, {module}; print('stripe' in sys.modules)"
    out = subprocess.run(
        [sys.executable, '-c', code], cwd=backend, capture_output=True, text=True, timeout=120, check=True
    )
    assert out.stdout.strip().splitlines()[-1] == 'False'


def test_the_timer_does_nothing_on_a_service_without_the_plan_prices(world, monkeypatch):
    # backend-sync, backend-integration and listen run the same app but carry no plan prices: they
    # neither publish the rule nor touch an open attempt.
    _died_mid_move(world, started=NOW - DAY)
    before = list(world.writes())
    monkeypatch.setattr(ms, '_plan_definitions', lambda: [])

    assert runner.timer_pass(NOW) == {}

    assert store.rule_state() is None
    assert [a.invoice_id for a in store.unfinished_attempts(NOW)] == ['in_yearly']
    assert world.writes() == before
    assert world.invoices['in_yearly']['auto_advance'] is False


def test_an_unread_flag_store_is_not_published_as_off(world, monkeypatch):
    # "off" drops the notices held for the night. A store that was not read says nothing, which only holds them.
    runner.timer_pass(NOW)
    assert store.rule_state() is True
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.EMPTY)

    runner.timer_pass(NOW)

    assert store.rule_state() is True


@pytest.mark.parametrize('case', ['control', 'paid', 'declined', 'skipped', 'offline', 'deferred'])
def test_assignment_and_outcomes_on_the_posthog_wire(world, monkeypatch, case):
    """Real synchronous SDK with the HTTP boundary intercepted. Stripe and push are fakes."""
    arm = am.CONTROL if case == 'control' else am.AUTO_MONTHLY
    world.paywall_tests.clear()
    monkeypatch.setattr(am, 'arm_for', lambda uid: arm)
    monkeypatch.setattr(push, 'emit_product_event', product_telemetry.emit_product_event)
    monkeypatch.setattr(product_telemetry, '_posthog_clients', {})
    monkeypatch.setattr(product_telemetry, '_injected_client', None)
    monkeypatch.setenv('POSTHOG_HOST', 'https://capture.invalid')
    monkeypatch.setenv('POSTHOG_EXPERIMENT_CAPTURE_TOKEN', 'phc_fixture')
    monkeypatch.setenv('K_SERVICE', 'backend')
    batches = []

    def intercept(self, url, *, data, headers, **kwargs):
        if case == 'offline':
            raise requests.ConnectionError('offline')
        batches.append((url, json.loads(gzip.decompress(data) if headers.get('Content-Encoding') == 'gzip' else data)))
        response = requests.Response()
        response.status_code = 200
        return response

    monkeypatch.setattr(requests.Session, 'post', intercept)
    world.devices = 0 if case == 'skipped' else 1
    if case == 'declined':
        world.decline = 'insufficient_funds'
    for _ in range(2):
        _fail(world, 1, NOW - DAY)
    if case == 'deferred':
        assert _fail(world, 4, NIGHT) == 'notice_deferred'
        monkeypatch.delenv('K_SERVICE')
        monkeypatch.setattr(product_telemetry, '_posthog_clients', {})
        assert _run_job(world, NIGHT + 10 * HOUR) == {'notice_sent': 1}
        assert _run_job(world, NIGHT + 10 * HOUR + 60) is None
    else:
        _fail(world, 4, NOW)
        _fail(world, 5, NOW + 3 * DAY)
    if case == 'offline':
        assert world.writes() == ['pause', 'charge_monthly', 'void']
        assert len(world.stored_arms) == 1
        return

    names = {
        'control': [],
        'paid': ['Notice Sent', 'Paid'],
        'declined': ['Notice Sent', 'Declined'],
        'skipped': ['Skipped'],
        'deferred': ['Notice Sent'],
    }
    rows = [row for _, body in batches for row in body['batch']]
    assert [r['event'] for r in rows] == [f'Subscription Auto Monthly {n}' for n in ['Assigned', *names[case]]]
    assert all(url == 'https://capture.invalid/batch/' and body['api_key'] == 'phc_fixture' for url, body in batches)
    assert rows[0]['properties']['arm'] == arm
    assert rows[0]['uuid'] == rows[0]['properties']['$insert_id']
    if case == 'deferred':
        assert rows[-1]['properties']['deferred'] is True
    if case == 'skipped':
        assert rows[-1]['properties']['reason'] == 'no_notice'
    for row in rows:
        assert row['distinct_id'] == UID
        props = row['properties']
        assert props['experiment'] == am.KEY and props['emitter'] == 'server'
        assert all(raw not in json.dumps(props) for raw in (UID, 'sub_1', 'in_yearly', 'price_', 'pm_', '@'))
