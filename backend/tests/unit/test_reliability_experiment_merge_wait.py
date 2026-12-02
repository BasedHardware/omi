"""The head-wait timer and the gone-head skip of rule commit_wake: the ordered merge's head wait, off and on.

One rule switches both for an owner. Each part has its own predicate (``merge_wait.timer_on``,
``merge_wait.skip_on``) so the cases below can run one part alone; the last tests check that the rule
itself switches both together.

Off, every case below behaves as production does today (the wait runs its full length and nothing
retries when it ends). On, a ready result does not wait behind units that cannot arrive within the
wait, and a refused commit is tried again when its wait ends.
"""

import asyncio
import logging
import time
from dataclasses import asdict

import pytest

from config import reliability_experiments
from config.batch_pipeline import MERGE_GONE_HEAD_SECONDS
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline import merge_wait
from utils.batch_pipeline.contracts import PoolCapacity, ProjectionBinding, WorkResult
from utils.batch_pipeline.merge import (
    FRESH_PROBE_ROWS,
    GONE_HEAD_PAGE_ROWS,
    WAIT_DUE_TRACKED,
    OrderedMerge,
    _gone,
)
from utils.batch_pipeline.merge_wait import WaitTimers
from utils.batch_pipeline.pump import Pump
from utils.batch_pipeline.scheduler import Scheduler, owner_key

# The two parts of rule commit_wake that act in the merge; ``on`` switches them one by one.
SKIP = 'skip_on'
TIMER = 'timer_on'
NOW = 2_000_000.0
W = 60
DAY = MERGE_GONE_HEAD_SECONDS

# Heads that cannot get a result within the wait, as rows read from the store.
DEAD = {'state': 'dead'}
AGED_VENDOR = {'state': 'provider_pending', 'enqueued_at': NOW - DAY - 5}
AGED_QUEUED = {'state': 'ready', 'enqueued_at': NOW - 3 * DAY, 'available_at': NOW - 3 * DAY}
AGED_EXPIRED_LEASE = {'state': 'leased', 'enqueued_at': NOW - 3 * DAY, 'lease_until': NOW - 2 * DAY}
NOT_DUE = {'state': 'retry', 'enqueued_at': NOW - 600, 'available_at': NOW + 1800}
GONE_HEADS = {
    'dead': DEAD,
    'aged_vendor': AGED_VENDOR,
    'aged_queued': AGED_QUEUED,
    'aged_expired_lease': AGED_EXPIRED_LEASE,
    'not_due': NOT_DUE,
}
# Heads that may still arrive, however old: these always keep the wait.
LIVE_HEADS = {
    'young_queued': {'state': 'ready', 'enqueued_at': NOW - 600, 'available_at': NOW - 600},
    'young_retry_due_soon': {'state': 'retry', 'enqueued_at': NOW - 600, 'available_at': NOW + W},
    'on_a_gpu_now': {'state': 'leased', 'enqueued_at': NOW - 3 * DAY, 'lease_until': NOW + 300},
    'in_a_vendor_call': {'state': 'provider_running', 'enqueued_at': NOW - 3 * DAY},
    'privacy_blocked': {'state': 'privacy_blocked', 'enqueued_at': NOW - 3 * DAY},
    'young_vendor': {'state': 'provider_pending', 'enqueued_at': NOW - DAY + 2 * W},
    'record_pending_young': {'state': 'record_pending', 'enqueued_at': NOW - 3600},
    # Admitted days ago, but back in the queue (released, requeued) or just out of a lease: it may run now.
    'old_but_requeued_an_hour_ago': {'state': 'ready', 'enqueued_at': NOW - 20 * DAY, 'available_at': NOW - 3600},
    'old_retry_due_an_hour_ago': {'state': 'retry', 'enqueued_at': NOW - 20 * DAY, 'available_at': NOW - 3600},
    'old_lease_expired_an_hour_ago': {'state': 'leased', 'enqueued_at': NOW - 20 * DAY, 'lease_until': NOW - 3600},
}


