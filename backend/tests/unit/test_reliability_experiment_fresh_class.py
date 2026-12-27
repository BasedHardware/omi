"""Experiment ``fresh_class_for_new_audio``: a just-recorded phone upload is served with the fresh class.

Production 2026-11-30, weekday peak: 97% of just-recorded phone uploads were filed in the ``backfill`` sync lane
(no server capture proof) and so queued as RECENT. They waited a median 154 s for a GPU worker (90th percentile
20 minutes); the few that had the fresh class waited 6 s.

Off (the default) nothing is read and every row is written as before. On, such an upload's new GPU units carry
``priority`` 0 and ``admitted_priority`` 1: the scheduler serves them first, everything else still reads the
class they were admitted with. A promotion ends at the first requeue and pauses while the fresh ring is queued.
"""

import inspect
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

from scripts.check_prometheus_gmp_keep import effective_rules
from config import reliability_experiments
from config.batch_pipeline import FRESH_CAPTURE_LAG_SECONDS, Priority, priority_for
from config.policy import BatchUnitPolicy
from database import batch_pipeline_allowance_hold as allowance_hold
from database import batch_pipeline_projection
from database import batch_pipeline_upload_metrics as upload_metrics
from database.batch_pipeline_intake import admit
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, colliding_owner, item
from utils.batch_pipeline import admission, capture_latency, fresh_class, intake
from utils.batch_pipeline.artifacts import ProtectionContext
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.scheduler import Scheduler, owner_key, stored_identity
from utils.stt import batch_language
from utils.sync import legacy_dark

BACKEND = Path(__file__).resolve().parents[2]
EXPERIMENT = 'fresh_class_for_new_audio'
NOW = 100_000_000.0
FRESH, RECENT, DEEP = int(Priority.FRESH), int(Priority.RECENT), int(Priority.DEEP)


@pytest.fixture(autouse=True)
def legacy_experiment(monkeypatch):
    # Exercise the original capped experiment on rollback. The uncapped
    # default and durable retry class are covered by test_batch_ambient.
    monkeypatch.setenv('BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED', 'false')


class Counting:
    """A store that only answers the capacity count, and remembers how often it was asked."""

    def __init__(self, waiting=0):
        self.waiting = waiting
        self.calls = []

    def ready_for_capacity(self, priority, now, cap=None):
        self.calls.append((priority, now))
        if isinstance(self.waiting, Exception):
            raise self.waiting
        return self.waiting


@pytest.fixture
def experiment(monkeypatch):
    def set_state(on: bool) -> None:
        if on:
            monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
        else:
            monkeypatch.delenv(reliability_experiments.ENV, raising=False)

    set_state(False)
    return set_state


@pytest.fixture
def outcomes(monkeypatch):
    seen = []
    for outcome in fresh_class.OUTCOMES:
        monkeypatch.setattr(fresh_class.PROMOTIONS.labels(outcome), 'inc', lambda outcome=outcome: seen.append(outcome))
    return seen


def decide(store, *, lane='backfill', age=60.0, admitted=RECENT, now=NOW, gate=None, uid='owner'):
    return fresh_class.service_priority(
        store, uid, lane=lane, recording_age_seconds=age, admitted=admitted, now=now, gate=gate or fresh_class.Gate()
    )


# --- who qualifies -----------------------------------------------------------------------------


def test_the_bar_is_the_fresh_lanes_own_ten_minutes():
    assert FRESH_CAPTURE_LAG_SECONDS == 600.0
    assert fresh_class.EXPERIMENT == EXPERIMENT and EXPERIMENT in reliability_experiments.EXPERIMENTS


@pytest.mark.parametrize('age', [0, 0.0, 59.9, 600, 600.0])
def test_a_backfill_lane_upload_inside_the_bar_qualifies(age):
    assert priority_for('backfill', age) == Priority.RECENT  # the class it is admitted with, unchanged
    assert fresh_class.qualifies('backfill', age, RECENT)


@pytest.mark.parametrize(
    'lane, age, admitted',
    [
        ('backfill', 600.1, RECENT),  # older than the bar
        ('backfill', 6 * 3600, RECENT),
        ('backfill', None, DEEP),  # a clamped or estimated capture clock gives no age and is admitted deep
        ('backfill', None, RECENT),
        ('backfill', float('nan'), RECENT),
        ('backfill', float('inf'), RECENT),
        ('backfill', -1, RECENT),
        ('backfill', True, RECENT),
        ('backfill', '60', RECENT),
        ('backfill', 60, DEEP),
        ('backfill', 60, FRESH),
        ('fresh', 60, FRESH),  # already fresh
        ('fresh', 3600, RECENT),  # fresh-lane catch-up was lowered on purpose (fresh_gpu_priority_enabled)
        ('other', 60, RECENT),
    ],
)
def test_everything_else_does_not(lane, age, admitted):
    assert not fresh_class.qualifies(lane, age, admitted)


