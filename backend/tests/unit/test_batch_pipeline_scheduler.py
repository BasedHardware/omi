"""State-machine tests over an atomic snapshot store, not a Firestore emulator."""

from copy import deepcopy
from dataclasses import replace
from threading import Event, RLock, Thread, current_thread
from unittest.mock import Mock
from uuid import uuid4

import pytest

from config.batch_pipeline import admit_or_legacy, enabled_for, priority_for, scheduler_control_key
from database.batch_pipeline_shadow import pool_busy
from tests.unit.fixtures.batch_shadow_metadata_query import metadata_client
from testing.pipeline_sim.store import protected_page, unsettled_pieces
from utils.batch_pipeline.scheduler import owner_key
from utils.batch_pipeline.contracts import LeasedWork, Priority, WorkItem, WorkResult
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.scheduler import Scheduler, LEASE_SECONDS


class MemoryTransaction:
    def __init__(self, rows):
        self.rows = rows

    def get(self, table, key):
        return deepcopy(self.rows.get((table, key), {}))

    def get_existing(self, table, key):
        return deepcopy(self.rows.get((table, key)))

    def put(self, table, key, value):
        self.rows[(table, key)] = deepcopy(value)

    def patch(self, table, key, fields):
        self.rows[(table, key)].update(deepcopy(fields))

    def protected_ready(self, owner_key, priority, now, *, after=None):
        return protected_page(self.rows, 'ready', now, 8, owner_key=owner_key, priority=priority, after=after)

    def service_frontier(self, priority):
        return max(
            (v.get(f'p{priority}_service', 0) for (table, _), v in self.rows.items() if table == 'control'), default=0.0
        )

    def check_privacy(self, uid, conversation_ids=(), expected_generation=None):
        # This hermetic state-machine store models authorized synthetic accounts.
        return expected_generation or 0

    def first_pending(self, owner_key):
        jobs = [
            v
            for (table, _), v in self.rows.items()
            if table == 'jobs' and v['owner_key'] == owner_key and v['merge_pending']
        ]
        return min(jobs, key=lambda v: (v['capture_at'], v['segment_id'])) if jobs else None

    def pending_page(self, owner_key, limit, *, after=None):
        jobs = [
            v
            for (table, _), v in self.rows.items()
            if table == 'jobs'
            and v['owner_key'] == owner_key
            and v['merge_pending']
            and (after is None or (v['capture_at'], v['segment_id']) > after)
        ]
        return deepcopy(sorted(jobs, key=lambda v: (v['capture_at'], v['segment_id']))[:limit])

    def first_ready_pending(self, owner_key):
        jobs = [
            v
            for (table, _), v in self.rows.items()
            if table == 'jobs' and v['owner_key'] == owner_key and v['merge_pending'] and v['state'] == 'result_ready'
        ]
        return min(jobs, key=lambda v: (v['capture_at'], v['segment_id'])) if jobs else None

    def fresh_first_pending(self, owner_key, *, after=None):
        return self._fresh_first(owner_key, ready=False, after=after)

    def fresh_first_ready_pending(self, owner_key):
        return self._fresh_first(owner_key, ready=True)

    def _fresh_first(self, owner_key, *, ready, after=None):
        rows = [
            row
            for (table, _), row in self.rows.items()
            if table == 'jobs'
            and row.get('owner_key') == owner_key
            and row.get('merge_pending')
            and row.get('fresh_capture') is True
            and (after is None or (row['capture_at'], row['segment_id']) > after)
            and (not ready or row.get('state') == 'result_ready')
        ]
        return deepcopy(min(rows, key=lambda row: (row['capture_at'], row['segment_id']))) if rows else None

    def ready_predecessor(self, owner_key, priority, segment_id):
        jobs = [
            v
            for (table, _), v in self.rows.items()
            if table == 'jobs'
            and v['owner_key'] == owner_key
            and v['priority'] == priority
            and v['state'] == 'ready'
            and v.get('next') == segment_id
        ]
        return deepcopy(jobs[0]) if len(jobs) == 1 else None


def with_read_only(store):
    """The production store's read-only read, for tests that count transactions. Some callers choose by its presence."""
    store.namespace = f'memory-{uuid4()}'  # Its own: some reads are cached per namespace for the process.
    store.run_read_only = lambda body, *, deadline=None: body(MemoryTransaction(deepcopy(store.rows)))
    return store


class MemoryStore:
    def __init__(self):
        self.rows = {}
        self.lock = RLock()

    def run(self, body):
        with self.lock:
            snapshot = deepcopy(self.rows)
            result = body(MemoryTransaction(snapshot))
            self.rows = snapshot
            return result

    def ready_for_capacity(self, priority, now, *, cap=None):
        from database.batch_pipeline_store import is_admissible_ready

        count = sum(
            1
            for (table, _), job in self.rows.items()
            if table == 'jobs' and job.get('priority') == priority and is_admissible_ready(job, now)
        )
        return min(count, cap) if cap is not None else count

    def due(self, state, now, limit):
        field = 'lease_until' if state == 'leased' else 'available_at'
        return [
            key for (table, key), v in self.rows.items() if table == 'jobs' and v['state'] == state and v[field] <= now
        ][:limit]

    def due_records(self, now, limit=100, *, above=None):
        rows = sorted(
            (v.get('available_at', 0), key)
            for (table, key), v in self.rows.items()
            if table == 'jobs' and v['state'] == 'record_pending'
        )
        return [(key, at) for at, key in rows if at <= now and (above is None or at > above)][:limit]

    def protected_retries(self, now, limit, *, after=None):
        return protected_page(self.rows, 'retry', now, min(100, limit), after=after)

    def allowance_owners(self, now, limit):
        rows = sorted(
            (v['check_at'], key)
            for (table, key), v in self.rows.items()
            if table == 'allowance_holds' and v.get('active') and v['check_at'] <= now
        )
        return [key for _, key in rows[:limit]]

    def allowance_page(self, owner_key, after, limit, *, before=None):
        rows = sorted(
            (v['capture_at'], key)
            for (table, key), v in self.rows.items()
            if table == 'jobs'
            and v['state'] == 'allowance_held'
            and (owner_key is None or v['owner_key'] == owner_key)
            and (before is None or v['capture_at'] < before)
            and (after is None or (v['capture_at'], key) > tuple(after))
        )
        return [key for _, key in rows[:limit]]

    def unsettled_pieces(self, owner_key, limit):
        return unsettled_pieces(self.rows, owner_key, limit)

    def oldest(self, priority, *, ready_only):
        from database.batch_pipeline_store import is_allowance_policy_hold

        jobs = [
            v['enqueued_at']
            for (table, _), v in self.rows.items()
            if table == 'jobs'
            and v['priority'] == priority
            and (v['state'] == 'ready' if ready_only else v['merge_pending'])
            and (ready_only or not is_allowance_policy_hold(v))
        ]
        return min(jobs) if jobs else None

    def acquire_pull_claim(self, shard, token, now, ttl):
        with self.lock:
            if self.rows.get(('pull_claims', shard), {}).get('expires_at', 0) > now:
                return False
            self.rows['pull_claims', shard] = {'token': token, 'expires_at': now + ttl}
            return True

    def control_candidate(self, priority, pool, now, *, worker_id='', exclude=()):
        return next(
            (key for key in self.control_candidates(priority, pool, now, worker_id=worker_id) if key not in exclude),
            None,
        )

    def control_candidates(self, priority, pool, now, *, worker_id='', fanout=None):
        import hashlib
        from config.batch_pipeline import control_candidate_fanout
        from utils.batch_pipeline.control import field

        candidates = [
            (v[field(priority, 'service')], v[field(priority, pool + '_available_at')], key)
            for (table, key), v in self.rows.items()
            if table == 'control'
            and v.get(field(priority, 'active'))
            and v[field(priority, pool + '_available_at')] <= now
        ]
        candidates.sort()
        candidates = candidates[: control_candidate_fanout(fanout) if worker_id else 1]
        if worker_id:
            candidates.sort(key=lambda row: (row[0], hashlib.sha256(f'{worker_id}:{row[2]}'.encode()).digest()))
        return [row[2] for row in candidates]

    def oldest_retry(self, priority):
        values = [
            v['retry_started_at']
            for (table, _), v in self.rows.items()
            if table == 'jobs' and v.get('priority') == priority and 'retry_started_at' in v
        ]
        return min(values) if values else None

    def quarantine_fenced(self, segment_id, now):
        raise AssertionError('privacy isolation must use real emulator transactions')

    def cancel_fenced_recovery(self, segment_id):
        raise AssertionError('privacy isolation must use real emulator transactions')

    # Unit-test model of the privacy defer: rows marked privacy_fenced read as blocked.
    def defer_privacy_blocked_record(self, segment_id, until, now):
        with self.lock:
            job = self.rows.get(('jobs', segment_id))
            if (
                not job
                or job['state'] != 'record_pending'
                or job['available_at'] > now
                or not job.get('privacy_fenced')
            ):
                return False
            job['available_at'] = float(until)
            return True

    def longest_ready_pending(self, owner_key):
        jobs = [
            v
            for (table, _), v in self.rows.items()
            if table == 'jobs'
            and v['owner_key'] == owner_key
            and v['merge_pending']
            and v['state'] == 'result_ready'
            and 'ready_at' in v
        ]
        return deepcopy(min(jobs, key=lambda v: (v['ready_at'], v['segment_id']))) if jobs else None

    def fresh_pending(self, owner_key, limit):
        jobs = [
            v
            for (table, _), v in self.rows.items()
            if table == 'jobs' and v['owner_key'] == owner_key and v['merge_pending'] and v.get('fresh_capture') is True
        ]
        return deepcopy(sorted(jobs, key=lambda v: (v['capture_at'], v['segment_id']))[:limit])

    def ready_pending(self, owner_key, limit, *, after=None):
        jobs = [
            v
            for (table, _), v in self.rows.items()
            if table == 'jobs'
            and v['owner_key'] == owner_key
            and v['merge_pending']
            and v['state'] == 'result_ready'
            and (after is None or (v['capture_at'], v['segment_id']) > tuple(after))
        ]
        return deepcopy(sorted(jobs, key=lambda v: (v['capture_at'], v['segment_id']))[:limit])

    def ready_owners(
        self, after_owner_key: str | None, limit: int, *, ceiling_owner_key: str | None = None, descending: bool = False
    ) -> list[tuple[str, str | None]]:
        owners = {
            row['owner_key']: row.get('owner_id')
            for (table, _), row in self.rows.items()
            if table == 'jobs'
            and row.get('state') == 'result_ready'
            and row.get('merge_pending')
            and (after_owner_key is None or row['owner_key'] > after_owner_key)
            and (ceiling_owner_key is None or row['owner_key'] <= ceiling_owner_key)
        }
        return sorted(owners.items(), reverse=descending)[: max(1, min(limit, 100))]

    def held_merge_owners(self, limit, *, after=None):
        owners = []
        for (table, key), row in sorted(self.rows.items()):
            if table == 'merge_holds' and row.get('held') and (after is None or key > after) and len(owners) < limit:
                pending = [
                    v for (t, _), v in self.rows.items() if t == 'jobs' and v['owner_key'] == key and v['merge_pending']
                ]
                owners.append((key, pending[0]['owner_id'] if pending else None))
        return owners


