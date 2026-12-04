# LIFECYCLE: permanent
"""The gone-head skip and the head-wait timer of rule commit_wake through real Store transactions (sim + Firestore emulator).

A ready result behind earlier units that cannot get a result within the head wait commits at once
(the skip), and a refused commit leaves the instant its wait ends (the timer). These proofs run the production Scheduler, OrderedMerge and Store transaction
(real queries, real privacy fence); only audio and results are synthetic. The heads are produced by
the scheduler itself where a path exists (a failed unit backing off, a lease left to expire); a
``dead`` row that still holds its place is written directly, as no current path produces one. Unit
coverage of every branch lives in tests/unit/test_reliability_experiment_merge_wait.py.
Require OMI_REQUIRE_STORE_BACKENDS=sim,emulator for a full proof.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault('OMI_ENV_STAGE', 'offline')
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

pytest_plugins = ['tests.conftest']

import pytest

from config import reliability_experiments
from config.batch_pipeline import MERGE_GONE_HEAD_SECONDS
from testing.store_fixtures import store_backend  # noqa: F401
from utils.batch_pipeline import merge_wait
from utils.batch_pipeline.contracts import Priority, WorkItem, WorkResult
from utils.batch_pipeline.merge import STALE_HEAD_SWITCH, OrderedMerge
from utils.batch_pipeline.scheduler import Scheduler

pytestmark = pytest.mark.integration
NOW = 3_000_000.0
W = 3  # Shorter than the scheduler's first retry backoff (5 s): a failed unit is "not due" within it.
# The two parts of rule commit_wake that act in the merge; ``on`` switches them one by one.
SKIP = 'skip_on'
TIMER = 'timer_on'


@pytest.fixture
def h(store_backend, monkeypatch):  # noqa: F811
    # Promotion of due retry heads is its own rule with its own proof; keep heads where the scenario put them.
    monkeypatch.setenv(STALE_HEAD_SWITCH, 'false')
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    store_backend.seed_user('owner')
    return store_backend


def on(monkeypatch, *names):
    for part in (SKIP, TIMER):
        monkeypatch.setattr(merge_wait, part, lambda owner_id, admitted=part in names: admitted)


def work(h, segment, capture):
    return WorkItem(
        segment,
        h.uid('owner'),
        capture,
        f'sim://audio/{segment}',
        10.0,
        Priority.FRESH,
        conversation_id=f'conv-{segment}',
        privacy_generation=0,
    )


def row(h, segment):
    return h.store.run(lambda tx: tx.get('jobs', segment))


def admit(h, queue, segment, capture, at):
    h.customer.add_conversation(h.uid('owner'), f'conv-{segment}')
    assert queue.enqueue(work(h, segment, capture), at)


def lease(queue, segment, at):
    return {lease.item.segment_id: lease for lease in queue.pull(at, 8)}[segment]


def ready_behind(h, queue, segment='b', at=NOW):
    """One new unit, transcribed at ``at``, captured after everything admitted so far."""
    admit(h, queue, segment, at - 20, at - 15)
    assert queue.complete(WorkResult(segment, f'gs://synthetic/results/{segment}'), lease(queue, segment, at).token, at)


def failed_head(h):
    """``a`` failed on the GPU at NOW and backs off 5 s: not leasable within the 3 s wait."""
    queue = Scheduler(h.store)
    admit(h, queue, 'a', NOW - 500, NOW - 50)
    assert queue.fail('a', lease(queue, 'a', NOW).token, NOW)
    head = row(h, 'a')
    assert head['state'] == 'retry' and head['available_at'] - NOW > W
    ready_behind(h, queue)
    return queue, head['available_at']


def expired_lease_head(h):
    """``a`` was admitted two days ago and its only lease ran out: still without a result a day later."""
    queue = Scheduler(h.store)
    admitted = NOW - 2 * MERGE_GONE_HEAD_SECONDS
    admit(h, queue, 'a', admitted - 30, admitted)
    assert lease(queue, 'a', admitted + 1).item.segment_id == 'a'
    head = row(h, 'a')
    assert head['state'] == 'leased' and head['lease_until'] < NOW
    ready_behind(h, queue)
    return queue


def dead_head(h):
    """``a`` is dead and still holds its place in the owner's log."""
    queue = Scheduler(h.store)
    admit(h, queue, 'a', NOW - 500, NOW - 400)
    assert lease(queue, 'a', NOW - 399).item.segment_id == 'a'

    def kill(tx):
        job = tx.get('jobs', 'a')
        job.update(state='dead', token='', lease_until=0.0)
        tx.put('jobs', 'a', job)

    h.store.run(kill)
    assert row(h, 'a')['merge_pending'] is True
    ready_behind(h, queue)
    return queue