@pytest.mark.parametrize('age', [600.1, 601, 900, 6 * 3600, 7 * 86400])
def test_a_backfill_lane_upload_whose_oldest_file_began_before_the_bar_is_past_it(age):
    assert priority_for('backfill', age) == Priority.RECENT
    assert fresh_class.past_the_bar('backfill', age, RECENT) and not fresh_class.qualifies('backfill', age, RECENT)


@pytest.mark.parametrize(
    'lane, age, admitted',
    [
        ('backfill', 600, RECENT),  # inside the bar: the whole upload is promoted instead
        ('backfill', None, DEEP),
        ('backfill', None, RECENT),
        ('backfill', float('nan'), RECENT),
        ('backfill', float('inf'), RECENT),
        ('backfill', True, RECENT),
        ('backfill', '900', RECENT),
        ('backfill', 8 * 86400, DEEP),  # older than a week is admitted deep and stays there
        ('backfill', 900, FRESH),
        ('fresh', 900, RECENT),
        ('other', 900, RECENT),
    ],
)
def test_no_other_upload_is_past_the_bar(lane, age, admitted):
    assert not fresh_class.past_the_bar(lane, age, admitted)


@pytest.mark.parametrize(
    'ended_ago, trust, expected',
    [
        (0, None, True),
        (12.5, None, True),
        (600, None, True),
        (600.1, None, False),
        (3600, None, False),
        (-1, None, False),  # an end after the admission clock proves no age
        (12.5, 'untrusted', False),
    ],
)
def test_a_unit_is_inside_the_bar_by_the_end_of_its_own_audio(ended_ago, trust, expected):
    work = replace(unit('a', 'talking-now', capture=NOW - ended_ago - 10), capture_time_trust=trust)
    assert fresh_class.ended_inside_bar(work, NOW) is expected


@pytest.mark.parametrize('work, now', [('a', NOW), (None, NOW), (SimpleNamespace(capture_at=NOW), NOW)])
def test_a_unit_without_a_readable_end_is_not_inside_the_bar(work, now):
    assert fresh_class.ended_inside_bar(work, now) is False
    assert fresh_class.ended_inside_bar(unit('a', 'talking-now'), None) is False


# --- the decision ------------------------------------------------------------------------------


def test_off_nothing_is_read_counted_or_changed(experiment, outcomes):
    store = Counting()
    assert decide(store) is None
    assert store.calls == [] and outcomes == []


def test_on_a_qualifying_upload_is_served_fresh(experiment, outcomes):
    experiment(True)
    store = Counting(waiting=40)
    assert decide(store) is Priority.FRESH
    assert store.calls == [(FRESH, NOW)] and outcomes == ['promoted']


def test_on_an_upload_that_does_not_qualify_reads_nothing(experiment, outcomes):
    experiment(True)
    store = Counting()
    assert decide(store, age=601) is None
    assert decide(store, lane='fresh', admitted=FRESH) is None
    assert store.calls == [] and outcomes == []


def decide_units(store, works, *, age=900.0, lane='backfill', admitted=RECENT, accepted_at=NOW, uid='owner'):
    return fresh_class.fresh_unit_priority(
        store,
        uid,
        works,
        accepted_at,
        lane=lane,
        recording_age_seconds=age,
        admitted=admitted,
        now=NOW,
        gate=fresh_class.Gate(),
    )


def test_on_an_upload_past_the_bar_with_a_unit_that_just_ended_serves_such_units_fresh(experiment, outcomes):
    experiment(True)
    store = Counting()
    # One fifteen-minute file: its first units ended long ago, its last one seconds ago.
    works = [unit('first', 'owner', capture=NOW - 900), unit('last', 'owner', capture=NOW - 20)]
    assert decide_units(store, works) is Priority.FRESH
    assert len(store.calls) == 1 and outcomes == ['promoted']


def test_on_an_upload_past_the_bar_without_such_a_unit_reads_nothing(experiment, outcomes):
    experiment(True)
    store = Counting()
    assert decide_units(store, [unit('old', 'owner', capture=NOW - 3600)]) is None
    assert decide_units(store, []) is None and decide_units(store, 'items') is None
    # An upload inside the bar is the whole-upload decision's, never this one's.
    assert decide_units(store, [unit('new', 'owner', capture=NOW - 20)], age=60) is None
    assert decide_units(store, [unit('new', 'owner', capture=NOW - 20)], age=None) is None
    assert store.calls == [] and outcomes == []


def test_the_units_of_an_upload_past_the_bar_obey_the_same_switch_and_the_same_pause(experiment, outcomes):
    works = [unit('last', 'owner', capture=NOW - 20)]
    store = Counting()
    assert decide_units(store, works) is None and store.calls == [] and outcomes == []  # off
    experiment(True)
    assert decide_units(Counting(fresh_class.MAX_READY_UNITS), works) is None
    assert decide_units(Counting(RuntimeError('gs://bucket/path')), works) is None
    assert outcomes == ['paused', 'unavailable']