def colliding_owner(owner):
    shard = scheduler_control_key(owner_key(owner))
    return next(str(n) for n in range(10000) if scheduler_control_key(owner_key(str(n))) == shard)


def item(segment, owner='heavy', capture=1, duration=30, priority=Priority.DEEP, unit_kind='conversation'):
    return WorkItem(segment, owner, capture, f'gs://synthetic/{segment}', duration, priority, unit_kind)


@pytest.mark.parametrize('timing_store', [None, 'batch', 'sync'])
def test_job_timing_store_is_optional_durable_and_immutable(timing_store):
    store = MemoryStore()
    queue = Scheduler(store)
    work = replace(item('clock'), timing_store=timing_store)
    assert queue.enqueue(work, 0)
    row = store.rows['jobs', work.segment_id]
    if timing_store is None:
        assert 'timing_store' not in row
    else:
        assert row['timing_store'] == timing_store
    assert not queue.enqueue(work, 0)
    assert queue.pull(1)[0].item == work
    if timing_store is None:
        # Rows written before omission remain idempotent too.
        store.rows['jobs', work.segment_id]['timing_store'] = None
        assert not queue.enqueue(work, 0)
    for other in {None, 'batch', 'sync'} - {timing_store}:
        with pytest.raises(ValueError, match='different immutable work'):
            queue.enqueue(replace(work, timing_store=other), 0)


@pytest.mark.parametrize('multi_lease', [False, True])
def test_heavy_owner_does_not_starve_light_owner(monkeypatch, multi_lease):
    monkeypatch.setenv('BATCH_PULL_MULTI_LEASE_ENABLED', str(multi_lease).lower())
    queue = Scheduler(MemoryStore())
    for n in range(30):
        queue.enqueue(item(f'h{n}'), 0)
    queue.enqueue(item('light', owner='light'), 0)
    pulled = queue.pull(1, 3)
    assert len(pulled) == 3
    if not multi_lease:
        assert 'light' in [v.item.owner_id for v in pulled[:2]]
        return
    # One shard transaction may fill the batch, but the service it charged
    # puts the light owner's shard first on the very next pull.
    assert 'light' in [v.item.owner_id for v in pulled + queue.pull(1, 1)]


def test_duration_deficit_round_robin():
    queue = Scheduler(MemoryStore())
    for n in range(9):
        queue.enqueue(item(f's{n}', owner='short', duration=10), 0)
    queue.enqueue(item('long', owner=colliding_owner('short'), duration=60), 0)
    pulled = queue.pull(1, 8)
    # Two 30s rounds give the long owner 60s and short owner six 10s items.
    assert sum(v.item.duration_seconds for v in pulled[:6]) == 60
    assert pulled[6].item.segment_id == 'long'


def test_strict_priority_and_parallel_owner_compute():
    queue = Scheduler(MemoryStore())
    queue.enqueue(item('deep'), 0)
    queue.enqueue(item('recent', priority=Priority.RECENT), 0)
    queue.enqueue(item('fresh', priority=Priority.FRESH), 0)
    assert [v.item.segment_id for v in queue.pull(1, 3)] == ['fresh', 'recent']
    assert [v.item.segment_id for v in queue.pull(1, 3)] == ['deep']
    queue.enqueue(item('f2', priority=Priority.FRESH), 2)
    assert queue.pull(2)[0].item.segment_id == 'f2'


def test_maximum_duration_progress_without_backfill_bypass():
    queue = Scheduler(MemoryStore())
    queue.enqueue(item('long', duration=7200, priority=Priority.FRESH), 0)
    queue.enqueue(item('deep'), 0)
    assert queue.pull(1)[0].item.segment_id == 'long'
    assert queue.pull(1)[0].item.segment_id == 'deep'


def test_lease_expiry_backoff_and_stale_result_fencing():
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('a'), 0)
    first = queue.pull(0)[0]
    assert queue.heartbeat('a', first.token, 60)
    assert queue.recover(121) == 0
    assert not queue.complete(WorkResult('a', 'gs://results/a'), first.token, 181)
    assert not queue.heartbeat('a', first.token, 181)
    assert queue.recover(181) == 1
    assert queue.pull(185) == []
    assert queue.recover(186) == 1
    second = queue.pull(186)[0]
    assert second.attempt == 2 and second.token != first.token
    assert not queue.complete(WorkResult('a', 'gs://results/stale'), first.token, 187)
    assert queue.complete(WorkResult('a', 'gs://results/a'), second.token, 187)
    assert queue.complete(WorkResult('a', 'gs://results/a'), second.token, 999)
    assert not queue.complete(WorkResult('a', 'gs://results/changed'), second.token, 999)


def test_result_receipt_persists_and_optional_receipt_is_rolling_idempotent():
    from utils.batch_pipeline.language_receipt import observation

    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('receipt'), 0)
    lease = queue.pull(0)[0]
    receipt = observation('en', 'parakeet', [{'word': 'hello'}])
    with_receipt = WorkResult('receipt', 'gs://results/receipt', language_receipt=receipt)
    assert queue.complete(with_receipt, lease.token, 1)
    assert store.rows['jobs', 'receipt']['result']['language_receipt'] == receipt
    assert queue.complete(with_receipt, lease.token, 2)
    changed = observation('en', 'parakeet', [{'word': 'Привет'}])
    assert not queue.complete(WorkResult('receipt', 'gs://results/receipt', language_receipt=changed), lease.token, 3)

    queue.enqueue(item('legacy'), 4)
    legacy_lease = queue.pull(4)[0]
    without_receipt = WorkResult('legacy', 'gs://results/legacy')
    assert queue.complete(without_receipt, legacy_lease.token, 5)
    assert 'language_receipt' not in store.rows['jobs', 'legacy']['result']
    replay_with_receipt = WorkResult('legacy', 'gs://results/legacy', language_receipt=receipt)
    assert queue.complete(replay_with_receipt, legacy_lease.token, 6)