SCENARIOS = {'failed_backing_off': failed_head, 'lease_expired_long_ago': expired_lease_head, 'dead': dead_head}


@pytest.mark.parametrize('name', sorted(SCENARIOS))
def test_off_the_ready_result_waits_out_the_head_wait(h, name):
    SCENARIOS[name](h)
    merge = OrderedMerge(h.store, head_wait_seconds=W)
    assert merge.commit_next(h.uid('owner'), NOW + 1) is None
    assert merge.wait_due(h.uid('owner')) is None
    entry = merge.commit_next(h.uid('owner'), NOW + W)
    assert entry['segment_id'] == 'b' and entry['head_wait_bypass'] is True and 'gone_head_skip' not in entry


@pytest.mark.parametrize('name', sorted(SCENARIOS))
def test_on_the_ready_result_commits_at_once(h, monkeypatch, name):
    on(monkeypatch, SKIP)
    SCENARIOS[name](h)
    merge = OrderedMerge(h.store, head_wait_seconds=W)
    entry = merge.commit_next(h.uid('owner'), NOW + 0.5)
    assert entry['segment_id'] == 'b' and entry['gone_head_skip'] is True and 'head_wait_bypass' not in entry
    assert entry['late_capture'] is False
    assert row(h, 'b')['state'] == 'committed' and row(h, 'a')['merge_pending'] is True
    assert merge.commit_next(h.uid('owner'), NOW + 0.6) is None


def test_on_the_passed_unit_runs_later_and_appends_late(h, monkeypatch):
    on(monkeypatch, SKIP)
    queue, due_at = failed_head(h)
    merge = OrderedMerge(h.store, head_wait_seconds=W)
    assert merge.commit_next(h.uid('owner'), NOW + 0.5)['segment_id'] == 'b'
    assert queue.recover(due_at + 1) >= 1  # The backoff is over: recovery puts it back in the queue.
    retried = lease(queue, 'a', due_at + 1)
    assert queue.complete(WorkResult('a', 'gs://synthetic/results/a'), retried.token, due_at + 2)
    late = merge.commit_next(h.uid('owner'), due_at + 3)
    assert late['segment_id'] == 'a' and late['late_capture'] is True and late['previous_segment_id'] == 'b'


def test_on_a_unit_on_a_gpu_now_keeps_the_wait(h, monkeypatch):
    on(monkeypatch, SKIP)
    queue = Scheduler(h.store)
    admit(h, queue, 'a', NOW - 500, NOW - 5)
    in_flight = lease(queue, 'a', NOW - 1)
    ready_behind(h, queue)
    merge = OrderedMerge(h.store, head_wait_seconds=W)
    assert merge.commit_next(h.uid('owner'), NOW + 1) is None
    # It finishes inside the wait: both commit in capture order, as today.
    assert queue.complete(WorkResult('a', 'gs://synthetic/results/a'), in_flight.token, NOW + 2)
    first = merge.commit_next(h.uid('owner'), NOW + 2.5)
    second = merge.commit_next(h.uid('owner'), NOW + 2.5)
    assert [first['segment_id'], second['segment_id']] == ['a', 'b']
    assert not first.get('late_capture') and not second.get('late_capture')


def test_on_a_privacy_fenced_conversation_still_refuses_the_commit(h, monkeypatch):
    on(monkeypatch, SKIP)
    dead_head(h)
    h.customer.delete_conversation(h.uid('owner'), 'conv-b')
    merge = OrderedMerge(h.store, head_wait_seconds=W)
    try:
        entry = merge.commit_next(h.uid('owner'), NOW + 0.5)
    except Exception as error:  # The fence may surface as the store's privacy error.
        assert 'Privacy' in type(error).__name__
    else:
        assert entry is None
    assert row(h, 'b')['state'] != 'committed'


def test_timer_rule_reports_when_the_wait_ends(h, monkeypatch):
    on(monkeypatch, TIMER)
    queue = Scheduler(h.store)
    admit(h, queue, 'a', NOW - 500, NOW - 5)
    assert lease(queue, 'a', NOW - 1).item.segment_id == 'a'
    ready_behind(h, queue)
    merge = OrderedMerge(h.store, head_wait_seconds=W)
    assert merge.commit_next(h.uid('owner'), NOW + 1) is None
    assert merge.wait_due(h.uid('owner')) == pytest.approx(NOW + W)
    assert merge.commit_next(h.uid('owner'), NOW + W)['head_wait_bypass'] is True
    assert merge.wait_due(h.uid('owner')) is None