def test_the_rule_follows_the_account(experiment, monkeypatch, outcomes):
    monkeypatch.setattr(
        reliability_experiments, '_resolver', lambda name, uid: name == EXPERIMENT and uid == 'admitted'
    )
    store = Counting()
    assert decide(store, uid='admitted') is Priority.FRESH
    assert decide(store, uid='other') is None
    assert outcomes == ['promoted']


def test_promotion_pauses_while_the_fresh_ring_holds_a_queue_and_resumes_under_half(experiment, outcomes):
    experiment(True)
    store, gate = Counting(), fresh_class.Gate(limit=600)
    step = fresh_class.REFRESH_SECONDS
    answers = []
    for tick, waiting in enumerate([599, 600, 450, 300, 299, 599]):
        store.waiting = waiting
        answers.append(decide(store, now=NOW + tick * step, gate=gate))
    # Closes at the limit, stays closed until under half of it, then the full limit applies again.
    assert answers == [Priority.FRESH, None, None, None, Priority.FRESH, Priority.FRESH]
    assert outcomes == ['promoted', 'paused', 'paused', 'paused', 'promoted', 'promoted']


def test_one_count_per_refresh_window_per_process(experiment):
    experiment(True)
    store, gate = Counting(), fresh_class.Gate()
    for seconds in (0, 1, 29.9):
        assert decide(store, now=NOW + seconds, gate=gate) is Priority.FRESH
    assert len(store.calls) == 1
    assert decide(store, now=NOW + fresh_class.REFRESH_SECONDS, gate=gate) is Priority.FRESH
    assert len(store.calls) == 2


def test_a_caller_arriving_during_a_count_gets_the_previous_answer_not_a_second_query(experiment):
    experiment(True)
    gate = fresh_class.Gate()
    inner = []

    class Reentrant(Counting):
        def ready_for_capacity(self, priority, now, cap=None):
            inner.append(gate.open(self, now))  # another request thread, while this count is in flight
            return super().ready_for_capacity(priority, now)

    store = Reentrant()
    assert decide(store, gate=gate) is Priority.FRESH
    assert inner == [None] and len(store.calls) == 1


@pytest.mark.parametrize('broken', [OSError('unavailable'), ValueError('nonnegative integer capacity count required')])
def test_an_unreadable_count_means_no_promotion_and_is_counted(experiment, outcomes, broken, caplog):
    experiment(True)
    store, gate = Counting(waiting=broken), fresh_class.Gate()
    assert decide(store, gate=gate) is None
    assert decide(store, now=NOW + 1, gate=gate) is None  # held for the window, not retried per upload
    assert len(store.calls) == 1 and outcomes == ['unavailable', 'unavailable']
    assert 'unavailable' not in caplog.text.replace('count_unavailable', '')  # no error text in the log line
    store.waiting = 0
    assert decide(store, now=NOW + fresh_class.REFRESH_SECONDS, gate=gate) is Priority.FRESH


def test_a_failed_count_does_not_forget_that_promotion_was_paused(experiment):
    experiment(True)
    store, gate = Counting(), fresh_class.Gate(limit=600)
    step = fresh_class.REFRESH_SECONDS
    answers = []
    for tick, waiting in enumerate([650, OSError('unavailable'), 500, 299]):
        store.waiting = waiting
        answers.append(decide(store, now=NOW + tick * step, gate=gate))
    # 500 is under the limit but not under half of it: still paused after the unreadable count in between.
    assert answers == [None, None, None, Priority.FRESH]


def test_a_count_that_does_not_come_back_stops_promotion_once_the_last_answer_is_two_windows_old(experiment):
    experiment(True)
    gate = fresh_class.Gate()
    late = []

    class Hung(Counting):
        def ready_for_capacity(self, priority, now, cap=None):
            if len(self.calls) == 1:  # the second count hangs; other request threads arrive meanwhile
                step = fresh_class.REFRESH_SECONDS
                late.extend(gate.open(self, now + offset) for offset in (1, step - 1, step, 10 * step))
            return super().ready_for_capacity(priority, now)

    store = Hung()
    assert decide(store, gate=gate) is Priority.FRESH
    decide(store, now=NOW + fresh_class.REFRESH_SECONDS, gate=gate)
    # The hung count started one window after the last answer; that answer is served for one window more.
    assert late == [True, True, None, None]


def test_a_clock_that_steps_back_does_not_trigger_a_second_count(experiment):
    experiment(True)
    store, gate = Counting(), fresh_class.Gate()
    assert decide(store, gate=gate) is Priority.FRESH
    assert decide(store, now=NOW - 5, gate=gate) is Priority.FRESH
    assert len(store.calls) == 1