@pytest.fixture(autouse=True)
def rules_off(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    monkeypatch.setattr(reliability_experiments, '_resolver', None)
    # Promotion is its own rule with its own tests; here a retry head stays a retry head.
    monkeypatch.setenv('BATCH_PIPELINE_MERGE_STALE_HEAD_PROMOTE_ENABLED', 'false')


def on(monkeypatch, *names):
    for part in (SKIP, TIMER):
        monkeypatch.setattr(merge_wait, part, lambda owner_id, admitted=part in names: admitted)


def world(heads=(DEAD,), units=('first',), fresh=True, wait=W, depth=0):
    """Earlier units with no result (``heads``), then ``units`` admitted just now. All of one owner."""
    store = MemoryStore()
    queue = Scheduler(store)
    for index, head in enumerate(heads):
        sid = f'head-{index}'
        queue.enqueue(item(sid, owner='owner', capture=10 + index), head.get('enqueued_at', NOW - 30))
        store.rows['jobs', sid].update(fresh_capture=fresh, **head)
    for index, sid in enumerate(units):
        queue.enqueue(item(sid, owner='owner', capture=NOW - 300 + index), NOW)
        store.rows['jobs', sid].update(fresh_capture=fresh)
    return store, OrderedMerge(store, head_wait_seconds=wait, catch_up_depth=depth)


def ready(store, sid, at=NOW):
    store.rows['jobs', sid].update(
        state='result_ready', result=WorkResult(sid, f'gs://synthetic/{sid}').to_dict(), ready_at=at
    )


# --- _gone: the definition -------------------------------------------------------------------------

# Vendor-route units have clocks of their own: a held unit is sent again at vendor_hold.redrive_at, and a
# pending unit carries the instant it last became eligible.
VENDOR_MAY_ARRIVE = {
    'held_and_sent_again_within_the_wait': {
        'state': 'vendor_held',
        'enqueued_at': NOW - 3 * DAY,
        'vendor_hold': {'redrive_at': NOW + 10},
    },
    'held_with_no_clock': {'state': 'vendor_held', 'enqueued_at': NOW - 3 * DAY},
    'pending_again_since_an_hour': {
        'state': 'provider_pending',
        'enqueued_at': NOW - 3 * DAY,
        'provider_eligible_at': NOW - 3600,
    },
}
VENDOR_GONE = {
    'held_and_not_sent_again_within_the_wait': {
        'state': 'vendor_held',
        'enqueued_at': NOW - 3 * DAY,
        'vendor_hold': {'redrive_at': NOW + W + 240},
    },
    'pending_and_eligible_for_two_days': {
        'state': 'provider_pending',
        'enqueued_at': NOW - 3 * DAY,
        'provider_eligible_at': NOW - 2 * DAY,
    },
}


@pytest.mark.parametrize('name', sorted(VENDOR_MAY_ARRIVE))
def test_an_old_vendor_unit_about_to_be_tried_again_keeps_the_wait(name):
    assert _gone(VENDOR_MAY_ARRIVE[name], NOW, W) is None


@pytest.mark.parametrize('name', sorted(VENDOR_GONE))
def test_an_old_vendor_unit_with_nothing_due_is_gone(name):
    assert _gone(VENDOR_GONE[name], NOW, W) == 'aged'


@pytest.mark.parametrize('name', sorted(GONE_HEADS))
def test_gone_names_a_reason_for_units_that_cannot_arrive(name):
    assert _gone(GONE_HEADS[name], NOW, W) in merge_wait.GONE_REASONS


@pytest.mark.parametrize('name', sorted(LIVE_HEADS))
def test_gone_is_none_for_units_that_may_still_arrive(name):
    assert _gone(LIVE_HEADS[name], NOW, W) is None


@pytest.mark.parametrize(
    'row',
    [
        {},
        {'state': None},
        {'state': 'ready'},
        {'state': 'ready', 'enqueued_at': True},
        {'state': 'result_ready'},
        # Admitted long ago but with no queue clock to say how long it has been due: keep the wait.
        {'state': 'ready', 'enqueued_at': NOW - 20 * DAY},
        {'state': 'leased', 'enqueued_at': NOW - 20 * DAY},
    ],
)
def test_gone_refuses_rows_it_cannot_read(row):
    assert _gone(row, NOW, W) is None


def test_a_retry_due_exactly_at_the_end_of_the_wait_keeps_it():
    assert _gone({'state': 'retry', 'enqueued_at': NOW, 'available_at': NOW + W}, NOW, W) is None
    assert _gone({'state': 'retry', 'enqueued_at': NOW, 'available_at': NOW + W + 0.5}, NOW, W) == 'not_due'


# --- rule off: production's behaviour ---------------------------------------------------------------


@pytest.mark.parametrize('name', sorted(GONE_HEADS))
def test_off_every_head_makes_a_ready_result_wait_the_full_wait(name, caplog):
    store, merge = world(heads=(GONE_HEADS[name],))
    ready(store, 'first')
    assert merge.commit_next('owner', NOW + 1) is None
    assert merge.commit_next('owner', NOW + W - 1) is None
    with caplog.at_level(logging.INFO):
        entry = merge.commit_next('owner', NOW + W)
    assert entry['segment_id'] == 'first' and entry['head_wait_bypass'] is True
    assert 'gone_head_skip' not in entry and 'outcome=gone_head_skip' not in caplog.text
    assert merge.wait_due('owner') is None  # The timer rule is off too.


# --- rule on: skip ------------------------------------------------------------------------------------


@pytest.mark.parametrize('name', sorted(GONE_HEADS))
def test_on_a_ready_result_commits_at_once_behind_a_gone_head(monkeypatch, name, caplog):
    on(monkeypatch, SKIP)
    store, merge = world(heads=(GONE_HEADS[name],))
    ready(store, 'first')
    with caplog.at_level(logging.INFO):
        entry = merge.commit_next('owner', NOW + 1)
    assert entry['segment_id'] == 'first'
    assert entry['gone_head_skip'] is True and 'head_wait_bypass' not in entry
    assert store.rows['jobs', 'first']['state'] == 'committed'
    head = store.rows['jobs', 'head-0']
    assert head['merge_pending'] is True and head['state'] == GONE_HEADS[name]['state']  # Untouched.
    assert 'outcome=gone_head_skip source=ordered_merge' in caplog.text
    assert f"reason={_gone(GONE_HEADS[name], NOW, W)} wait_bucket=lt60" in caplog.text
    assert 'outcome=head_wait_bypass' not in caplog.text


@pytest.mark.parametrize('name', sorted(LIVE_HEADS))
def test_on_a_head_that_may_arrive_keeps_the_wait(monkeypatch, name):
    on(monkeypatch, SKIP)
    store, merge = world(heads=(LIVE_HEADS[name],))
    ready(store, 'first')
    assert merge.commit_next('owner', NOW + 1) is None
    assert merge.commit_next('owner', NOW + W - 1) is None
    entry = merge.commit_next('owner', NOW + W)
    assert entry['segment_id'] == 'first' and entry['head_wait_bypass'] is True and 'gone_head_skip' not in entry


def test_on_one_unit_that_may_arrive_among_gone_ones_keeps_the_wait(monkeypatch):
    on(monkeypatch, SKIP)
    store, merge = world(heads=(DEAD, AGED_VENDOR, LIVE_HEADS['on_a_gpu_now'], DEAD))
    ready(store, 'first')
    assert merge.commit_next('owner', NOW + 1) is None
    assert store.rows['jobs', 'first']['state'] == 'result_ready'
    assert merge.commit_next('owner', NOW + W)['head_wait_bypass'] is True


def test_on_every_gone_unit_ahead_is_passed_in_one_commit(monkeypatch):
    on(monkeypatch, SKIP)
    store, merge = world(heads=(DEAD, AGED_VENDOR, NOT_DUE, AGED_QUEUED))
    ready(store, 'first')
    assert merge.commit_next('owner', NOW + 1)['gone_head_skip'] is True
    assert all(store.rows['jobs', f'head-{i}']['merge_pending'] for i in range(4))


def test_on_ready_results_commit_in_capture_order(monkeypatch):
    on(monkeypatch, SKIP)
    store, merge = world(units=('a', 'b', 'c'))
    for sid in ('c', 'a', 'b'):
        ready(store, sid)
    committed = [merge.commit_next('owner', NOW + 1)['segment_id'] for _ in range(3)]
    assert committed == ['a', 'b', 'c']
    assert merge.commit_next('owner', NOW + 1) is None


def test_on_a_later_ready_result_still_waits_for_an_earlier_live_unit_of_the_owner(monkeypatch):
    # 'a' was admitted just now and is not ready: it is not gone, so 'b' waits for it as today.
    on(monkeypatch, SKIP)
    store, merge = world(units=('a', 'b'))
    ready(store, 'b')
    assert merge.commit_next('owner', NOW + 1) is None
    ready(store, 'a', NOW + 5)
    assert [merge.commit_next('owner', NOW + 6)['segment_id'] for _ in range(2)] == ['a', 'b']


def test_on_the_passed_head_appends_later_and_is_marked_late(monkeypatch):
    on(monkeypatch, SKIP)
    store, merge = world(heads=(AGED_VENDOR,))
    ready(store, 'first')
    assert merge.commit_next('owner', NOW + 1)['late_capture'] is False
    ready(store, 'head-0', NOW + 500)
    late = merge.commit_next('owner', NOW + 501)
    assert late['segment_id'] == 'head-0' and late['late_capture'] is True
    assert late['previous_segment_id'] == 'first' and late['log_sequence'] == 2


def test_on_strict_order_stays_strict_when_the_head_wait_is_off(monkeypatch):
    on(monkeypatch, SKIP)
    store, merge = world(wait=0)
    ready(store, 'first')
    assert merge.commit_next('owner', NOW + 10**6) is None


def test_on_units_of_one_sealed_recording_still_commit_in_order(monkeypatch):
    on(monkeypatch, SKIP)
    store, merge = world(units=('one', 'two'))
    binding = ProjectionBinding('owner', 'record-job', 'record-content', ('one', 'two'), native_record=True)
    for sid in ('one', 'two'):
        store.rows['jobs', sid].update(projection_binding=asdict(binding))
    ready(store, 'two')
    assert merge.commit_next('owner', NOW + 1) is None  # 'one' is young and unready: not gone.
    ready(store, 'one', NOW + 3)
    assert [merge.commit_next('owner', NOW + 4)['segment_id'] for _ in range(2)] == ['one', 'two']


def leased_after_the_probe(monkeypatch, store, merge, segment):
    """``segment`` is leased by a GPU after the rows ahead were read and before the commit transaction."""
    probe = merge._probe_gone_ahead

    def then_leased(key, now, wait):
        found = probe(key, now, wait)
        store.rows['jobs', segment].update(state='leased', lease_until=NOW + 300)
        return found

    monkeypatch.setattr(merge, '_probe_gone_ahead', then_leased)


def test_on_the_commit_transaction_rechecks_every_passed_row(monkeypatch):
    on(monkeypatch, SKIP)
    store, merge = world(heads=(DEAD, AGED_QUEUED))
    ready(store, 'first')
    leased_after_the_probe(monkeypatch, store, merge, 'head-1')
    assert merge.commit_next('owner', NOW + 1) is None
    assert store.rows['jobs', 'first']['state'] == 'result_ready'


def test_on_a_unit_admitted_ahead_after_the_probe_keeps_the_wait(monkeypatch):
    # Older audio arrives late and becomes the owner's head between the read and the commit.
    on(monkeypatch, SKIP)
    store, merge = world()
    ready(store, 'first')
    probe = merge._probe_gone_ahead

    def then_admitted(key, now, wait):
        found = probe(key, now, wait)
        Scheduler(store).enqueue(item('older', owner='owner', capture=1), NOW)
        store.rows['jobs', 'older'].update(fresh_capture=True)
        return found

    monkeypatch.setattr(merge, '_probe_gone_ahead', then_admitted)
    assert merge.commit_next('owner', NOW + 1) is None
    assert store.rows['jobs', 'first']['state'] == 'result_ready'


def test_on_a_failed_read_of_the_rows_ahead_keeps_the_wait(monkeypatch, caplog):
    on(monkeypatch, SKIP)
    store, merge = world()
    ready(store, 'first')
    run = store.run

    def contended(body):
        if getattr(body, '__name__', '') == '<lambda>' and 'pending_page' in body.__code__.co_names:
            raise RuntimeError('contention exhausted')
        return run(body)

    monkeypatch.setattr(store, 'run', contended)
    with caplog.at_level(logging.WARNING):
        assert merge.commit_next('owner', NOW + 1) is None
    assert 'outcome=gone_head_probe_retry' in caplog.text
    monkeypatch.setattr(store, 'run', run)
    assert merge.commit_next('owner', NOW + 2)['gone_head_skip'] is True


def test_on_the_skip_reads_only_the_rows_ahead_inside_the_commit(monkeypatch):
    # The commit transaction itself issues no page query: a later unit still on a GPU is never read by it.
    on(monkeypatch, SKIP)
    store, merge = world(units=('first', 'later'))
    ready(store, 'first')
    pages = []
    run = store.run

    def spy(body):
        def wrapped(tx):
            page = tx.pending_page

            def counted(key, limit):
                pages.append(limit)
                return page(key, limit)

            tx.pending_page = counted
            return body(tx)

        return run(wrapped)

    monkeypatch.setattr(store, 'run', spy)
    assert merge.commit_next('owner', NOW + 1)['segment_id'] == 'first'
    # Exactly one page of pending rows is read, by the probe; the commit transaction reads none.
    assert pages == [GONE_HEAD_PAGE_ROWS + 1]


def test_on_more_gone_units_than_one_page_keeps_the_wait(monkeypatch):
    on(monkeypatch, SKIP)
    store, merge = world(heads=(DEAD,) * (GONE_HEAD_PAGE_ROWS + 1))
    ready(store, 'first')
    assert merge.commit_next('owner', NOW + 1) is None
    assert merge.commit_next('owner', NOW + W)['head_wait_bypass'] is True


def test_on_another_owner_is_untouched(monkeypatch):
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda name, uid: name == SKIP and uid == 'someone-else')
    store, merge = world()
    ready(store, 'first')
    assert merge.commit_next('owner', NOW + 1) is None
    assert merge.commit_next('owner', NOW + W)['head_wait_bypass'] is True