def test_admission_deferred_re_lease_records_relet_true_first_lease_false(monkeypatch):
    monkeypatch.setenv("BATCH_ALLOWANCE_PARK_ENABLED", "off")
    from prometheus_client import CollectorRegistry
    from utils.batch_pipeline.metrics import QueueMetrics

    registry = CollectorRegistry()
    store = MemoryStore()
    queue = Scheduler(store, metrics=QueueMetrics(registry))
    queue.enqueue(item('held'), 0)
    first = queue.pull(1)[0]
    assert first.attempt == 1
    assert queue.defer(
        'held',
        first.token,
        2,
        retry_after=60,
        held_reason='allowance_exhausted',
        admission_refused=True,
    )
    due = store.rows['jobs', 'held']['available_at']
    assert queue.recover(due) == 1
    second = queue.pull(due)[0]
    # defer() refunded the attempt, so the re-lease is a relet only through
    # the recorded refusal streak.
    assert second.attempt == 1 and second.token != first.token
    count = 'omi_batch_pipeline_owner_wait_seconds_count'
    assert registry.get_sample_value(count, {'relet': 'false', 'priority': 'deep'}) == 1
    assert registry.get_sample_value(count, {'relet': 'true', 'priority': 'deep'}) == 1


def test_attempt_charged_re_lease_records_relet_true():
    from prometheus_client import CollectorRegistry
    from utils.batch_pipeline.metrics import QueueMetrics

    registry = CollectorRegistry()
    store = MemoryStore()
    queue = Scheduler(store, metrics=QueueMetrics(registry))
    queue.enqueue(item('a'), 0)
    first = queue.pull(0)[0]
    assert first.attempt == 1
    assert queue.recover(181) == 1
    assert queue.recover(186) == 1
    second = queue.pull(186)[0]
    assert second.attempt == 2
    count = 'omi_batch_pipeline_owner_wait_seconds_count'
    assert registry.get_sample_value(count, {'relet': 'false', 'priority': 'deep'}) == 1
    assert registry.get_sample_value(count, {'relet': 'true', 'priority': 'deep'}) == 1


@pytest.mark.parametrize('mode', ['off', 'shadow'])
def test_due_retry_at_attempt_cap_can_still_be_dispatched(mode, monkeypatch):
    # Shadow idle admission must follow this actual scheduler behavior, rather
    # than treating an attempt count as an authoritative terminal state.
    # This is the CAPTURE_RETRY_CAP_ENFORCED rollback; the enforcing default is
    # the next test. Either way a due retry is still promoted: the cap applies
    # only at lease expiry, so the shadow busy estimator stays correct.
    monkeypatch.setenv('CAPTURE_RETRY_CAP_ENFORCED', 'false')
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', mode)
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('at-cap'), 0)
    lease = queue.pull(0)[0]
    job = store.rows['jobs', 'at-cap']
    job['attempt'] = job['policy_parts']['scheduler']['max_attempts']
    cap = job['attempt']
    assert queue.recover(LEASE_SECONDS + 1) == 1
    retry = store.rows['jobs', 'at-cap']
    assert retry['state'] == 'retry' and retry['attempt'] == cap
    due = retry['available_at']
    assert queue.recover(due) == 1
    next_lease = queue.pull(due)[0]
    assert next_lease.attempt == cap + 1
    assert next_lease.token != lease.token


@pytest.mark.parametrize('mode', ['off', 'shadow'])
def test_enforced_cap_quarantines_at_cap_lease_expiry(mode, monkeypatch):
    # CAPTURE_RETRY_CAP_ENFORCED=true (default off): the at-cap expiry is a
    # retained hold. The unset default keeps retrying, as the test above shows.
    monkeypatch.setenv('CAPTURE_RETRY_CAP_ENFORCED', 'true')
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', mode)
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('at-cap'), 0)
    queue.pull(0)
    job = store.rows['jobs', 'at-cap']
    job['attempt'] = job['policy_parts']['scheduler']['max_attempts']
    assert queue.recover(LEASE_SECONDS + 1) == 1
    held = store.rows['jobs', 'at-cap']
    assert held['state'] == 'quarantined' and held['recovery_state'] == 'held'
    assert held['quarantine_diagnostic'] == {
        'exception_class': 'lease_expired',
        'stage': 'scheduler',
        'worker_reason': 'unknown',
        'provider_error': 'unknown',
        'artifact_kind': 'unknown',
    }
    assert held['audio_uri']


def test_allowance_repark_is_idle_until_scheduler_takes_a_live_lease(monkeypatch):
    monkeypatch.setenv("BATCH_ALLOWANCE_PARK_ENABLED", "off")
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('held-shadow-probe'), 0)
    lease = queue.pull(0)[0]
    assert queue.defer(
        'held-shadow-probe',
        lease.token,
        1,
        retry_after=3600,
        held_reason='allowance_exhausted',
        admission_refused=True,
    )

    def busy_at(now):
        rows = [row for (table, key), row in store.rows.items() if table == 'jobs']
        return pool_busy(metadata_client(rows), 'batch_pipeline_dev', now=now)

    due = store.rows['jobs', 'held-shadow-probe']['available_at']
    assert not busy_at(due)
    assert queue.recover(due) == 1
    assert store.rows['jobs', 'held-shadow-probe']['state'] == 'ready'
    assert not busy_at(due)
    next_lease = queue.pull(due)[0]
    assert next_lease.token != lease.token
    assert busy_at(due)  # Live leases retain priority during re-evaluation/dispatch.


def test_failures_stop_at_default_ceiling_without_fabricating_result():
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('a'), 0)
    for attempt in range(1, 6):
        now = attempt * 1000
        queue.recover(now)
        lease = queue.pull(now)[0]
        assert lease.attempt == attempt
        assert queue.fail('a', lease.token, now + 1)
        assert not queue.fail('a', lease.token, now + 1)
        job = store.rows['jobs', 'a']
        if attempt < 5:
            assert job['state'] == 'retry' and job['merge_pending']
            assert 0 < job['available_at'] - (now + 1) <= 600
            assert job['retry_started_at'] == 1001
    assert job['state'] == 'quarantined' and not job['merge_pending']
    assert job['quarantine_reason'] == 'worker_failed' and job['recovery_state'] == 'held'
    assert 'retry_started_at' not in job and 'result' not in job
    assert job['audio_uri'] == 'gs://synthetic/a'  # retained source for fenced operator recovery
    assert queue.recover(99999) == 0 and queue.pull(99999) == []
    assert not queue.redrive_dead('a', 99999)
    assert not queue.complete(WorkResult('a', 'gs://results/stale'), lease.token, 99999)
    assert OrderedMerge(store).commit_next('heavy', 99999) is None
    assert ('results', 'a') not in store.rows


def test_contention_backoff_returns_prior_leases_and_suppresses_hot_repull(monkeypatch):
    from database.firestore_transaction_retry import FirestoreContentionExhausted
    from utils.batch_pipeline import scheduler as scheduler_module

    now = [100.0]
    monkeypatch.setattr(scheduler_module, 'monotonic', lambda: now[0])
    monkeypatch.setattr(scheduler_module.random, 'random', lambda: 0.0)
    queue = Scheduler(MemoryStore())
    lease = LeasedWork(item('leased'), 'synthetic-token', 1, 120.0)
    pull_one = Mock(side_effect=[[lease], FirestoreContentionExhausted('bounded'), []])
    monkeypatch.setattr(queue, '_pull_one', pull_one)

    assert queue.pull(0, 2) == [lease]
    assert queue._contention_backoff_until == 100.5
    assert queue.pull(1) == []
    assert pull_one.call_count == 2
    now[0] = 100.5
    assert queue.pull(1) == []
    assert pull_one.call_count == 3
    assert queue._contention_failures == 0