def test_a_store_without_the_count_never_promotes_and_never_raises(experiment, outcomes):
    experiment(True)
    assert decide(object()) is None
    assert outcomes == ['unavailable']


def test_the_pause_limit_is_about_half_a_minute_of_peak_work():
    assert fresh_class.MAX_READY_UNITS == 600 and fresh_class.REFRESH_SECONDS == 30.0
    assert fresh_class._gate.limit == fresh_class.MAX_READY_UNITS


# --- the row the scheduler serves ----------------------------------------------------------------


def unit(segment, owner, *, capture=NOW - 100, priority=Priority.RECENT):
    return item(segment, owner=owner, capture=capture, duration=10, priority=priority, unit_kind='capture_span')


def promote(queue, work, now=NOW):
    return queue.store.run(lambda tx: Scheduler.enqueue_in_transaction(tx, work, now, service_priority=Priority.FRESH))


def row(store, segment):
    return store.rows['jobs', segment]


def test_a_promoted_unit_is_served_first_and_keeps_the_class_it_was_admitted_with():
    store = MemoryStore()
    queue = Scheduler(store)
    for index in range(3):
        queue.enqueue(unit(f'old-{index}', f'catching-up-{index}', capture=NOW - 86400), NOW - 50)
    assert promote(queue, unit('new', 'talking-now'))
    job = row(store, 'new')
    assert job['priority'] == FRESH and job['admitted_priority'] == RECENT
    assert store.rows['queues', f'{FRESH}_{owner_key("talking-now")}']['head'] == 'new'
    assert ('queues', f'{RECENT}_{owner_key("talking-now")}') not in store.rows
    # Admitted last, leased first.
    assert [lease.item.segment_id for lease in queue.pull(NOW, 1)] == ['new']
    assert stored_identity(row(store, 'new'))['priority'] == RECENT


def test_without_the_promotion_the_same_unit_waits_its_turn_in_the_recent_ring():
    store = MemoryStore()
    queue = Scheduler(store)
    # Owners on one scheduler shard share one ring, served in the order they joined it.
    other = colliding_owner('talking-now')
    queue.enqueue(unit('old', other, capture=NOW - 800), NOW - 50)
    queue.enqueue(unit('new', 'talking-now'), NOW)
    assert 'admitted_priority' not in row(store, 'new') and row(store, 'new')['priority'] == RECENT
    assert [lease.item.segment_id for lease in queue.pull(NOW, 1)] == ['old']


def test_with_it_the_same_unit_passes_the_owner_ahead_of_it_on_its_shard():
    store = MemoryStore()
    queue = Scheduler(store)
    other = colliding_owner('talking-now')
    queue.enqueue(unit('old', other, capture=NOW - 800), NOW - 50)
    promote(queue, unit('new', 'talking-now'))
    assert [lease.item.segment_id for lease in queue.pull(NOW, 2)] == ['new', 'old']


def test_a_repeat_admission_of_a_promoted_unit_is_recognised_as_the_same_work():
    store = MemoryStore()
    queue = Scheduler(store)
    work = unit('new', 'talking-now')
    assert promote(queue, work)
    assert promote(queue, work) is False
    assert queue.enqueue(work, NOW) is False  # the rule was switched off between two deliveries of one upload
    with pytest.raises(ValueError, match='different immutable work'):
        queue.enqueue(replace(work, priority=Priority.FRESH), NOW)
    assert row(store, 'new')['priority'] == FRESH and row(store, 'new')['admitted_priority'] == RECENT


@pytest.mark.parametrize(
    'admitted, service',
    [(Priority.FRESH, Priority.FRESH), (Priority.FRESH, Priority.RECENT), (Priority.RECENT, Priority.DEEP)],
)
def test_a_service_class_that_is_not_ahead_changes_nothing(admitted, service):
    store = MemoryStore()
    work = unit('same', 'owner', priority=admitted)
    store.run(lambda tx: Scheduler.enqueue_in_transaction(tx, work, NOW, service_priority=service))
    assert row(store, 'same')['priority'] == int(admitted) and 'admitted_priority' not in row(store, 'same')


def test_a_promoted_unit_that_fails_rejoins_as_recent():
    store = MemoryStore()
    queue = Scheduler(store)
    promote(queue, unit('new', 'talking-now'))
    (lease,) = queue.pull(NOW, 1)
    assert lease.item.priority == Priority.FRESH
    assert queue.fail('new', lease.token, NOW)
    assert row(store, 'new')['state'] == 'retry'
    due = row(store, 'new')['available_at']
    assert queue.recover(due, 10) == 1
    job = row(store, 'new')
    assert job['state'] == 'ready' and job['priority'] == RECENT and job['admitted_priority'] == RECENT
    assert store.rows['queues', f'{RECENT}_{owner_key("talking-now")}']['head'] == 'new'
    assert not store.rows['queues', f'{FRESH}_{owner_key("talking-now")}']['head']
    # It is still the same admitted work, and it is leased again from the recent ring.
    assert queue.enqueue(unit('new', 'talking-now'), due) is False
    assert [lease.item.priority for lease in queue.pull(due, 1)] == [Priority.RECENT]


