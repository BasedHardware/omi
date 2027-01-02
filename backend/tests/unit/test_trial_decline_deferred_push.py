"""The trial decline push skipped at night, sent by the notifications job at 10:00 local.

Below the dispatcher seam: the real store and the real per-invoice claim on fakeredis, the real
NotificationDispatcher, and a fake sender that asks ``before_send`` the way the real transport does.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

import fakeredis
import pytest
import stripe

import database.redis_db as redis_db
import database.trial_decline_deferred_push as store
import utils.other.trial_decline_deferred_push as push
from utils import notification_dispatch

# 10:00 in Los Angeles (PST, UTC-8).
TEN_AM = datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc)
# 22:30 the night before in Los Angeles: when the webhook skipped the push.
DECLINED_AT = int(datetime(2026, 12, 9, 6, 30, tzinfo=timezone.utc).timestamp())
UID = 'uid-1'
INVOICE = 'in_first'


class World:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.redis = fakeredis.FakeRedis()
        monkeypatch.setattr(redis_db, 'r', self.redis)
        self.users: Dict[str, Optional[Dict[str, Any]]] = {}
        self.sent: List[Any] = []
        self.reads: List[str] = []
        self.on_user_read: Optional[Callable[[], None]] = None
        self.on_send: Optional[Callable[[], None]] = None
        self.clock = {'at': 1000.0}
        self.devices = 1

        async def run_blocking(_executor: Any, fn: Any, *args: Any) -> Any:
            return fn(*args)

        def user(uid: str) -> Optional[Dict[str, Any]]:
            self.reads.append(f'user:{uid}')
            if self.on_user_read is not None:
                self.on_user_read()
            return self.users.get(uid)

        def sender(uid, title, body, data, before_send=None):
            # As utils.notifications.send_notification_result: its own reads, then the sender's word, then FCM.
            if self.on_send is not None:
                self.on_send()
            if before_send is not None and not before_send():
                return 0
            if not self.devices:
                return 0
            self.sent.append({'uid': uid, 'title': title, 'body': body, 'data': data})
            return 1

        dispatcher = notification_dispatch.NotificationDispatcher(
            deletion_blocks=lambda uid: False, sync_delivery=sender
        )
        self.intents: List[Any] = []

        def dispatch(intent):
            self.intents.append(intent)
            return dispatcher.dispatch(intent)

        def no_stripe(*_a, **_k):
            raise AssertionError('the notifications job has no Stripe secret')

        monkeypatch.setattr(push, 'run_blocking', run_blocking)
        monkeypatch.setattr(push.notification_db, 'get_silent_device_user', user)
        monkeypatch.setattr(push, 'dispatch_notification', dispatch)
        monkeypatch.setattr(push, 'monotonic', lambda: self.clock['at'])
        monkeypatch.setattr(stripe.Invoice, 'retrieve', no_stripe)
        monkeypatch.setattr(stripe.Subscription, 'retrieve', no_stripe)
        monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'on')

    def declined_at_night(
        self, uid: str = UID, invoice: str = INVOICE, created: int = DECLINED_AT, mode: str = 'on', **user: Any
    ):
        """What the webhook leaves on a quiet skip, and the account as the job reads it."""
        store.record_owner_state(uid, created, 'past_due', False, None, invoice)
        store.add_pending(uid, invoice, created, mode)
        self.users[uid] = {'subscription': {'plan': 'basic'}, 'time_zone': 'America/Los_Angeles', **user}

    def run(self, now: datetime = TEN_AM):
        return asyncio.run(push.run_trial_decline_deferred_push(now))

    def pending(self) -> List[tuple]:
        return [(m.uid, m.invoice_id) for m in store.pending(1000)]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


TRIAL_PUSH = {
    'uid': UID,
    'title': 'Your card was declined',
    'body': 'Your Omi plan did not start. Update your card to turn it on.',
    'data': {'type': 'payment_issue', 'navigate_to': '/conversations'},
}


def test_sent_at_10_local_with_the_webhook_pushs_copy_kind_source_and_tap_target(world: World):
    world.declined_at_night()
    outcomes = world.run()
    assert outcomes['sent'] == 1
    assert world.sent == [TRIAL_PUSH]
    [intent] = world.intents
    assert intent.kind == notification_dispatch.NotificationKind.PAYMENT_RECOVERY
    assert intent.source == 'stripe_subscription_recovery'
    assert world.pending() == []
    assert redis_db.payment_recovery_notification_claimed(UID, INVOICE)


@pytest.mark.parametrize('now', [TEN_AM - timedelta(minutes=1), TEN_AM + timedelta(hours=1)])
def test_not_sent_at_9_59_or_11_00_and_the_marker_waits(world: World, now: datetime):
    world.declined_at_night()
    assert world.run(now)['not_send_hour'] == 1
    assert world.sent == [] and world.pending() == [(UID, INVOICE)]


def test_sent_at_10_59(world: World):
    world.declined_at_night()
    world.run(TEN_AM + timedelta(minutes=59))
    assert world.sent == [TRIAL_PUSH]


def test_each_owner_gets_it_at_their_own_10(world: World):
    world.declined_at_night(time_zone='Europe/Berlin')
    assert world.run()['not_send_hour'] == 1
    world.run(datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc))
    assert world.sent == [TRIAL_PUSH]


def test_the_owner_paid_so_the_stored_plan_is_paid(world: World):
    world.declined_at_night(subscription={'plan': 'unlimited_v2'})
    assert world.run()['recovered'] == 1
    assert world.sent == [] and world.pending() == []


@pytest.mark.parametrize('status', ['active', 'canceled', 'incomplete_expired', 'trialing', 'unpaid'])
def test_a_newer_event_that_left_past_due_drops_it(world: World, status: str):
    world.declined_at_night()
    store.record_owner_state(UID, DECLINED_AT + 60, status, False, None, INVOICE)
    assert world.run()['no_longer_past_due'] == 1
    assert world.sent == [] and world.pending() == []


def test_a_newer_event_on_another_invoice_drops_it(world: World):
    world.declined_at_night()
    store.record_owner_state(UID, DECLINED_AT + 60, 'past_due', False, None, 'in_other')
    assert world.run()['other_invoice'] == 1
    assert world.sent == [] and world.pending() == []


def test_a_cancel_scheduled_while_still_past_due_drops_it(world: World):
    """The app's cancel sets cancel_at_period_end and the status stays past_due: the Home row is gone."""
    world.declined_at_night()
    store.record_owner_state(UID, DECLINED_AT + 60, 'past_due', True, None, INVOICE)
    assert world.run()['cancel_scheduled'] == 1
    assert world.sent == [] and world.pending() == []