def test_on_the_skip_is_counted_by_reason_and_source(monkeypatch):
    on(monkeypatch, SKIP)
    counter = merge_wait.GONE_SKIPS.labels('dead', 'ordered_merge')
    before = counter._value.get()
    store, merge = world()
    ready(store, 'first')
    merge.commit_next('owner', NOW + 1)
    assert counter._value.get() == before + 1


# --- rule on: fresh results behind a catch-up head (the fresh-first path) ---------------------------


def fresh_world(monkeypatch, fresh_heads, gate):
    """A catch-up row heads the owner at the depth cap; fresh rows queue behind earlier fresh rows."""
    monkeypatch.setenv('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', 'true' if gate else 'false')
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('backlog', owner='owner', capture=1), NOW - 7200)
    store.rows['jobs', 'backlog'].update(fresh_capture=False)
    for index, head in enumerate(fresh_heads):
        sid = f'head-{index}'
        queue.enqueue(item(sid, owner='owner', capture=100 + index), head.get('enqueued_at', NOW - 30))
        store.rows['jobs', sid].update(fresh_capture=True, **head)
    queue.enqueue(item('new', owner='owner', capture=NOW - 20), NOW)
    store.rows['jobs', 'new'].update(fresh_capture=True)
    ready(store, 'new')
    return store, OrderedMerge(store, head_wait_seconds=W, catch_up_depth=1)