def test_a_promoted_unit_whose_lease_expires_rejoins_as_recent():
    store = MemoryStore()
    queue = Scheduler(store)
    promote(queue, unit('new', 'talking-now'))
    (lease,) = queue.pull(NOW, 1)
    expired = lease.lease_until + 1
    queue.recover(expired, 10)  # the lease is given up: the row waits out its retry delay
    assert row(store, 'new')['state'] == 'retry'
    queue.recover(row(store, 'new')['available_at'], 10)
    assert row(store, 'new')['state'] == 'ready' and row(store, 'new')['priority'] == RECENT


def test_a_promoted_unit_released_from_an_allowance_hold_rejoins_as_recent():
    store = MemoryStore()
    queue = Scheduler(store)
    promote(queue, unit('new', 'talking-now'))
    held = dict(row(store, 'new'), state=allowance_hold.STATE, merge_pending=False)

    def release(tx):
        Scheduler.release_allowance_in_transaction(tx, held, NOW + 86400)

    store.rows['queues', f'{FRESH}_{owner_key("talking-now")}'].update(head='', tail='')
    store.run(release)
    assert row(store, 'new')['priority'] == RECENT
    assert store.rows['queues', f'{RECENT}_{owner_key("talking-now")}']['head'] == 'new'


def test_a_unit_parked_at_admission_is_never_promoted(monkeypatch):
    parked = []

    def park(tx, job, now, *, at_intake=False):
        parked.append(dict(job))
        tx.put('jobs', job['segment_id'], {**job, 'state': allowance_hold.STATE})
        return True

    monkeypatch.setattr(allowance_hold, 'park', park)
    store = MemoryStore()
    work = replace(unit('new', 'talking-now'), requires_compute_admission=True)
    store.run(
        lambda tx: Scheduler.enqueue_in_transaction(tx, work, NOW, park_allowance=True, service_priority=Priority.FRESH)
    )
    assert [job['priority'] for job in parked] == [RECENT]
    assert 'admitted_priority' not in row(store, 'new')
    assert not any(table == 'queues' for table, _ in store.rows)


def test_a_demoted_fresh_row_is_not_touched_by_the_requeue_rule():
    # The stale-merge-head path lowers a fresh row and keeps admitted_priority 0; a requeue must leave it lowered.
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(unit('aged', 'owner', priority=Priority.FRESH), NOW)
    (lease,) = queue.pull(NOW, 1)
    queue.fail('aged', lease.token, NOW)
    store.rows['jobs', 'aged'].update(priority=RECENT, admitted_priority=FRESH)
    queue.recover(row(store, 'aged')['available_at'], 10)
    assert row(store, 'aged')['priority'] == RECENT and row(store, 'aged')['admitted_priority'] == FRESH


# --- admission passes it to the GPU ring only ------------------------------------------------------


def binding_for(*segments, owner='talking-now'):
    return ProjectionBinding(owner, 'bp_job', 'content', tuple(segments))


def admit_upload(store, works, **kwargs):
    return admit(
        store,
        works,
        binding_for(*(work.segment_id for work in works)),
        NOW,
        namespace='batch_pipeline_test_fresh_class',
        policy=BatchUnitPolicy(batch_enabled=True, batch_percent=5),
        intake={'owner_id': 'talking-now', 'content_id': 'content', 'lane': 'backfill'},
        **kwargs,
    )


def test_admit_serves_every_unit_of_the_upload_in_the_class_it_is_given():
    store = MemoryStore()
    works = [replace(unit(name, 'talking-now'), privacy_generation=0) for name in ('a', 'b')]
    assert admit_upload(store, works, service_priority=Priority.FRESH)['outcome'] == 'batch'
    assert [(row(store, name)['priority'], row(store, name)['admitted_priority']) for name in 'ab'] == [(0, 1)] * 2
    # The lane the spending policy reads is as the upload route filed it.
    assert store.rows['intakes', 'bp_job']['lane'] == 'backfill'


def test_admit_serves_only_the_units_that_ended_inside_the_bar_in_the_class_of_an_upload_past_it():
    store = MemoryStore()
    works = [
        replace(unit('began', 'talking-now', capture=NOW - 900), privacy_generation=0),
        replace(unit('edge', 'talking-now', capture=NOW - 611), privacy_generation=0),  # ended 601 s ago
        replace(unit('ended', 'talking-now', capture=NOW - 20), privacy_generation=0),
        replace(unit('skewed', 'talking-now', capture=NOW + 5), privacy_generation=0),
    ]
    assert admit_upload(store, works, fresh_unit_priority=Priority.FRESH)['outcome'] == 'batch'
    for name in ('began', 'edge', 'skewed'):
        assert row(store, name)['priority'] == RECENT and 'admitted_priority' not in row(store, name)
    assert (row(store, 'ended')['priority'], row(store, 'ended')['admitted_priority']) == (FRESH, RECENT)
    assert store.rows['intakes', 'bp_job']['lane'] == 'backfill'
    # Served first although admitted last of its owner's units.
    assert [lease.item.segment_id for lease in Scheduler(store).pull(NOW, 1)] == ['ended']