def test_overlapping_pull_cannot_clear_a_newer_contention_backoff(monkeypatch):
    from database.firestore_transaction_retry import FirestoreContentionExhausted
    from utils.batch_pipeline import scheduler as scheduler_module

    now = [100.0]
    monkeypatch.setattr(scheduler_module, 'monotonic', lambda: now[0])
    monkeypatch.setattr(scheduler_module.random, 'random', lambda: 0.0)
    queue = Scheduler(MemoryStore())
    entered = Event()
    finish = Event()

    def pull_one(*_args, **_kwargs):
        if current_thread().name == 'overlapping-pull':
            entered.set()
            assert finish.wait(timeout=5)
            return None
        raise FirestoreContentionExhausted('bounded')

    monkeypatch.setattr(queue, '_pull_one', pull_one)
    overlapping_pull = Thread(name='overlapping-pull', target=lambda: queue.pull(0))
    overlapping_pull.start()
    assert entered.wait(timeout=5)

    assert queue.pull(1) == []
    cooldown = queue._contention_backoff_until
    assert cooldown == 100.5

    finish.set()
    overlapping_pull.join(timeout=5)
    assert not overlapping_pull.is_alive()
    assert queue._contention_backoff_until == cooldown
    assert queue.pull(2) == []


def test_out_of_order_completion_and_idempotent_ordered_commit():
    store = MemoryStore()
    queue = Scheduler(store)
    merge = OrderedMerge(store)
    # Admission order differs from capture order; same owner computes in parallel.
    for key, capture in [('b', 2), ('a', 1), ('c', 2)]:
        queue.enqueue(item(key, capture=capture), 0)
    leases = {v.item.segment_id: v for v in queue.pull(0, 3)}
    for key in ('b', 'c'):
        assert queue.complete(WorkResult(key, f'gs://results/{key}'), leases[key].token, 1)
    assert merge.commit_next('heavy', 2) is None
    assert queue.complete(WorkResult('a', 'gs://results/a'), leases['a'].token, 2)
    assert [merge.commit_next('heavy', 3)['segment_id'] for _ in range(3)] == ['a', 'b', 'c']
    assert merge.commit_next('heavy', 3) is None
    assert merge.committed_result('a')['result']['result_uri'] == 'gs://results/a'
    assert not queue.enqueue(item('a', capture=1), 4)
    with pytest.raises(ValueError, match='different immutable'):
        queue.enqueue(item('a', capture=99), 4)
    assert queue.enqueue(item('late', capture=1), 4)
    lease = queue.pull(4)[0]
    assert queue.complete(WorkResult('late', 'gs://results/late'), lease.token, 5)
    late = merge.commit_next('heavy', 6)
    assert late['previous_segment_id'] == 'c' and late['late_capture']
    assert late['capture_at'] == 1
    owner = store.rows['owners', owner_key('heavy')]
    assert owner['watermark'] == {'capture_at': 2, 'segment_id': 'c'}
    assert owner['log_tail'] == 'late'
    assert merge.commit_next('heavy', 7) is None


def test_flags_off_identity_and_cohort_validation(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_ENABLED', raising=False)
    sentinel = object()
    calls = []

    def legacy(*args, **kwargs):
        calls.append((args, kwargs))
        return sentinel

    def forbidden(*args, **kwargs):
        raise AssertionError('admission evaluated while disabled')

    assert admit_or_legacy('u', forbidden, legacy, sentinel, x=sentinel) is sentinel
    assert calls == [((sentinel,), {'x': sentinel})]
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_UID_ALLOWLIST', 'u')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '0')
    assert enabled_for('u') and not enabled_for('other')
    for invalid in ('nan', 'inf', 'bad', '101', '-1'):
        monkeypatch.setenv('BATCH_PIPELINE_PERCENT', invalid)
        assert not enabled_for('u')


def test_priority_respects_existing_lane():
    assert priority_for('fresh', None) == Priority.FRESH
    assert priority_for('backfill', 47 * 3600) == Priority.RECENT
    assert priority_for('backfill', None) == Priority.DEEP
    assert priority_for('backfill', 9 * 86400) == Priority.DEEP
    with pytest.raises(ValueError):
        priority_for('unknown', 1)


def test_catch_up_inside_the_fresh_lane_leases_after_fresh_uploads(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED', raising=False)
    assert priority_for('fresh', 600) == Priority.FRESH
    assert priority_for('fresh', 601) == Priority.RECENT
    assert priority_for('fresh', 5 * 3600) == Priority.RECENT
    assert priority_for('fresh', float('nan')) == Priority.FRESH
    monkeypatch.setenv('BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED', 'false')
    assert priority_for('fresh', 5 * 3600) == Priority.FRESH


def test_fresh_upload_leases_ahead_of_the_same_owners_catch_up_fifo(monkeypatch):
    monkeypatch.delenv('BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED', raising=False)
    queue = Scheduler(MemoryStore())
    for n in range(20):
        queue.enqueue(item(f'c{n}', priority=priority_for('fresh', 3600)), 0)
    queue.enqueue(item('fresh', capture=2, priority=priority_for('fresh', 60)), 0)
    assert queue.pull(1, 1)[0].item.segment_id == 'fresh'


def test_admission_classifies_fresh_capture_by_capture_end():
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('fresh', capture=1000, duration=60), 1000 + 60 + 600)
    queue.enqueue(item('catch_up', capture=1000, duration=60), 1000 + 60 + 601)
    assert store.rows['jobs', 'fresh']['fresh_capture'] is True
    assert store.rows['jobs', 'catch_up']['fresh_capture'] is False


def test_expired_leases_never_terminal_state_ordered_head(monkeypatch):
    # CAPTURE_RETRY_CAP_ENFORCED rollback. The enforcing default quarantines at
    # the cap: test_enforced_cap_quarantines_at_cap_lease_expiry.
    monkeypatch.setenv('CAPTURE_RETRY_CAP_ENFORCED', 'false')
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('a'), 0)
    for attempt in range(1, 6):
        now = attempt * 1000
        queue.recover(now)
        lease = queue.pull(now)[0]
        assert queue.recover(now + LEASE_SECONDS) == 1
        assert not queue.heartbeat('a', lease.token, now + LEASE_SECONDS)
    assert store.rows['jobs', 'a']['state'] == 'retry'
    assert store.rows['jobs', 'a']['merge_pending']


def test_dead_letter_redrive_preserves_order_and_identity():
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('a'), 0)
    queue.enqueue(item('b', capture=2), 0)
    leases = queue.pull(0, 2)
    for lease in leases:
        if lease.item.segment_id == 'b':
            queue.complete(WorkResult('b', 'gs://results/b'), lease.token, 1)
        else:
            queue.fail('a', lease.token, 1)
    # A historical terminal job from the previous implementation.
    store.rows['jobs', 'a'].update(state='dead', available_at=0)
    # Strict order: the bounded head wait would release b past the dead head.
    merge = OrderedMerge(store, head_wait_seconds=0)
    assert merge.commit_next('heavy', 9999) is None
    assert queue.redrive_dead('a', 9999)
    assert not queue.redrive_dead('a', 9999)
    lease = queue.pull(9999)[0]
    assert lease.attempt == 2
    queue.complete(WorkResult('a', 'gs://results/a'), lease.token, 10000)
    assert merge.commit_next('heavy', 10001)['segment_id'] == 'a'
    assert merge.commit_next('heavy', 10001)['segment_id'] == 'b'


def test_owner_capacity_fails_atomically_without_dropping_work(monkeypatch):
    from utils.batch_pipeline import scheduler

    monkeypatch.setattr(scheduler, 'MAX_ACTIVE_OWNERS', 1)
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('a', owner='a'), 0)
    with pytest.raises(RuntimeError, match='capacity'):
        queue.enqueue(item('b', owner=colliding_owner('a')), 0)
    assert ('jobs', 'b') not in store.rows
    assert queue.pull(1)[0].item.segment_id == 'a'


def test_store_stage_boundary_refuses_implicit_or_cross_stage_access(monkeypatch):
    from database.batch_pipeline_store import FirestoreStore

    monkeypatch.delenv('OMI_ENV_STAGE', raising=False)
    with pytest.raises(RuntimeError, match='stage'):
        FirestoreStore('batch_pipeline_prod')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    with pytest.raises(RuntimeError, match='stage'):
        FirestoreStore('batch_pipeline_prod')
    assert FirestoreStore('batch_pipeline_dev').namespace == 'batch_pipeline_dev'
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    with pytest.raises(RuntimeError, match='loopback'):
        FirestoreStore('batch_pipeline_test_boundary')
    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', '127.0.0.1:18974')
    with pytest.raises(RuntimeError, match='injected'):
        FirestoreStore('batch_pipeline_test_boundary', firestore_client=object())