@pytest.mark.parametrize('gate', [True, False])
def test_off_a_fresh_result_waits_behind_an_unready_fresh_row(monkeypatch, gate):
    store, merge = fresh_world(monkeypatch, (DEAD,), gate)
    assert merge.commit_next('owner', NOW + 1) is None
    entry = merge.commit_next('owner', NOW + W)
    assert entry['segment_id'] == 'new' and entry['head_wait_bypass'] is True


@pytest.mark.parametrize('gate', [True, False])
@pytest.mark.parametrize('name', sorted(GONE_HEADS))
def test_on_a_fresh_result_skips_gone_fresh_rows(monkeypatch, gate, name, caplog):
    on(monkeypatch, SKIP)
    store, merge = fresh_world(monkeypatch, (GONE_HEADS[name], DEAD), gate)
    with caplog.at_level(logging.INFO):
        entry = merge.commit_next('owner', NOW + 1)
    assert entry['segment_id'] == 'new' and entry['gone_head_skip'] is True
    assert entry['fresh_first'] is True and 'head_wait_bypass' not in entry
    assert 'outcome=gone_head_skip' in caplog.text and 'outcome=head_wait_bypass' not in caplog.text
    assert store.rows['jobs', 'backlog']['merge_pending'] is True


@pytest.mark.parametrize('gate', [True, False])
def test_on_a_fresh_result_waits_when_one_earlier_fresh_row_may_arrive(monkeypatch, gate):
    on(monkeypatch, SKIP)
    store, merge = fresh_world(monkeypatch, (DEAD, LIVE_HEADS['on_a_gpu_now']), gate)
    assert merge.commit_next('owner', NOW + 1) is None
    assert merge.commit_next('owner', NOW + W)['head_wait_bypass'] is True