def test_admit_counts_a_unit_served_by_its_own_end_under_that_rule(monkeypatch):
    seen = []
    monkeypatch.setattr(
        upload_metrics.PRIORITY_ASSIGNED,
        'labels',
        lambda rule, priority: SimpleNamespace(inc=lambda count=1: seen.append((rule, priority, count))),
    )
    works = [
        replace(unit('began', 'talking-now', capture=NOW - 900), privacy_generation=0),
        replace(unit('ended', 'talking-now', capture=NOW - 20), privacy_generation=0),
    ]
    assert admit_upload(MemoryStore(), works, fresh_unit_priority=Priority.FRESH)['outcome'] == 'batch'
    assert sorted(seen) == [('lane_start', 'recent', 1), ('unit_end', 'fresh', 1)]


def test_admit_counts_a_unit_on_the_allowance_park_path_in_the_class_of_its_upload(monkeypatch):
    source = ' '.join(inspect.getsource(admit).split())
    # The park path is still handed the unit's class (a unit the park declines is promoted), and is never
    # counted under the unit's own end: a parked row keeps its admitted class.
    assert 'park_allowance=True, **item_ring' in source
    assert "rule = 'unit_end' if promoted or (by_end and not park_allowance) else 'lane_start'" in source
    assert 'served_ring = ring if park_allowance else unit_ring' in source


def test_a_provider_stage_enqueue_is_not_handed_the_class_of_fresh_units_either():
    store = MemoryStore()
    works = [replace(unit('ended', 'talking-now', capture=NOW - 20), privacy_generation=0)]

    def provider(tx, work, now, *, policy):
        return Scheduler.enqueue_in_transaction(tx, work, now, policy=policy)

    assert admit_upload(store, works, enqueue=provider, fresh_unit_priority=Priority.FRESH)['outcome'] == 'batch'
    assert 'admitted_priority' not in row(store, 'ended')


def test_admit_without_it_writes_the_row_as_before():
    store = MemoryStore()
    works = [replace(unit('a', 'talking-now'), privacy_generation=0)]
    assert admit_upload(store, works)['outcome'] == 'batch'
    assert row(store, 'a')['priority'] == RECENT and 'admitted_priority' not in row(store, 'a')


def test_a_provider_stage_enqueue_is_not_handed_a_queue_class():
    store = MemoryStore()
    works = [replace(unit('a', 'talking-now'), privacy_generation=0)]
    seen = []

    def provider(tx, work, now, *, policy):  # the provider stage's signature: no service_priority
        seen.append(work.segment_id)
        return Scheduler.enqueue_in_transaction(tx, work, now, policy=policy)

    assert admit_upload(store, works, enqueue=provider, service_priority=Priority.FRESH)['outcome'] == 'batch'
    assert seen == ['a'] and 'admitted_priority' not in row(store, 'a')


# --- what still reads the admitted class ---------------------------------------------------------


def test_spending_metering_and_enrichment_do_not_follow_the_served_class():
    projection = inspect.getsource(batch_pipeline_projection)
    # Fair-use meter source and the enrichment queue binding: admitted class first.
    assert projection.count("job.get('admitted_priority', job.get('priority')) == 0") == 1
    assert projection.count("session.job.get('admitted_priority', session.job.get('priority')) != 0") == 1
    # Compute admission picks the spend policy from the recorded sync lane.
    assert "intake['lane'] == 'fresh' if intake.get('lane') else int(job['priority']) == 0" in inspect.getsource(
        admission
    )


def test_the_upload_route_hands_the_decision_to_the_admission_thread():
    source = ' '.join(inspect.getsource(intake.accept_upload).split())
    # One place, on the thread that runs the admission transaction: the route itself gains no branch or hop.
    assert source.count('fresh_class.') == 1 and (
        'await run_blocking( db_executor, fresh_class.admit_served, '
        'partial(go_engine.attempt_python_admission, admit, reason=python_reason, refusal_cause=refusal_cause), '
        'store, items, binding,' in source
    )
    # Vendor route (or an all-silent upload settled at intake), automatic release, repair re-drive,
    # and an upload held to be combined (its age is stale).
    rework = 'provider or len(silent_results) == len(items), release, repair_job_id, _coalescing_group,'
    assert f'served=( lane, recording_age_seconds, seed.priority, {rework} ),' in source