def test_capacity_reserves_fresh_slots_and_rejects_stale_slack():
    from utils.batch_pipeline.capacity import PoolCapacity

    queue = Scheduler(MemoryStore())
    queue.enqueue(item('deep'), 0)
    assert queue.pull(10, capacity=PoolCapacity(10, 1, reserved_fresh_slots=1)) == []
    queue.enqueue(item('fresh', priority=Priority.FRESH), 0)
    assert queue.pull(10, capacity=PoolCapacity(10, 1, reserved_fresh_slots=1))[0].item.segment_id == 'fresh'
    assert queue.pull(30, capacity=PoolCapacity(0, 1)) == []
    assert queue.pull(31, capacity=PoolCapacity(31, 1))[0].item.segment_id == 'deep'


def test_capacity_never_spends_reserved_fresh_slots_on_multiple_backfill_items():
    from utils.batch_pipeline.contracts import PoolCapacity

    queue = Scheduler(MemoryStore())
    for n in range(3):
        queue.enqueue(item(f'backfill{n}'), 0)
    assert len(queue.pull(10, 3, capacity=PoolCapacity(10, 3, reserved_fresh_slots=2))) == 1


def test_per_pool_unit_ceiling_and_malformed_capacity_fail_closed():
    from utils.batch_pipeline.contracts import PoolCapacity

    queue = Scheduler(MemoryStore())
    queue.enqueue(item('long', duration=5400), 0)
    queue.enqueue(item('bounded', owner='bounded', duration=30), 0)
    assert queue.pull(10, capacity=PoolCapacity(10, 1, max_item_seconds=3600))[0].item.segment_id == 'bounded'
    assert queue.pull(10, capacity=PoolCapacity(10, 1, max_item_seconds=3600)) == []
    for capacity in (
        PoolCapacity(10, 1.5),
        PoolCapacity(10, 1, max_item_seconds=float('nan')),
        PoolCapacity(10, 1, max_item_seconds=0),
    ):
        assert queue.pull(10, capacity=capacity) == []


def test_frame_exact_hour_with_clock_noise_leases_at_hour_ceiling():
    # Prod 2026-11-01: record units are end - start of epoch clocks, so a full
    # hour admitted as 3600.0000005s parked four owners' FIFOs for up to 40h.
    from utils.batch_pipeline.contracts import PoolCapacity

    queue = Scheduler(MemoryStore())
    queue.enqueue(item('hour', duration=3600 + 4.76837158203125e-07), 0)
    queue.enqueue(item('later', duration=30, capture=2), 0)
    capacity = PoolCapacity(10, 1, max_item_seconds=3600)
    assert queue.pull(10, capacity=capacity)[0].item.segment_id == 'hour'
    assert queue.pull(10, capacity=capacity)[0].item.segment_id == 'later'


def test_parked_heads_are_counted_by_bounded_reason(monkeypatch):
    from dataclasses import replace
    from prometheus_client import CollectorRegistry
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from utils.batch_pipeline.contracts import PoolCapacity
    from utils.batch_pipeline.metrics import QueueMetrics

    registry = CollectorRegistry()
    queue = Scheduler(MemoryStore(), metrics=QueueMetrics(registry))
    queue.enqueue(item('long', duration=3601), 0)
    queue.enqueue(replace(item('fenced', owner=colliding_owner('heavy')), conversation_id='deleted'), 0)
    check = MemoryTransaction.check_privacy

    def privacy(tx, uid, conversation_ids=(), expected_generation=None):
        if 'deleted' in conversation_ids:
            raise BatchPrivacyBlocked('synthetic deletion')
        return check(tx, uid, conversation_ids, expected_generation)

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', privacy)
    assert queue.pull(10, capacity=PoolCapacity(10, 1, max_item_seconds=3600)) == []
    scope = {'priority': 'deep', 'worker_release': 'unscoped', 'namespace': 'unscoped'}
    sample = 'omi_batch_pipeline_head_parked_total'
    assert registry.get_sample_value(sample, {**scope, 'reason': 'pool_duration'}) == 1
    assert registry.get_sample_value(sample, {**scope, 'reason': 'privacy'}) == 1


@pytest.mark.parametrize('multi_lease', [False, True])
def test_shards_weight_service_by_active_owner_count_and_preserve_global_priority(monkeypatch, multi_lease):
    monkeypatch.setenv('BATCH_PULL_MULTI_LEASE_ENABLED', str(multi_lease).lower())
    store = MemoryStore()
    queue = Scheduler(store)
    other = colliding_owner('heavy')
    assert scheduler_control_key(owner_key('light')) != scheduler_control_key(owner_key('heavy'))
    for owner in ('heavy', other, 'light'):
        for n in range(24):
            queue.enqueue(item(f'{owner}-{n}', owner=owner), 0)
    queue.enqueue(item('fresh-across-shards', owner='fresh', priority=Priority.FRESH), 0)
    assert queue.pull(1)[0].item.segment_id == 'fresh-across-shards'
    if not multi_lease:
        pulled = queue.pull(1, 18)
        counts = {uid: sum(v.item.owner_id == uid for v in pulled) for uid in ('heavy', other, 'light')}
        assert set(counts.values()) == {6}
    else:
        # Each transaction leases up to the batch from one shard and charges
        # service per lease, so per-owner shares drift by at most one batch
        # and the owner-count weighting restores them on the next shard turn.
        counts = {uid: 0 for uid in ('heavy', other, 'light')}
        for _ in range(4):
            for lease in queue.pull(1, 9):
                counts[lease.item.owner_id] += 1
            assert max(counts.values()) - min(counts.values()) <= 9
        assert min(counts.values()) >= 9
    assert ('control', 'scheduler') not in store.rows
    assert len([key for table, key in store.rows if table == 'control']) >= 2


def test_legacy_ring_migration_preserves_pending_work():
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('legacy'), 0)
    key = scheduler_control_key(owner_key('heavy'))
    store.rows['control', 'scheduler'] = {'rings': store.rows.pop(('control', key))['rings']}
    assert queue.pull(1) == []
    queue.recover(1)
    assert queue.pull(1)[0].item.segment_id == 'legacy'
    assert store.rows['control', 'scheduler']['rings']['2'] == []


def test_idle_shards_rejoin_at_frontier_without_history_penalty_or_credit_reset():
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('old-heavy', duration=3600), 0)
    queue.pull(1)
    heavy_key = scheduler_control_key(owner_key('heavy'))
    light_key = scheduler_control_key(owner_key('light'))
    assert store.rows['control', heavy_key]['p2_service'] == 3600
    queue.enqueue(item('light', owner='light'), 2)
    assert store.rows['control', light_key]['p2_service'] == 3600
    queue.enqueue(item('heavy-again'), 2)
    assert {v.item.owner_id for v in queue.pull(2, 2)} == {'heavy', 'light'}
    frontier = max(v.get('p2_service', 0) for (table, _), v in store.rows.items() if table == 'control')
    queue.enqueue(item('heavy-rejoin'), 3)
    assert store.rows['control', heavy_key]['p2_service'] == frontier


@pytest.mark.parametrize('enabled', [False, True])
def test_capture_head_priority_resolves_ready_head_before_later_compute(monkeypatch, enabled):
    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', str(enabled).lower())
    store = MemoryStore()
    queue = Scheduler(store)
    # Upload order differs from capture order, as in the incident. The later
    # recovered unit cannot commit until the older ready unit is computed.
    for sid, capture in [('later', 20), ('head', 10), ('tail', 30)]:
        queue.enqueue(item(sid, capture=capture), 0)
    first = queue.pull(1)[0]
    assert first.item.segment_id == ('head' if enabled else 'later')
    assert queue.complete(WorkResult(first.item.segment_id, 'gs://synthetic/result'), first.token, 2)
    entry = OrderedMerge(store).commit_next('heavy', 3)
    assert (entry is not None) == enabled
    if enabled:
        assert entry['segment_id'] == 'head'
        # The splice left an ordinary FIFO, including its original tail. A
        # rollback neither duplicates nor loses a lease.
        monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', 'false')
        assert [v.item.segment_id for v in queue.pull(4, 2)] == ['later', 'tail']


def test_slow_leased_head_is_never_stolen_or_overtaken(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', 'true')
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('head', capture=10), 0)
    slow = queue.pull(1)[0]
    queue.enqueue(item('recovered', capture=20), 2)
    later = queue.pull(3)[0]
    assert queue.complete(WorkResult('recovered', 'gs://synthetic/recovered'), later.token, 4)
    merge = OrderedMerge(store)
    assert merge.commit_next('heavy', 5) is None
    assert queue.heartbeat('head', slow.token, 60)
    assert store.rows['jobs', 'head']['token'] == slow.token
    assert queue.complete(WorkResult('head', 'gs://synthetic/head'), slow.token, 61)
    assert merge.commit_next('heavy', 62)['segment_id'] == 'head'
    later_entry = merge.commit_next('heavy', 63)
    assert later_entry['segment_id'] == 'recovered'
    assert later_entry['previous_segment_id'] == 'head'