@pytest.mark.parametrize('gate', [True, False])
def test_on_a_gone_first_row_changes_nothing_when_the_skip_does_not_apply(monkeypatch, gate):
    """Earlier fresh rows: one dead, one on a GPU now, behind a catch-up head held at the depth cap.
    ``new`` is ready for 10 s and a later result for 70 s. The skip does not apply (the unit on a GPU
    may arrive), so the commit must be the one made with the rule off, by the same path: a gone first
    row must not send the transactional gate's refusal to the wait-based pick of the probe."""

    def at_ten_seconds(skip):
        on(monkeypatch, *((SKIP,) if skip else ()))
        store, merge = fresh_world(monkeypatch, (DEAD, LIVE_HEADS['on_a_gpu_now']), gate)
        Scheduler(store).enqueue(item('later', owner='owner', capture=NOW - 10), NOW - 80)
        store.rows['jobs', 'later'].update(fresh_capture=True)
        ready(store, 'later', at=NOW - 60)
        store.rows['owners', owner_key('owner')] = {'log_sequence': 1}  # one row not yet projected
        entry = merge.commit_next('owner', NOW + 10)
        marks = ('head_wait_bypass', 'gone_head_skip', 'fresh_first', 'late_capture')
        return entry and (entry['segment_id'], {mark for mark in marks if entry.get(mark)})

    assert at_ten_seconds(True) == at_ten_seconds(False)


def test_on_the_fresh_commit_transaction_rechecks_every_passed_row(monkeypatch):
    on(monkeypatch, SKIP)
    store, merge = fresh_world(monkeypatch, (AGED_QUEUED,), gate=False)
    page = store.fresh_pending

    def leased_meanwhile(key, limit):
        rows = page(key, limit)
        store.rows['jobs', 'head-0'].update(state='leased', lease_until=NOW + 300)
        return rows

    monkeypatch.setattr(store, 'fresh_pending', leased_meanwhile)
    assert merge.commit_next('owner', NOW + 1) is None
    assert store.rows['jobs', 'new']['state'] == 'result_ready'


def test_on_a_full_probe_page_of_gone_rows_keeps_the_wait(monkeypatch):
    on(monkeypatch, SKIP)
    store, merge = fresh_world(monkeypatch, (DEAD,) * FRESH_PROBE_ROWS, gate=True)
    assert merge.commit_next('owner', NOW + 1) is None
    assert merge.commit_next('owner', NOW + W)['segment_id'] == 'new'


# --- the head-wait timer: when the wait ends ---------------------------------------------------------


def test_timer_rule_notes_when_the_wait_ends(monkeypatch):
    on(monkeypatch, TIMER)
    store, merge = world(heads=(LIVE_HEADS['on_a_gpu_now'],))
    ready(store, 'first', NOW - 20)
    assert merge.commit_next('owner', NOW) is None
    assert merge.wait_due('owner') == NOW - 20 + W
    assert merge.wait_due('owner') is None  # Taken once.


def test_timer_rule_notes_the_longest_waiting_result(monkeypatch):
    on(monkeypatch, TIMER)
    store, merge = world(heads=(LIVE_HEADS['on_a_gpu_now'],), units=('a', 'b'))
    ready(store, 'b', NOW - 50)
    ready(store, 'a', NOW - 10)
    assert merge.commit_next('owner', NOW) is None
    assert merge.wait_due('owner') == NOW - 50 + W


@pytest.mark.parametrize('gate', [True, False])
def test_timer_rule_notes_a_fresh_result_waiting_behind_a_fresh_row(monkeypatch, gate):
    on(monkeypatch, TIMER)
    store, merge = fresh_world(monkeypatch, (LIVE_HEADS['on_a_gpu_now'],), gate)
    assert merge.commit_next('owner', NOW + 1) is None
    assert merge.wait_due('owner') == NOW + W


def test_timer_rule_notes_nothing_when_nothing_is_ready(monkeypatch):
    on(monkeypatch, TIMER)
    store, merge = world()
    assert merge.commit_next('owner', NOW) is None
    assert merge.wait_due('owner') is None


def test_timer_rule_forgets_the_wait_once_the_owner_commits(monkeypatch):
    on(monkeypatch, TIMER)
    store, merge = world(heads=(LIVE_HEADS['on_a_gpu_now'],))
    ready(store, 'first')
    assert merge.commit_next('owner', NOW + 1) is None
    assert merge.commit_next('owner', NOW + W)['segment_id'] == 'first'
    assert merge.wait_due('owner') is None


def test_timer_rule_notes_nothing_in_strict_order(monkeypatch):
    on(monkeypatch, TIMER)
    store, merge = world(wait=0)
    ready(store, 'first')
    assert merge.commit_next('owner', NOW + 5) is None
    assert merge.wait_due('owner') is None