def test_an_event_that_says_no_retry_is_scheduled_drops_it(world: World):
    world.declined_at_night()
    store.record_owner_state(UID, DECLINED_AT + 60, 'past_due', False, False, INVOICE)
    assert world.run()['no_retry_scheduled'] == 1
    assert world.sent == []


def test_a_later_past_due_event_with_a_retry_still_sends(world: World):
    world.declined_at_night()
    store.record_owner_state(UID, DECLINED_AT + 60, 'past_due', False, True, INVOICE)
    world.run()
    assert world.sent == [TRIAL_PUSH]


def test_an_older_event_delivered_late_does_not_hide_a_cancel(world: World):
    """Stripe delivers out of order: the cancel is newer, so a late past_due event changes nothing."""
    world.declined_at_night()
    store.record_owner_state(UID, DECLINED_AT + 60, 'canceled', False, None, INVOICE)
    store.record_owner_state(UID, DECLINED_AT, 'past_due', False, None, INVOICE)
    assert world.run()['no_longer_past_due'] == 1
    assert world.sent == []


def test_no_recorded_owner_state_sends_nothing(world: World):
    world.declined_at_night()
    world.redis.delete(f'users:{UID}:trial_decline_push:state')
    assert world.run()['state_unknown'] == 1
    assert world.sent == [] and world.pending() == []