def test_head_priority_splices_tail_and_leaves_priority_capacity_and_fairness_intact(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', 'true')
    queue = Scheduler(MemoryStore())
    queue.enqueue(item('newer', capture=20), 0)
    queue.enqueue(item('head', capture=10), 0)
    queue.enqueue(item('fresh', owner='fresh', priority=Priority.FRESH), 0)
    assert queue.pull(1)[0].item.segment_id == 'fresh'
    assert queue.pull(2)[0].item.segment_id == 'head'
    queue.enqueue(item('after', capture=30), 3)
    assert [v.item.segment_id for v in queue.pull(4, 2)] == ['newer', 'after']


def test_head_owner_budget_is_bounded_and_default_off_adds_no_pending_query(monkeypatch):
    from utils.batch_pipeline import scheduler

    store = MemoryStore()
    queue = Scheduler(store)
    for sid, capture in [('new', 20), ('middle', 30), ('head', 10)]:
        queue.enqueue(item(sid, capture=capture), 0)
    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', 'true')
    monkeypatch.setattr(scheduler, 'HEAD_OWNER_BUDGET', 0)
    assert queue.pull(1)[0].item.segment_id == 'new'
    monkeypatch.delenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED')
    monkeypatch.setattr(MemoryTransaction, 'first_pending', lambda *_: pytest.fail('dark priority queried head'))
    assert queue.pull(2)[0].item.segment_id == 'middle'


def test_head_promotion_never_buffers_link_writes_for_privacy_fenced_job(monkeypatch):
    from dataclasses import replace
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', 'true')
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('newer', capture=20), 0)
    queue.enqueue(replace(item('head', capture=10), conversation_id='deleted'), 0)
    check = MemoryTransaction.check_privacy

    def privacy(tx, uid, conversation_ids=(), expected_generation=None):
        if 'deleted' in conversation_ids:
            raise BatchPrivacyBlocked('synthetic deletion')
        return check(tx, uid, conversation_ids, expected_generation)

    monkeypatch.setattr(MemoryTransaction, 'check_privacy', privacy)
    assert queue.pull(1)[0].item.segment_id == 'newer'
    assert store.rows['jobs', 'head']['state'] == 'ready'
    assert store.rows['jobs', 'head']['next'] == ''
    assert queue.pull(2) == []


def test_head_lookup_budget_is_shared_by_all_visited_owners(monkeypatch):
    from utils.batch_pipeline import scheduler

    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', 'true')
    monkeypatch.setattr(scheduler, 'HEAD_OWNER_BUDGET', 1)
    store = MemoryStore()
    queue = Scheduler(store)
    other = colliding_owner('heavy')
    for owner in ('heavy', other):
        queue.enqueue(item('new-' + owner, owner=owner, capture=20, duration=100), 0)
        queue.enqueue(item('head-' + owner, owner=owner, capture=10), 0)
    calls = []
    first = MemoryTransaction.first_pending

    def count(tx, key):
        calls.append(key)
        return first(tx, key)

    monkeypatch.setattr(MemoryTransaction, 'first_pending', count)
    assert queue.pull(1)
    assert len(calls) == 1


def test_unleasable_merge_head_never_splices_ahead_of_eligible_fifo(monkeypatch):
    from dataclasses import replace
    from utils.batch_pipeline.contracts import PoolCapacity

    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', 'true')
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(replace(item('fifo', capture=20, duration=10), unit_kind='capture_span'), 0)
    queue.enqueue(replace(item('head', capture=10, duration=121), unit_kind='capture_span'), 0)
    queue.enqueue(replace(item('tail', capture=30, duration=10), unit_kind='capture_span'), 0)
    capacity = PoolCapacity(1, 1, max_item_seconds=120)
    lease = queue.pull(1, capacity=capacity)[0]
    assert lease.item.segment_id == 'fifo'
    key = f'{int(Priority.DEEP)}_{owner_key("heavy")}'
    assert store.rows['queues', key]['head'] == 'head'
    assert store.rows['queues', key]['tail'] == 'tail'
    assert store.rows['jobs', 'head']['next'] == 'tail'
    assert store.rows['jobs', 'head']['state'] == 'ready'
    assert queue.complete(WorkResult('fifo', 'gs://synthetic/result'), lease.token, 2)
    assert OrderedMerge(store).commit_next('heavy', 3) is None
    # The ordinary batch pool can still lease the skipped ordered head.
    assert Scheduler(store).pull(3)[0].item.segment_id == 'head'


@pytest.fixture
def reverse_capture_run(monkeypatch):
    # Execute the snapshot-store workload in setup, as the virtual-clock suite
    # does; the fast-unit call-phase budget measures the ordering assertions.
    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', 'true')
    store = MemoryStore()
    queue = Scheduler(store)
    for n in reversed(range(160)):
        queue.enqueue(item(f's{n:03}', capture=n), 0)
    merge = OrderedMerge(store)
    receipts = []
    for n in range(160):
        lease = queue.pull(10 + n)[0]
        accepted = queue.complete(WorkResult(lease.item.segment_id, 'gs://synthetic/result'), lease.token, 10 + n)
        entry = merge.commit_next('heavy', 10 + n)
        receipts.append((lease.item.segment_id, accepted, entry))
    return receipts, queue.pull(1000)


def test_indexed_head_beyond_64_preserves_all_links_and_order(reverse_capture_run):
    receipts, remaining = reverse_capture_run
    assert len(receipts) == 160
    for n, (segment_id, accepted, entry) in enumerate(receipts):
        assert segment_id == f's{n:03}'
        assert accepted
        assert entry['segment_id'] == segment_id
        assert entry['previous_segment_id'] == (f's{n-1:03}' if n else None)
    assert remaining == []


def test_head_metrics_and_missing_predecessor_fail_closed(monkeypatch):
    from prometheus_client import CollectorRegistry
    from utils.batch_pipeline.metrics import QueueMetrics
    from utils.batch_pipeline import scheduler

    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', 'true')
    registry = CollectorRegistry()
    metrics = QueueMetrics(registry)
    store = MemoryStore()
    queue = Scheduler(store, metrics=metrics)
    queue.enqueue(item('later', capture=20), 0)
    queue.enqueue(item('head', capture=10), 0)
    monkeypatch.setattr(MemoryTransaction, 'ready_predecessor', lambda *_: None)
    assert queue.pull(20)[0].item.segment_id == 'later'
    labels = {'priority': 'deep', 'worker_release': 'unscoped', 'namespace': 'unscoped'}
    assert registry.get_sample_value('omi_batch_pipeline_head_not_found_total', labels) == 1
    assert registry.get_sample_value('omi_batch_pipeline_predecessor_ready_age_seconds_sum', labels) == 20
    monkeypatch.setattr(scheduler, 'HEAD_OWNER_BUDGET', 0)
    assert queue.pull(21)[0].item.segment_id == 'head'
    assert registry.get_sample_value('omi_batch_pipeline_head_budget_exhausted_total', labels) == 1


def test_ready_predecessor_ignores_stale_leased_links(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', 'true')
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('leased', capture=0), 0)
    queue.enqueue(item('fifo', capture=20), 0)
    slow = queue.pull(1)[0]
    queue.enqueue(item('head', capture=10), 2)
    # A prior lease can retain the same next link; it must never be rewritten.
    store.rows['jobs', 'leased']['next'] = 'head'
    assert queue.complete(WorkResult('leased', 'gs://synthetic/result'), slow.token, 3)
    assert OrderedMerge(store).commit_next('heavy', 3)
    assert queue.pull(4)[0].item.segment_id == 'head'
    assert store.rows['jobs', 'leased']['next'] == 'head'
    assert queue.pull(4)[0].item.segment_id == 'fifo'


def _fail_on_call(queue, monkeypatch, failing_call, error):
    original, calls = queue._pull_one, [0]

    def pull_one(*args, **kwargs):
        calls[0] += 1
        if calls[0] == failing_call:
            raise error
        return original(*args, **kwargs)

    monkeypatch.setattr(queue, '_pull_one', pull_one)