def test_timer_rule_keeps_a_bounded_table(monkeypatch):
    on(monkeypatch, TIMER)
    merge = OrderedMerge(MemoryStore(), head_wait_seconds=W)
    for index in range(WAIT_DUE_TRACKED + 10):
        merge._note_wait(f'owner-{index}', NOW)
    assert len(merge._wait_due) == WAIT_DUE_TRACKED
    assert merge.wait_due('owner-0') is None and merge.wait_due(f'owner-{WAIT_DUE_TRACKED + 9}') == NOW


def test_both_rules_a_skip_leaves_no_timer(monkeypatch):
    on(monkeypatch, TIMER, SKIP)
    store, merge = world()
    ready(store, 'first')
    assert merge.commit_next('owner', NOW + 1)['gone_head_skip'] is True
    assert merge.wait_due('owner') is None


# --- WaitTimers ---------------------------------------------------------------------------------------


class Sleeper:
    """asyncio.sleep stand-in: records the delay and returns when released."""

    def __init__(self):
        self.delays = []
        self.release = asyncio.Event()

    async def __call__(self, seconds):
        self.delays.append(seconds)
        await self.release.wait()


def test_timers_drain_the_owner_once_when_its_wait_ends():
    async def scenario():
        drained, sleeper = [], Sleeper()

        async def drain(owner):
            drained.append(owner)

        timers = WaitTimers(drain, clock=lambda: NOW, sleep=sleeper, margin=1.0, spread=lambda: 0.0)
        assert timers.arm('owner', NOW + 40) is True
        assert timers.arm('owner', NOW + 55) is False  # One timer per owner.
        await asyncio.sleep(0)
        assert sleeper.delays == [41.0] and drained == [] and len(timers) == 1
        sleeper.release.set()
        await asyncio.sleep(0.01)
        assert drained == ['owner'] and len(timers) == 0
        assert timers.arm('owner', NOW - 5) is True  # A past instant still waits the margin.
        await asyncio.sleep(0.01)
        assert sleeper.delays[-1] == 1.0 and drained == ['owner', 'owner']

    asyncio.run(scenario())


def test_timers_let_the_drain_set_the_next_timer():
    async def scenario():
        sleeper = Sleeper()
        sleeper.release.set()
        armed = []

        async def drain(owner):
            armed.append(timers.arm(owner, NOW + 60) if len(armed) < 2 else None)

        timers = WaitTimers(drain, clock=lambda: NOW, sleep=sleeper, spread=lambda: 0.0)
        timers.arm('owner', NOW)
        await asyncio.sleep(0.02)
        assert armed == [True, True, None]

    asyncio.run(scenario())


def test_timers_are_bounded_and_a_failed_drain_is_swallowed():
    async def scenario():
        sleeper = Sleeper()

        async def drain(owner):
            raise RuntimeError('store unavailable')

        timers = WaitTimers(drain, max_owners=2, clock=lambda: NOW, sleep=sleeper, spread=lambda: 0.0, retry_delays=())
        assert [timers.arm(owner, NOW) for owner in ('a', 'b', 'c')] == [True, True, False]
        assert timers.arm('', NOW) is False
        sleeper.release.set()
        await asyncio.sleep(0.01)
        assert len(timers) == 0  # Both drains raised and neither escaped.

    asyncio.run(scenario())


def test_timers_retry_a_failed_drain_then_give_up():
    async def scenario():
        sleeper = Sleeper()
        sleeper.release.set()
        calls = []

        async def drain(owner):
            calls.append(owner)
            raise RuntimeError('contention exhausted')

        errors = merge_wait.TIMERS.labels('error')._value.get()
        retried = merge_wait.TIMERS.labels('retried')._value.get()
        timers = WaitTimers(drain, clock=lambda: NOW, sleep=sleeper, spread=lambda: 0.0, retry_delays=(2.0, 5.0))
        timers.arm('owner', NOW)
        await asyncio.sleep(0.02)
        assert calls == ['owner'] * 3 and len(timers) == 0  # The first try and one after each delay.
        assert sleeper.delays == [1.0, 2.0, 5.0]
        assert merge_wait.TIMERS.labels('retried')._value.get() == retried + 2
        assert merge_wait.TIMERS.labels('error')._value.get() == errors + 1

    asyncio.run(scenario())


def test_timers_a_retry_takes_over_its_own_slot_when_the_table_is_full():
    async def scenario():
        sleeper = Sleeper()
        sleeper.release.set()
        calls = []

        async def drain(owner):
            calls.append(owner)
            if len(calls) == 1:
                raise RuntimeError('contention exhausted')

        dropped = merge_wait.TIMERS.labels('dropped_full')._value.get()
        timers = WaitTimers(drain, max_owners=1, clock=lambda: NOW, sleep=sleeper, spread=lambda: 0.0)
        assert timers.arm('owner', NOW) is True
        await asyncio.sleep(0.02)
        assert calls == ['owner', 'owner'] and len(timers) == 0  # The retry ran although the table holds one.
        assert merge_wait.TIMERS.labels('dropped_full')._value.get() == dropped

    asyncio.run(scenario())