def admitted_as(store, served, uid='owner', **kwargs):
    seen = {}

    def admit_stub(store_, *args, **kw):
        seen.update(kw, store=store_, args=args)
        return 'outcome'

    binding = SimpleNamespace(owner_id=uid)
    assert fresh_class.admit_served(admit_stub, store, 'items', binding, 1.0, served=served, **kwargs) == 'outcome'
    seen['binding'] = binding
    return seen


def test_admit_served_reads_nothing_for_reworked_or_unqualified_uploads(experiment, monkeypatch):
    experiment(True)
    monkeypatch.setattr(fresh_class, '_gate', fresh_class.Gate())
    store = Counting()
    new = ('backfill', 60, RECENT)
    for rework in [(True,), (None, 'trial'), (False, None, 'repair'), (False, None, None, {'id': 'group'})]:
        assert admitted_as(store, (*new, *rework))['service_priority'] is None
    assert admitted_as(store, ('backfill', 601, RECENT, False, None, None, None))['service_priority'] is None
    assert admitted_as(store, ('fresh', 60, FRESH, False, None, None, None))['service_priority'] is None
    assert store.calls == []
    seen = admitted_as(store, (*new, False, None, None, None), policy='policy')
    assert seen['service_priority'] is Priority.FRESH and len(store.calls) == 1
    # Everything else reaches admit as it was given.
    assert seen['store'] is store and seen['args'] == ('items', seen['binding'], 1.0) and seen['policy'] == 'policy'
    assert 'served' not in seen


def test_admit_served_hands_an_upload_past_the_bar_the_class_of_its_fresh_units(experiment, monkeypatch):
    experiment(True)
    monkeypatch.setattr(fresh_class, '_gate', fresh_class.Gate())
    binding = SimpleNamespace(owner_id='owner')
    past = ('backfill', 900, RECENT, False, None, None, None)

    def served_as(works, served=past, accepted_at=NOW, store=None):
        seen = {}
        fresh_class.admit_served(
            lambda *a, **kw: seen.update(kw), store or Counting(), works, binding, accepted_at, served=served
        )
        return seen

    ended, began = unit('ended', 'owner', capture=NOW - 20), unit('began', 'owner', capture=NOW - 900)
    assert served_as([began, ended]) == {'service_priority': None, 'fresh_unit_priority': Priority.FRESH}
    # No unit ended inside the bar by the clock admission enqueues with, a reworked upload, an upload
    # inside the bar: the argument is not passed at all.
    assert served_as([began]) == {'service_priority': None}
    assert served_as([began, ended], accepted_at=NOW + 3600) == {'service_priority': None}
    assert served_as([began, ended], served=('backfill', 900, RECENT, True)) == {'service_priority': None}
    assert served_as([ended], served=('backfill', 60, RECENT, False)) == {'service_priority': Priority.FRESH}
    # A paused whole-upload decision does not fall through to the per-unit one.
    monkeypatch.setattr(fresh_class, '_gate', fresh_class.Gate())
    queued = Counting(fresh_class.MAX_READY_UNITS)
    assert served_as([ended], served=('backfill', 60, RECENT, False), store=queued) == {'service_priority': None}
    assert len(queued.calls) == 1


def test_admit_served_asks_the_rule_for_the_owner_of_the_upload(experiment, monkeypatch):
    monkeypatch.setattr(
        reliability_experiments, '_resolver', lambda name, uid: name == EXPERIMENT and uid == 'admitted'
    )
    monkeypatch.setattr(fresh_class, '_gate', fresh_class.Gate())
    new = ('backfill', 60, RECENT, False, None, None, None)
    assert admitted_as(Counting(), new, uid='admitted')['service_priority'] is Priority.FRESH
    assert admitted_as(Counting(), new, uid='other')['service_priority'] is None


def test_admit_served_off_changes_nothing_but_the_explicit_none(experiment):
    store = Counting()
    seen = admitted_as(store, ('backfill', 60, RECENT, False, None, None, None))
    assert seen['service_priority'] is None and store.calls == []