def test_never_both_the_immediate_and_the_deferred_push(world: World):
    world.declined_at_night()
    # The webhook's immediate push already took this invoice's claim.
    assert redis_db.claim_payment_recovery_notification(UID, INVOICE)
    assert world.run()['already_sent'] == 1
    assert world.sent == [] and world.pending() == []


def test_two_ticks_and_a_second_runner_send_once(world: World):
    world.declined_at_night()
    world.run()
    store.add_pending(UID, INVOICE, DECLINED_AT, 'on')  # a duplicate marker, as from a redelivered event
    world.run(TEN_AM + timedelta(minutes=15))
    assert world.sent == [TRIAL_PUSH]


def test_a_marker_48_hours_old_is_dropped_unsent(world: World):
    world.declined_at_night(created=int((TEN_AM - timedelta(hours=48)).timestamp()))
    assert world.run()['expired'] == 1
    assert world.sent == [] and world.pending() == []


def test_a_marker_just_under_48_hours_old_is_sent(world: World):
    world.declined_at_night(created=int((TEN_AM - timedelta(hours=47, minutes=59)).timestamp()))
    world.run()
    assert world.sent == [TRIAL_PUSH]


@pytest.mark.parametrize('time_zone', [None, '', 'Not/AZone', 42])
def test_an_unknown_time_zone_drops_the_marker_and_logs_it(world: World, caplog, time_zone):
    world.declined_at_night(time_zone=time_zone)
    with caplog.at_level(logging.INFO, logger=push.logger.name):
        assert world.run()['time_zone_unknown'] == 1
    assert world.sent == [] and world.pending() == []
    assert f'trial_decline_deferred_push dropped reason=time_zone_unknown uid={UID} invoice={INVOICE}' in caplog.text


def test_no_more_than_200_a_utc_day(world: World, monkeypatch: pytest.MonkeyPatch):
    for i in range(push.MAX_SENDS_PER_DAY + 5):
        world.declined_at_night(uid=f'uid-{i:03d}', invoice=f'in_{i:03d}')
    outcomes = world.run()
    assert outcomes['sent'] == push.MAX_SENDS_PER_DAY == 200
    assert outcomes['daily_cap'] == 5
    assert len(world.pending()) == 5
    world.run(TEN_AM + timedelta(minutes=15))
    assert len(world.sent) == 200


def test_the_cap_is_counted_in_redis_so_a_second_runner_cannot_go_past_it(world: World):
    world.declined_at_night()
    world.redis.set('trial_decline_push:day:2026-12-09', push.MAX_SENDS_PER_DAY)
    assert world.run()['daily_cap'] == 1
    assert world.sent == [] and world.pending() == [(UID, INVOICE)]


def test_dry_run_logs_once_per_invoice_and_claims_and_sends_nothing(world: World, monkeypatch, caplog):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'dry_run')
    world.declined_at_night(mode='dry_run')
    with caplog.at_level(logging.INFO, logger=push.logger.name):
        world.run()
        world.run(TEN_AM + timedelta(minutes=15))
    assert caplog.text.count(f'trial_decline_deferred_push dry_run would_send uid={UID} invoice={INVOICE}') == 1
    assert world.sent == []
    assert not redis_db.payment_recovery_notification_claimed(UID, INVOICE)
    assert world.redis.get('trial_decline_push:day:2026-12-09') is None


@pytest.mark.parametrize('value', [None, 'off', 'yes', ''])
def test_off_reads_nothing(world: World, monkeypatch: pytest.MonkeyPatch, value):
    world.declined_at_night()
    if value is None:
        monkeypatch.delenv('TRIAL_DECLINE_PUSH_MODE')
    else:
        monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', value)
    monkeypatch.setattr(redis_db, 'r', None)  # any Redis read would fail
    assert world.run() is None
    assert world.reads == [] and world.sent == []