def test_partial_pull_failure_hands_back_committed_leases_instead_of_stranding_them(monkeypatch):
    store = MemoryStore()
    queue = Scheduler(store)
    for n, owner in enumerate(('a', 'b', 'c')):
        queue.enqueue(item(owner, owner=owner, capture=n), 0)
    _fail_on_call(queue, monkeypatch, 3, RuntimeError('synthetic Aborted on lease 3'))
    pulled = queue.pull(1, 3)
    assert len(pulled) == 2
    for lease in pulled:
        job = store.rows['jobs', lease.item.segment_id]
        assert job['state'] == 'leased' and job['token'] == lease.token and job['attempt'] == 1
        assert queue.complete(WorkResult(lease.item.segment_id, 'gs://results/x'), lease.token, 2)
    # Lease 3 never committed: its job is still ready and claimable at once.
    (rest,) = [v for v in ('a', 'b', 'c') if v not in {lease.item.segment_id for lease in pulled}]
    assert store.rows['jobs', rest]['state'] == 'ready'
    monkeypatch.undo()
    assert [v.item.segment_id for v in queue.pull(2, 3)] == [rest]


def test_first_lease_failure_still_raises_with_nothing_leased(monkeypatch):
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('a'), 0)
    _fail_on_call(queue, monkeypatch, 1, ValueError('synthetic'))
    with pytest.raises(ValueError):
        queue.pull(1, 3)
    assert store.rows['jobs', 'a']['state'] == 'ready'


def test_post_commit_telemetry_failure_never_drops_an_issued_lease(monkeypatch):
    from utils.batch_pipeline import scheduler as module

    class BrokenMetrics:
        def record(self, *args, **kwargs):
            raise RuntimeError('metrics down')

        def record_head(self, *args, **kwargs):
            raise RuntimeError('metrics down')

    def broken_observations(observations):
        raise RuntimeError('policy telemetry down')

    monkeypatch.setattr(module, 'record_policy_observations', broken_observations)
    store = MemoryStore()
    queue = Scheduler(store, metrics=BrokenMetrics())
    queue.enqueue(item('a'), 0)
    queue.enqueue(item('b', capture=2), 0)
    pulled = queue.pull(1, 2)
    assert [v.item.segment_id for v in pulled] == ['a', 'b']
    assert all(store.rows['jobs', v.item.segment_id]['token'] == v.token for v in pulled)


def test_packing_sample_runs_after_commit_and_cohort_completes_once(monkeypatch):
    from prometheus_client import CollectorRegistry
    from utils.batch_pipeline import scheduler as module
    from utils.batch_pipeline.metrics import QueueMetrics

    registry = CollectorRegistry()
    metrics = QueueMetrics(registry)
    store = MemoryStore()
    queue = Scheduler(store, metrics=metrics)
    sampled = []

    def observe(sample_store, owner, segment, priority, attempt, when, ceiling, later):
        assert sample_store.rows['jobs', segment]['state'] == 'leased'
        sampled.append(segment)
        raise RuntimeError('diagnostics unavailable')

    monkeypatch.setattr(module, 'packing_sampled', lambda token, rate: rate > 0)
    monkeypatch.setattr(metrics.packing, 'observe', observe)
    monkeypatch.setenv('BATCH_PIPELINE_PACKING_SAMPLE_RATE', '0')
    queue.enqueue(item('off'), 0)
    assert queue.pull(1)[0].item.segment_id == 'off'
    assert sampled == []
    monkeypatch.setenv('BATCH_PIPELINE_PACKING_SAMPLE_RATE', '0.001')
    queue.enqueue(item('on', capture=2), 2)
    store.rows['jobs', 'on']['packing_observation'] = {'version': 1, 'entitlement': 'trial', 'age': '1h_to_6h'}
    lease = queue.pull(3)[0]
    assert lease.item.segment_id == 'on' and sampled == ['on']
    assert 'packing_observation' not in lease.item.to_dict()
    result = WorkResult('on', 'gs://results/on')
    assert queue.complete(result, lease.token, 4)
    assert queue.complete(result, lease.token, 5)
    labels = {'event': 'completed', 'entitlement': 'trial', 'source_age': '1h_to_6h'}
    assert registry.get_sample_value('omi_batch_pipeline_packing_cohort_units_total', labels) == 1


def test_release_expires_lease_now_with_expiry_semantics_and_fences_stale_tokens():
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(item('a'), 0)
    first = queue.pull(1)[0]
    assert not queue.release('a', 'stale-token', 2)
    assert queue.release('a', first.token, 2)
    job = store.rows['jobs', 'a']
    # Same transition recover() applies after LEASE_SECONDS, without the wait.
    assert job['state'] == 'retry' and job['attempt'] == 1 and job['token'] == ''
    assert job['available_at'] == 2 + 5 < 1 + LEASE_SECONDS
    assert not queue.release('a', first.token, 3)
    assert queue.recover(7) == 1
    second = queue.pull(7)[0]
    assert second.attempt == 2 and second.token != first.token
    assert not queue.release('a', first.token, 8)
    assert not queue.complete(WorkResult('a', 'gs://results/stale'), first.token, 8)
    assert queue.complete(WorkResult('a', 'gs://results/a'), second.token, 8)
    assert not queue.release('a', second.token, 9)  # Published work is never released.
    assert store.rows['jobs', 'a']['state'] == 'result_ready'


def _count_control_puts(monkeypatch):
    puts = []
    original = MemoryTransaction.put

    def put(self, table, key, value):
        if table == 'control':
            puts.append(key)
        return original(self, table, key, value)

    monkeypatch.setattr(MemoryTransaction, 'put', put)
    return puts


def test_steady_state_admission_does_not_rewrite_its_control_shard(monkeypatch):
    # Every admission and every pull wrote the same 64 shared shards; an identical rewrite
    # only turned concurrent admissions and pulls into commit conflicts.
    monkeypatch.delenv('BATCH_SKIP_UNCHANGED_CONTROL_WRITE_ENABLED', raising=False)
    store = MemoryStore()
    queue = Scheduler(store)
    puts = _count_control_puts(monkeypatch)
    shard = scheduler_control_key(owner_key('heavy'))

    queue.enqueue(item('a', capture=1), now=10)
    assert puts == [shard]  # joins the ring and activates the shard: a real change
    before = deepcopy(store.rows['control', shard])

    queue.enqueue(item('b', capture=2), now=11)
    assert puts == [shard]  # already in the ring, shard active, no backoff to clear
    assert store.rows['control', shard] == before
    assert store.rows['jobs', 'b']['state'] == 'ready'
    assert store.rows['jobs', 'a']['next'] == 'b'


def test_admission_still_writes_control_when_the_shard_changes(monkeypatch):
    monkeypatch.delenv('BATCH_SKIP_UNCHANGED_CONTROL_WRITE_ENABLED', raising=False)
    store = MemoryStore()
    queue = Scheduler(store)
    puts = _count_control_puts(monkeypatch)
    shard = scheduler_control_key(owner_key('heavy'))
    queue.enqueue(item('a', capture=1), now=10)

    # A second owner on the same shard joins its ring.
    mate = colliding_owner('heavy')
    queue.enqueue(item('m', owner=mate, capture=1), now=11)
    assert puts == [shard, shard]
    assert f"{int(Priority.DEEP)}_{owner_key(mate)}" in store.rows['control', shard]['rings'][str(int(Priority.DEEP))]

    # A pull backoff on the shard is cleared by new work.
    store.rows['control', shard][f'p{int(Priority.DEEP)}_batch_available_at'] = 1000.0
    queue.enqueue(item('c', capture=3), now=12)
    assert puts == [shard, shard, shard]
    assert store.rows['control', shard][f'p{int(Priority.DEEP)}_batch_available_at'] == 12


def test_control_write_kill_switch_restores_the_unconditional_write(monkeypatch):
    monkeypatch.setenv('BATCH_SKIP_UNCHANGED_CONTROL_WRITE_ENABLED', 'false')
    store = MemoryStore()
    queue = Scheduler(store)
    puts = _count_control_puts(monkeypatch)
    queue.enqueue(item('a', capture=1), now=10)
    queue.enqueue(item('b', capture=2), now=11)
    assert len(puts) == 2