def test_timers_do_not_retry_a_privacy_fence():
    async def scenario():
        sleeper = Sleeper()
        sleeper.release.set()
        calls = []

        async def drain(owner):
            calls.append(owner)
            raise BatchPrivacyBlocked('fenced')

        timers = WaitTimers(drain, clock=lambda: NOW, sleep=sleeper, spread=lambda: 0.0, retry_delays=(2.0, 5.0))
        timers.arm('owner', NOW)
        await asyncio.sleep(0.02)
        assert calls == ['owner'] and len(timers) == 0  # It would refuse again every time.

    asyncio.run(scenario())


def test_timers_past_their_sleep_still_count_and_are_cancelled_on_close():
    async def scenario():
        sleeper = Sleeper()
        sleeper.release.set()
        entered, hold, cancelled = [], asyncio.Event(), []

        async def drain(owner):
            entered.append(owner)
            try:
                await hold.wait()
            except asyncio.CancelledError:
                cancelled.append(owner)
                raise

        timers = WaitTimers(drain, max_owners=3, concurrency=1, clock=lambda: NOW, sleep=sleeper, spread=lambda: 0.0)
        assert [timers.arm(owner, NOW) for owner in ('a', 'b', 'c')] == [True, True, True]
        await asyncio.sleep(0.01)
        # One drains, two wait for the slot: none sleeps any more, and all three still hold the bound.
        assert entered == ['a'] and len(timers) == 0
        assert timers.arm('d', NOW) is False
        await timers.close()
        assert cancelled == ['a'] and entered == ['a']  # The two waiting never drained.

    asyncio.run(scenario())


def test_timers_a_retry_that_succeeds_ends_the_chain():
    async def scenario():
        sleeper = Sleeper()
        sleeper.release.set()
        calls = []

        async def drain(owner):
            calls.append(owner)
            if len(calls) == 1:
                raise RuntimeError('contention exhausted')

        timers = WaitTimers(drain, clock=lambda: NOW, sleep=sleeper, spread=lambda: 0.0)
        timers.arm('owner', NOW)
        await asyncio.sleep(0.02)
        assert calls == ['owner', 'owner'] and len(timers) == 0

    asyncio.run(scenario())


def test_timers_run_a_bounded_number_of_drains_at_once_and_spread_their_start():
    async def scenario():
        running, peak, hold = [], [], asyncio.Event()

        async def drain(owner):
            running.append(owner)
            peak.append(len(running))
            await hold.wait()
            running.remove(owner)

        sleeper = Sleeper()
        offsets = iter([0.0, 0.5, 1.5, 0.25])
        timers = WaitTimers(drain, concurrency=2, clock=lambda: NOW, sleep=sleeper, spread=lambda: next(offsets))
        for owner in ('a', 'b', 'c', 'd'):
            timers.arm(owner, NOW + 10)
        await asyncio.sleep(0)
        assert sleeper.delays == [11.0, 11.5, 12.5, 11.25]  # Not the same instant.
        sleeper.release.set()
        await asyncio.sleep(0.01)
        assert len(running) == 2  # Two drain, two wait their turn.
        hold.set()
        await asyncio.sleep(0.01)
        assert running == [] and max(peak) == 2 and len(peak) == 4

    asyncio.run(scenario())


def test_timers_close_cancels_what_is_pending():
    async def scenario():
        drained, sleeper = [], Sleeper()

        async def drain(owner):
            drained.append(owner)

        timers = WaitTimers(drain, clock=lambda: NOW, sleep=sleeper, spread=lambda: 0.0)
        timers.arm('owner', NOW + 30)
        await asyncio.sleep(0)
        await timers.close()
        assert len(timers) == 0 and drained == []
        assert timers.arm('owner', NOW) is False  # Closed.

    asyncio.run(scenario())


# --- the worker pump --------------------------------------------------------------------------------


class Worker:
    def process_batch(self, items):
        return [WorkResult(v.segment_id, f'gs://r/{v.segment_id}') for v in items]


def pump_world(monkeypatch, rules):
    """A young unready unit of the owner (on another GPU), then one unit this pump transcribes."""
    on(monkeypatch, *rules) if rules else None
    store = MemoryStore()
    queue = Scheduler(store)
    start = time.time()
    queue.enqueue(item('elsewhere', owner='owner', capture=1), start)
    assert [lease.item.segment_id for lease in queue.pull(start, 1)] == ['elsewhere']  # Another worker has it.
    store.rows['jobs', 'elsewhere'].update(fresh_capture=True)
    queue.enqueue(item('mine', owner='owner', capture=2), start)
    store.rows['jobs', 'mine'].update(fresh_capture=True)
    merge = OrderedMerge(store, head_wait_seconds=0.3, commit_source='gpu_pump')
    pump = Pump(queue, Worker(), merge=merge, capacity=lambda: PoolCapacity(time.time(), 8))
    pump._wait_timers = WaitTimers(pump.drain_owner, margin=0.05, spread=lambda: 0.0)
    return store, pump


def test_pump_off_a_waiting_result_is_not_retried_when_its_wait_ends(monkeypatch):
    async def scenario():
        store, pump = pump_world(monkeypatch, ())
        assert await pump.run_once(maintain=False) == 1
        assert store.rows['jobs', 'mine']['state'] == 'result_ready' and len(pump._wait_timers) == 0
        await asyncio.sleep(0.6)
        assert store.rows['jobs', 'mine']['state'] == 'result_ready'  # Nothing came back for it.

    asyncio.run(scenario())