def test_a_worker_held_past_the_cutoff_takes_nothing(world: World):
    world.declined_at_night()

    def held() -> None:
        world.clock['at'] += push.PASS_BUDGET_SECONDS + push.CLAIM_GRACE_SECONDS

    world.on_user_read = held
    assert world.run()['past_cutoff'] == 1
    assert world.sent == []
    assert not redis_db.payment_recovery_notification_claimed(UID, INVOICE)
    # Not spent: the next tick of the same hour can still send it.
    assert world.pending() == [(UID, INVOICE)]


def test_a_send_that_reaches_fcm_after_the_cutoff_hands_nothing_over(world: World):
    world.declined_at_night()

    def slow_token_read() -> None:
        world.clock['at'] += push.PASS_BUDGET_SECONDS + push.CLAIM_GRACE_SECONDS

    world.on_send = slow_token_read
    assert world.run()['past_cutoff'] == 1
    assert world.sent == []
    assert not redis_db.payment_recovery_notification_claimed(UID, INVOICE)
    assert world.pending() == [(UID, INVOICE)]


def test_a_send_that_reaches_fcm_after_the_10_oclock_hour_hands_nothing_over(world: World):
    world.declined_at_night()

    def slow_token_read() -> None:
        world.clock['at'] += 6

    world.on_send = slow_token_read
    assert world.run(TEN_AM + timedelta(minutes=59, seconds=55))['past_cutoff'] == 1
    assert world.sent == []
    assert not redis_db.payment_recovery_notification_claimed(UID, INVOICE)
    assert world.pending() == [(UID, INVOICE)]


def test_a_send_no_device_takes_is_retried_at_the_next_10_and_sends_once(world: World):
    world.declined_at_night()
    world.devices = 0
    assert world.run()['not_delivered'] == 1
    assert not redis_db.payment_recovery_notification_claimed(UID, INVOICE)
    assert world.pending() == [(UID, INVOICE)]

    world.devices = 1
    world.run(TEN_AM + timedelta(days=1))
    world.run(TEN_AM + timedelta(days=1, minutes=15))
    assert world.sent == [TRIAL_PUSH]
    assert world.pending() == []


def test_the_pass_stops_at_its_budget_and_leaves_the_rest(world: World):
    for i in range(20):
        world.declined_at_night(uid=f'uid-{i:02d}', invoice=f'in_{i:02d}')

    def slow() -> None:
        world.clock['at'] += push.PASS_BUDGET_SECONDS / 8 + 0.01

    world.on_user_read = slow
    outcomes = world.run()
    assert outcomes['sent'] == 8 and outcomes['deferred_budget'] == 12
    assert len(world.pending()) == 12


def test_never_more_than_8_workers(world: World, monkeypatch: pytest.MonkeyPatch):
    batches: List[int] = []
    real_gather = asyncio.gather

    def gather(*aws, **kwargs):
        batches.append(len(aws))
        return real_gather(*aws, **kwargs)

    monkeypatch.setattr(push.asyncio, 'gather', gather)
    for i in range(20):
        world.declined_at_night(uid=f'uid-{i:02d}', invoice=f'in_{i:02d}')
    world.run()
    assert max(batches) == 8 and sum(batches) == 20


def test_the_cutoff_comes_before_the_job_gives_up_on_the_pass():
    assert push.PASS_BUDGET_SECONDS + push.CLAIM_GRACE_SECONDS < push.PASS_TIMEOUT_SECONDS


def test_the_marker_holds_uid_invoice_time_and_mode_only(world: World):
    store.add_pending(UID, INVOICE, DECLINED_AT, 'on')
    assert world.redis.zrange('trial_decline_push:pending', 0, -1, withscores=True) == [
        (f'{UID}|{INVOICE}|on'.encode(), float(DECLINED_AT))
    ]
    assert 0 < world.redis.ttl('trial_decline_push:pending') <= 72 * 3600


def test_an_already_claimed_invoice_spends_none_of_the_days_pushes(world: World):
    world.declined_at_night()
    assert redis_db.claim_payment_recovery_notification(UID, INVOICE)
    world.run()
    assert world.redis.get('trial_decline_push:day:2026-12-09') is None