@pytest.mark.parametrize(
    'on, lane, age, extra, expected',
    [
        (False, 'backfill', 60, {}, None),
        (True, 'backfill', 60, {}, Priority.FRESH),
        (True, 'backfill', 3600, {}, None),
        (True, 'fresh', 60, {}, None),
        (True, 'backfill', 60, {'release': 'trial'}, None),
    ],
)
async def test_accept_upload_hands_admission_the_served_class(monkeypatch, experiment, on, lane, age, extra, expected):
    # Same harness as test_reliability_experiment_batch_frame_outcomes: a real accept_upload over a held-audio decoder.
    experiment(on)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(fresh_class, '_gate', fresh_class.Gate())
    store = MemoryStore()
    store.namespace = 'batch_pipeline_dev'
    store.ready_for_capacity = lambda priority, now, cap=None: 0
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *a: store)
    monkeypatch.setattr(intake, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(legacy_dark, 'current_mode', lambda uid=None: legacy_dark.LegacySyncMode.DARK)
    monkeypatch.setattr(intake, 'serving_for', lambda *a, **k: False)
    monkeypatch.setattr(intake, 'admission_language_exclusion_enabled', lambda: False)
    monkeypatch.setattr(intake, 'language_guard_enabled', lambda: False)
    monkeypatch.setattr(
        intake, 'provider_config', lambda: SimpleNamespace(pool_kind='dedicated_batch', max_unit_seconds=600)
    )
    monkeypatch.setattr(intake, 'with_context', lambda wav, ctx: wav)
    artifacts = Mock()
    artifacts.stage_audio = Mock(return_value='gs://synthetic/audio.bin')
    monkeypatch.setattr(intake, 'artifacts_for', Mock(return_value=artifacts))

    def authorize(_store, _work, snapshots):
        snapshots['user'] = {}
        snapshots['conversations'] = {}
        return ProtectionContext('standard', 0)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    admitted = {}

    def record_admit(*args, **kwargs):
        admitted.update(kwargs)
        admitted['items'] = args[1]
        return {'outcome': 'batch', 'job_id': 'bp_job'}

    monkeypatch.setattr(intake, 'admit', record_admit)
    queued = {'job_id': 'bp_job', 'status': 'queued', 'total_files': 1, 'total_segments': 0, 'poll_after_ms': 0}
    monkeypatch.setattr(intake, 'durable_status', lambda *a, **k: {**queued, 'lane': lane})
    monkeypatch.setattr(
        batch_language,
        'resolve_language',
        lambda *a, **k: SimpleNamespace(
            language='en', parakeet_safe=True, evidence=None, confidence=1.0, probe_seconds=0.0
        ),
    )

    def decode(_max_seconds):
        yield SimpleNamespace(capture_at=0.0, duration_seconds=1.0, wav=b'x', coverage_runs=())

    response = await intake.accept_upload(
        uid='test-uid',
        job_id='job',
        content_id='content',
        paths=[],
        lane=lane,
        recording_age_seconds=age,
        source='omi',
        should_lock=False,
        conversation_id=None,
        client_device_id=None,
        client_platform='ios',
        policy=BatchUnitPolicy(batch_enabled=True, batch_percent=5),
        decode=decode,
        vendor_table=False,
        **extra,
    )
    assert response.status_code == 202
    assert admitted['service_priority'] is expected
    # The decoded unit began at the epoch: nothing of this upload ended inside the bar.
    assert 'fresh_unit_priority' not in admitted
    # The work items themselves keep the class the lane gives them, and the intake row keeps the lane.
    assert {int(work.priority) for work in admitted['items']} == {int(priority_for(lane, age))}
    assert admitted['intake']['lane'] == lane


# --- how it is measured ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    'job, served',
    [
        ({'priority': 0}, 'fresh'),
        ({'priority': 1}, 'recent'),
        ({'priority': 2}, 'deep'),
        ({'priority': 0, 'admitted_priority': 1}, 'promoted'),
        ({'priority': 1, 'admitted_priority': 1}, 'promoted'),  # a promotion that ended at a requeue: same cohort
        ({'priority': 2, 'admitted_priority': 1}, 'deep'),  # lowered by age after that
        ({'priority': 1, 'admitted_priority': 0}, 'recent'),  # a fresh row lowered by age
        ({}, 'recent'),
        (None, 'recent'),
        ({'priority': '0'}, 'recent'),
        ({'priority': True}, 'recent'),
        ({'priority': 7}, 'recent'),
    ],
)
def test_the_latency_histogram_says_which_class_served_the_unit(job, served):
    assert capture_latency.served_class(job) == served
    assert served in capture_latency.SERVED


def test_a_promoted_unit_is_observed_under_its_own_label(monkeypatch, experiment):
    seen = []
    monkeypatch.setattr(
        capture_latency.ADMITTED_TO_TEXT.labels('on_time', 'none', 'promoted'), 'observe', lambda s: seen.append(s)
    )
    unit_item = SimpleNamespace(capture_at=1000.0, duration_seconds=15.0)
    capture_latency.observe(unit_item, 'owner', 1060.0, {'enqueued_at': 1020.0, 'priority': 0, 'admitted_priority': 1})
    assert seen == [40.0]


def test_the_promotion_counter_leaves_the_upload_service():
    config = yaml.safe_load((BACKEND / 'deploy/cloud_run_gmp_sync.yaml').read_text())
    rules = effective_rules(config['spec']['endpoints'][0]['metricRelabeling'])
    keep = next(rule for rule in rules if rule['action'] == 'keep')
    assert re.fullmatch(keep['regex'], 'omi_batch_pipeline_fresh_class_promotions_total')