def test_committed_queue_flow_counts_runnable_ownership_and_skips_blind_writes(monkeypatch):
    from types import SimpleNamespace
    from database import batch_pipeline_queue_flow as flow

    events = []
    monkeypatch.setattr(flow, 'record_queue_rows', lambda queue, event, count: events.append((queue, event, count)))
    job, peer, blind = ('jobs', 'one'), ('jobs', 'two'), ('jobs', 'blind')
    route = {'stt_route': {'stt_route': 'provider'}, 'fresh_capture': False}
    view = SimpleNamespace(
        cache={job: {'state': 'leased'}, peer: {'state': 'provider_running', **route}},
        writes={job: {'state': 'allowance_held'}, blind: {'state': 'ready'}},
        patches={peer: {'state': 'result_ready'}},
        provider_admissions={'one'},
    )
    flow.observe_commit(view)
    assert sorted(events) == sorted(
        [
            ('batch_jobs', 'parked', 1),
            ('batch_allowance', 'parked', 1),
            ('batch_backlog_release', 'in', 1),
            ('provider_stt_outbox', 'in', 1),
        ]
    )
    events.clear()
    view.cache = {job: {'state': 'retry'}, peer: {'state': 'result_ready', **route}}
    view.writes = {job: {'state': 'leased'}}
    view.patches = {peer: {'state': 'committed'}}
    view.provider_admissions.clear()
    flow.observe_commit(view)
    assert events == [('batch_backlog_release', 'done', 1)]


def test_each_committed_row_measures_its_own_stage_admission(monkeypatch):
    from types import SimpleNamespace
    from database import batch_pipeline_queue_flow as flow

    observations = []

    def observe(queue, event, count=1, **age):
        if event == 'done':
            observations.append((queue, count, age))

    monkeypatch.setattr(flow, 'record_queue_rows', observe)
    cache = {
        ('jobs', 'a'): {'state': 'leased', 'enqueued_at': 10, 'available_at': 90},
        ('jobs', 'b'): {'state': 'retry', 'enqueued_at': 20, 'retry_started_at': 85},
        ('jobs', 'c'): {'state': 'result_ready', 'ready_at': 55, 'enqueued_at': 3},
        ('jobs', 'd'): {'state': 'result_ready', 'enqueued_at': 4},
        ('results', 'e'): {'projection_state': 'persisted', 'committed_at': 60, 'projection_finish_due_at': 99},
    }
    view = SimpleNamespace(
        cache=cache,
        writes={},
        provider_admissions=set(),
        patches={
            key: {'projection_state': 'erased'} if key[0] == 'results' else {'state': 'committed'} for key in cache
        },
    )
    flow.observe_commit(view)
    assert sorted(
        (queue, count, age.get('accepted_at', 0), age.get('disposition', '')) for queue, count, age in observations
    ) == [
        ('batch_jobs', 1, 10, 'done'),
        ('batch_jobs', 1, 20, 'done'),
        ('batch_projection', 1, 60, 'deleted'),
        ('batch_result_ready', 1, 0, ''),
        ('batch_result_ready', 1, 55, 'released'),
    ]


# The flush authority refuses a revoked journal generation (#27974): the pull probes must park it first,
# or one revoked head fails every pull on its shard.
def test_scheduler_parks_a_revoked_journal_head_instead_of_staging_it(monkeypatch):
    from dataclasses import replace

    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    probed = []

    def journal(tx, uid, generation):
        probed.append(generation)
        if generation == 5:
            raise BatchPrivacyBlocked('recording_privacy_changed')

    monkeypatch.setattr(MemoryTransaction, '_check_journal_generation', journal, raising=False)
    queue = Scheduler(MemoryStore())
    queue.enqueue(replace(item('revoked'), journal_generation=5), 0)
    queue.enqueue(replace(item('open', owner=colliding_owner('heavy')), journal_generation=6), 0)
    queue.enqueue(item('plain', owner=colliding_owner('light')), 0)
    leased = {lease.item.segment_id for lease in queue.pull(10, 10)}
    assert 'revoked' not in leased and {'open', 'plain'} <= leased
    assert 5 in probed and None not in probed  # non-journal jobs read no journal state


@pytest.mark.parametrize('reason', ['privacy', 'pool_duration'])
def test_shadow_counts_distinct_blocked_fifo_units_without_mutating_pull_state(reason):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from utils.batch_pipeline.claimable_ready import classify
    from utils.batch_pipeline.queue_transaction import PullTransaction

    store = MemoryStore()
    queue = Scheduler(store)
    for name in ('head', 'second', 'third'):
        queue.enqueue(replace(item(name, duration=31 if name == 'head' else 1), conversation_id=name), 100)
    original = deepcopy(store.rows)
    tx = PullTransaction(MemoryTransaction(store.rows))
    if reason == 'privacy':

        def check(uid, ids, generation):
            if 'head' in ids:
                raise BatchPrivacyBlocked('conversation_deleted')

        tx._tx.check_privacy = check
    jobs = {key: v for (table, key), v in store.rows.items() if table == 'jobs'}
    owner = jobs['head']['owner_key']
    args = (tx, jobs, store.rows['queues', f'2_{owner}'], store.rows['control', scheduler_control_key(owner)], 100, 30)
    for _ in range(2):
        counts = next(classify(*args, False))
        assert counts[reason] == 1 and counts['behind_' + reason] == 2 and counts[None] == 0
    # A protected candidate can splice only through an authorized predecessor.
    counts = next(classify(*args, True))
    assert counts[None] == (1 if reason == 'privacy' else 2)
    assert store.rows == original


def test_shadow_uses_scheduler_frame_tolerance_and_counts_multi_lease_tail():
    from utils.batch_pipeline.claimable_ready import classify, Incomplete
    from utils.batch_pipeline.queue_transaction import PullTransaction

    store = MemoryStore()
    scheduler = Scheduler(store)
    for key in ('a', 'b', 'c'):
        scheduler.enqueue(item(key, duration=3600.0000005), 10)
    jobs = {key: v for (table, key), v in store.rows.items() if table == 'jobs'}
    owner = jobs['a']['owner_key']
    queue = store.rows['queues', f'2_{owner}']
    shard = store.rows['control', scheduler_control_key(owner)]
    args = (PullTransaction(MemoryTransaction(store.rows)), jobs, queue, shard, 11, 3600, False)
    assert next(classify(*args))[None] == 3
    jobs['b']['compute_decision'] = {'outcome': 'held'}
    assert next(classify(*args))[None] == 2
    shard['p2_batch_available_at'] = 20
    assert next(classify(*args))['shard_backoff'] == 2
    jobs['c']['next'] = 'a'
    with pytest.raises(Incomplete):
        next(classify(*args))
    jobs['c']['next'] = 'missing'
    with pytest.raises(Incomplete):
        next(classify(*args))


def test_shadow_parked_stock_counts_whole_fifo_after_one_failed_head_probe():
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from utils.batch_pipeline.claimable_ready import classify

    owner = owner_key('synthetic')
    count = 11_000
    jobs = {
        str(i): {
            'segment_id': str(i),
            'owner_id': 'synthetic',
            'owner_key': owner,
            'priority': int(Priority.DEEP),
            'state': 'ready',
            'merge_pending': True,
            'compute_decision': {'outcome': 'unattempted'},
            'available_at': 1,
            'duration_seconds': 10,
            'next': str(i + 1) if i + 1 < count else '',
        }
        for i in range(count)
    }
    tx = Mock()
    tx.probe_write_privacy.side_effect = BatchPrivacyBlocked('account_missing')
    queue = {'head': '0', 'tail': str(count - 1)}
    control = {'rings': {'2': [f'2_{owner}']}, 'p2_active': True, 'p2_batch_available_at': 0, 'p2_service': 0}
    counts = next(classify(tx, jobs, queue, control, 10, 30, False))
    assert counts[None] == 0 and counts['privacy'] == 1 and counts['behind_privacy'] == count - 1
    tx.probe_write_privacy.assert_called_once()
    control['rings']['2'].clear()
    unlinked = next(classify(tx, jobs, queue, control, 10, 30, False))
    assert unlinked == {'unlinked': count}
    tx.probe_write_privacy.assert_called_once()


def test_retained_native_retry_without_compute_rpc_cannot_lease():
    store = MemoryStore()
    queue = Scheduler(store)
    queue.enqueue(replace(item('a'), conversation_id='record'), 0)
    store.rows['jobs', 'a']['projection_binding'] = {'native_record': True, 'target_conversation_id': 'record'}
    assert queue.pull(0)[0].attempt == 1
    assert queue.recover(121) == 1
    store.rows['conversations', 'heavy/record'] = {'retained_without_transcription_at': False}
    assert queue.recover(126) == 1
    assert not queue.pull(126)
    assert store.rows['jobs', 'a']['state'] == 'ready'
    assert store.rows['jobs', 'a']['audio_uri'] == 'gs://synthetic/a'