def test_a_claim_taken_between_the_read_and_the_claim_still_sends_once(world: World, monkeypatch):
    """The webhook takes the claim after the pass read it as free: the atomic claim still wins."""
    world.declined_at_night()

    def free_then_taken(uid: str, invoice_id: str) -> bool:
        assert redis_db.claim_payment_recovery_notification(uid, invoice_id)
        return False

    monkeypatch.setattr(push.redis_db, 'payment_recovery_notification_claimed', free_then_taken)
    assert world.run()['already_sent'] == 1
    assert world.sent == [] and world.pending() == []


# ---- mixed switch values: the webhook and the job deploy apart


def test_an_on_job_never_sends_a_marker_the_webhook_wrote_in_dry_run(world: World, caplog):
    world.declined_at_night(mode='dry_run')
    with caplog.at_level(logging.INFO, logger=push.logger.name):
        assert world.run()['would_send'] == 1
    assert world.sent == [] and world.pending() == []
    assert not redis_db.payment_recovery_notification_claimed(UID, INVOICE)
    assert f'would_send uid={UID} invoice={INVOICE} marker_mode=dry_run' in caplog.text


def test_a_dry_run_job_keeps_an_on_marker_and_the_job_sends_it_once_it_is_on(world: World, monkeypatch, caplog):
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'dry_run')
    world.declined_at_night(mode='on')
    with caplog.at_level(logging.INFO, logger=push.logger.name):
        assert world.run()['would_send'] == 1
    assert world.sent == [] and world.pending() == [(UID, INVOICE)]
    assert not redis_db.payment_recovery_notification_claimed(UID, INVOICE)
    monkeypatch.setenv('TRIAL_DECLINE_PUSH_MODE', 'on')
    world.run(TEN_AM + timedelta(minutes=15))
    assert world.sent == [TRIAL_PUSH]


def test_a_marker_from_before_this_change_is_ignored(world: World):
    """A member without a mode never parses, so it is never sent; it expires with the key."""
    world.declined_at_night()
    world.redis.delete('trial_decline_push:pending')
    world.redis.zadd('trial_decline_push:pending', {f'{UID}|{INVOICE}': DECLINED_AT})
    assert world.pending() == []
    world.run()
    assert world.sent == []


# ---- stale or missing owner state


def test_a_state_older_than_the_marker_drops_it(world: World):
    world.declined_at_night()
    world.redis.set(f'users:{UID}:trial_decline_push:state', f'{DECLINED_AT - 1}|past_due|0||{INVOICE}')
    assert world.run()['state_older_than_marker'] == 1
    assert world.sent == []


def test_the_state_outlives_the_markers_whole_life(world: World):
    world.declined_at_night()
    assert world.redis.ttl(f'users:{UID}:trial_decline_push:state') > push.MAX_MARKER_AGE.total_seconds()


def test_an_account_that_is_gone_drops_the_marker(world: World):
    world.declined_at_night()
    world.users[UID] = None
    assert world.run()['account_gone'] == 1
    assert world.sent == [] and world.pending() == []


# ---- same-second events: Stripe's created is whole seconds and delivery is unordered


@pytest.mark.parametrize(
    'safer',
    [('active', False, None), ('canceled', False, None), ('past_due', True, None), ('past_due', False, False)],
)
def test_a_tie_never_lets_a_sending_state_overwrite_a_safer_one(world: World, safer):
    status, cancel, retry = safer
    store.record_owner_state(UID, DECLINED_AT, status, cancel, retry, INVOICE)
    store.record_owner_state(UID, DECLINED_AT, 'past_due', False, None, INVOICE)
    state = store.owner_state(UID)
    assert (state.status, state.cancel_scheduled, state.retry_scheduled) == safer


def test_a_tie_in_delivery_order_still_ends_on_the_later_safer_state(world: World):
    store.record_owner_state(UID, DECLINED_AT, 'past_due', False, None, INVOICE)
    store.record_owner_state(UID, DECLINED_AT, 'active', False, None, INVOICE)
    assert store.owner_state(UID).status == 'active'