def test_pump_on_a_waiting_result_commits_when_its_wait_ends(monkeypatch):
    async def scenario():
        store, pump = pump_world(monkeypatch, (TIMER,))
        committed = []
        pump.on_committed = committed.append
        assert await pump.run_once(maintain=False) == 1
        assert store.rows['jobs', 'mine']['state'] == 'result_ready' and len(pump._wait_timers) == 1
        await asyncio.sleep(0.6)
        assert store.rows['jobs', 'mine']['state'] == 'committed'
        assert [entry['segment_id'] for entry in committed] == ['mine']
        assert committed[0]['head_wait_bypass'] is True  # The same rule decided it, only on time.
        assert len(pump._wait_timers) == 0
        await pump._wait_timers.close()

    asyncio.run(scenario())


@pytest.mark.parametrize('rules, retried', [((), False), ((TIMER,), True)])
def test_pump_a_drain_that_failed_after_publication_is_tried_once_more(monkeypatch, rules, retried):
    async def scenario():
        store, pump = pump_world(monkeypatch, rules)
        store.rows['jobs', 'elsewhere'].update(state='result_ready', ready_at=time.time(), result={})  # No head.
        monkeypatch.setattr('utils.batch_pipeline.pump.DRAIN_RETRY_SECONDS', 0.1)
        original, calls = pump.merge.commit_next, []

        def contended_once(owner_id, now):
            calls.append(owner_id)
            if len(calls) == 1:
                raise RuntimeError('contention exhausted')
            return original(owner_id, now)

        pump.merge.commit_next = contended_once
        store.rows['jobs', 'elsewhere'].update(merge_pending=False)  # Only this pump's unit is pending.
        assert await pump.run_once(maintain=False) == 1
        assert store.rows['jobs', 'mine']['state'] == 'result_ready' and len(pump._wait_timers) == int(retried)
        await asyncio.sleep(0.5)
        assert (store.rows['jobs', 'mine']['state'] == 'committed') is retried
        await pump._wait_timers.close()

    asyncio.run(scenario())


def test_pump_a_drain_refused_by_a_privacy_fence_gets_no_timer(monkeypatch):
    async def scenario():
        store, pump = pump_world(monkeypatch, (TIMER,))

        def fenced(owner_id, now):
            raise BatchPrivacyBlocked('fenced')

        pump.merge.commit_next = fenced
        assert await pump.run_once(maintain=False) == 1
        assert len(pump._wait_timers) == 0
        await pump._wait_timers.close()

    asyncio.run(scenario())


def test_pump_an_owner_already_re_offered_every_pass_gets_no_timer(monkeypatch):
    async def scenario():
        store, pump = pump_world(monkeypatch, (TIMER,))
        original = pump.merge.commit_next

        def held_at_depth(owner_id, now):
            entry = original(owner_id, now)
            pump.merge.held_owners.add(owner_id)  # As the merge marks an owner at the projection depth cap.
            return entry

        pump.merge.commit_next = held_at_depth
        assert await pump.run_once(maintain=False) == 1
        assert len(pump._wait_timers) == 0  # Maintenance re-offers it each pass.
        pump.merge.commit_next = original
        pump.merge.held_owners.discard('owner')
        await pump.drain_owner('owner')  # The pass that finds it no longer held sets the timer.
        assert len(pump._wait_timers) == 1
        await pump._wait_timers.close()

    asyncio.run(scenario())


def test_pump_stop_cancels_pending_timers(monkeypatch):
    async def scenario():
        store, pump = pump_world(monkeypatch, (TIMER,))
        pump._wait_timers = WaitTimers(pump.drain_owner, margin=30.0, spread=lambda: 0.0)
        await pump.run_once(maintain=False)
        assert len(pump._wait_timers) == 1
        stop = asyncio.Event()
        stop.set()
        await pump.run(stop)
        assert len(pump._wait_timers) == 0 and store.rows['jobs', 'mine']['state'] == 'result_ready'

    asyncio.run(scenario())


# --- one rule switches both parts -------------------------------------------------------------------


def test_rule_commit_wake_switches_the_timer_and_the_skip_together(monkeypatch):
    assert not merge_wait.timer_on('owner') and not merge_wait.skip_on('owner')
    admitted = {(reliability_experiments.COMMIT_WAKE_FLAG_KEY, 'owner')}
    monkeypatch.setattr(reliability_experiments, '_resolver', lambda name, uid: (name, uid) in admitted)
    assert merge_wait.timer_on('owner') and merge_wait.skip_on('owner')
    assert not merge_wait.timer_on('someone-else') and not merge_wait.skip_on('someone-else')


def test_with_the_rule_on_a_gone_head_is_skipped_and_a_live_head_gets_the_timer(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, reliability_experiments.COMMIT_WAKE_FLAG_KEY)
    store, merge = world(heads=(DEAD,))
    ready(store, 'first')
    entry = merge.commit_next('owner', NOW)
    assert entry is not None and entry['gone_head_skip'] is True
    store, merge = world(heads=(LIVE_HEADS['on_a_gpu_now'],))
    ready(store, 'first')
    assert merge.commit_next('owner', NOW) is None
    assert merge.wait_due('owner') == NOW + W