def test_paid_and_declined_in_the_same_second_out_of_order_sends_nothing(world: World):
    world.users[UID] = {'subscription': {'plan': 'basic'}, 'time_zone': 'America/Los_Angeles'}
    store.record_owner_state(UID, DECLINED_AT, 'active', False, None, INVOICE)
    store.record_owner_state(UID, DECLINED_AT, 'past_due', False, None, INVOICE)
    store.add_pending(UID, INVOICE, DECLINED_AT, 'on')
    assert world.run()['no_longer_past_due'] == 1
    assert world.sent == []


def test_an_older_event_never_overwrites_a_newer_one(world: World):
    store.record_owner_state(UID, DECLINED_AT + 1, 'past_due', False, None, INVOICE)
    store.record_owner_state(UID, DECLINED_AT, 'active', False, None, INVOICE)
    assert store.owner_state(UID).created == DECLINED_AT + 1


# ---- the day's cap and the UTC day, each on its own


def test_the_atomic_reserve_refuses_when_a_second_runner_took_the_last_slot(world: World):
    """The count read at the pass's start said one was left; the reserve itself must say no."""
    world.declined_at_night()
    world.redis.set('trial_decline_push:day:2026-12-09', push.MAX_SENDS_PER_DAY - 1)
    world.on_user_read = lambda: world.redis.incr('trial_decline_push:day:2026-12-09')
    assert world.run()['daily_cap'] == 1
    assert world.sent == [] and world.pending() == [(UID, INVOICE)]
    assert not redis_db.payment_recovery_notification_claimed(UID, INVOICE)


def test_a_send_that_crosses_utc_midnight_inside_the_cutoff_hands_nothing_over(world: World):
    """Adelaide's 10:29:50 is 23:59:50 UTC. A 20 s token read is inside the 30 s cutoff, so only
    the UTC-day check stops it from going out on the next day's count."""
    late = datetime(2026, 12, 9, 23, 59, 50, tzinfo=timezone.utc)
    world.declined_at_night(created=int((late - timedelta(hours=12)).timestamp()), time_zone='Australia/Adelaide')

    def slow_token_read() -> None:
        world.clock['at'] += 20.0

    world.on_send = slow_token_read
    assert world.run(late)['past_cutoff'] == 1
    assert world.sent == []


# ---- the job must not load Stripe


@pytest.mark.parametrize('module', ['utils.other.trial_decline_deferred_push', 'utils.payment_recovery_push'])
def test_importing_the_pass_loads_no_stripe(module: str):
    import os
    import subprocess
    import sys

    backend = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    code = f"import sys, {module}; print('stripe' in sys.modules)"
    out = subprocess.run(
        [sys.executable, '-c', code], cwd=backend, capture_output=True, text=True, timeout=120, check=True
    )
    assert out.stdout.strip().splitlines()[-1] == 'False'


def test_a_full_day_reads_no_account(world: World):
    """The count read at the pass's start stops it before any Firestore read."""
    world.declined_at_night()
    world.redis.set('trial_decline_push:day:2026-12-09', push.MAX_SENDS_PER_DAY)
    assert world.run()['daily_cap'] == 1
    assert world.reads == []


def test_a_user_read_that_crosses_11_local_keeps_the_marker_and_the_claim(world: World):
    """Caught before the claim, so the owner still gets it at the next 10:00."""
    world.declined_at_night()

    def slow() -> None:
        world.clock['at'] += 6.0

    world.on_user_read = slow
    assert world.run(TEN_AM + timedelta(minutes=59, seconds=55))['past_cutoff'] == 1
    assert world.pending() == [(UID, INVOICE)]
    assert not redis_db.payment_recovery_notification_claimed(UID, INVOICE)
    world.on_user_read = None
    world.run(TEN_AM + timedelta(days=1))
    assert world.sent == [TRIAL_PUSH]


def test_the_day_counter_expires(world: World):
    world.declined_at_night()
    world.run()
    assert 0 < world.redis.ttl('trial_decline_push:day:2026-12-09') <= 2 * 24 * 3600
