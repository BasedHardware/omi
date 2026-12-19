"""Capacity follows attempt eligibility, not parked queue age or replica count."""

from prometheus_client import CollectorRegistry
import pytest
from unittest.mock import MagicMock

from database.batch_pipeline_store import ready_for_capacity
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, item
from utils.batch_pipeline.metrics import QueueMetrics
from utils.batch_pipeline.scheduler import Scheduler


@pytest.mark.parametrize('reason', ['allowance_exhausted', 'privacy_blocked', None])
def test_old_worker_refusal_cannot_turn_parked_requeue_into_capacity(monkeypatch, reason):
    monkeypatch.setenv('BATCH_ALLOWANCE_PARK_ENABLED', 'off')  # Legacy recovery under rollback.
    store = MemoryStore()
    scheduler = Scheduler(store)
    scheduler.enqueue(item('held'), 100)
    assert store.rows['jobs', 'held']['compute_decision'] == {'outcome': 'unattempted'}
    lease = scheduler.pull(101)[0]
    assert scheduler.defer('held', lease.token, 102, 30, held_reason=reason, admission_refused=True)
    scheduler.recover(1000)
    job = store.rows['jobs', 'held']
    assert job['state'] == 'ready' and job['merge_pending']
    # Existing workers already implement these transitions. No new boolean
    # eligibility bit can be left true by a mixed-version worker.
    assert (job.get('compute_decision') or {}).get('outcome') not in {'unattempted', 'allowed'}


def test_repeated_enqueue_does_not_reclassify_legacy_debt():
    store = MemoryStore()
    scheduler = Scheduler(store)
    work = item('legacy')
    assert scheduler.enqueue(work, 100)
    store.rows['jobs', 'legacy'].pop('compute_decision')
    assert not scheduler.enqueue(work, 101)
    assert 'compute_decision' not in store.rows['jobs', 'legacy']


def test_shutdown_refund_preserves_first_attempt_capacity_without_allowing_compute():
    store = MemoryStore()
    scheduler = Scheduler(store)
    scheduler.enqueue(item('refund'), 100)
    lease = scheduler.pull(101)[0]
    assert scheduler.defer('refund', lease.token, 102, 1)
    scheduler.recover(1000)
    assert store.rows['jobs', 'refund']['compute_decision'] == {'outcome': 'unattempted'}
    assert not store.rows['jobs', 'refund'].get('compute_admission_token')


class CapacityStore(MemoryStore):
    def __init__(self):
        super().__init__()
        self.counts = [4, 2, 0]
        self.fail_priority = None

    def ready_for_capacity(self, priority, now):
        if priority == self.fail_priority:
            raise RuntimeError('capacity sample unavailable')
        return self.counts[priority]


def test_three_priority_capacity_sample_is_atomic_and_never_missing_as_zero():
    registry = CollectorRegistry()
    metrics = QueueMetrics(registry, worker_release='synthetic', namespace='synthetic', capacity_sampling=True)
    store = CapacityStore()
    scope = {'worker_release': 'synthetic', 'namespace': 'synthetic'}
    metrics.refresh(store, 100)
    assert registry.get_sample_value('omi_batch_pipeline_capacity_refreshed_at_seconds', scope) == 100
    for priority, count in zip(('fresh', 'recent', 'deep'), (4, 2, 0)):
        assert (
            registry.get_sample_value('omi_batch_pipeline_admissible_ready_units', {**scope, 'priority': priority})
            == count
        )
    store.counts = [0, 0, 0]
    store.fail_priority = 1
    metrics.refresh(store, 200)
    assert registry.get_sample_value('omi_batch_pipeline_capacity_refreshed_at_seconds', scope) == 100
    assert registry.get_sample_value('omi_batch_pipeline_admissible_ready_units', {**scope, 'priority': 'fresh'}) == 4


def test_never_observed_capacity_has_no_fresh_clock():
    registry = CollectorRegistry()
    metrics = QueueMetrics(registry, capacity_sampling=True)
    store = CapacityStore()
    store.fail_priority = 0
    metrics.refresh(store, 100)
    assert registry.get_sample_value(
        'omi_batch_pipeline_capacity_refreshed_at_seconds', {'worker_release': 'unscoped', 'namespace': 'unscoped'}
    ) in (None, 0)


def test_serving_metrics_never_scan_worker_capacity():
    class ServingStore(MemoryStore):
        def ready_for_capacity(self, priority, now):
            pytest.fail('serving request must not run GPU capacity aggregates')

    registry = CollectorRegistry()
    metrics = QueueMetrics(registry)
    metrics.refresh(ServingStore(), 100)
    assert registry.get_sample_value(
        'omi_batch_pipeline_capacity_refreshed_at_seconds', {'worker_release': 'unscoped', 'namespace': 'unscoped'}
    ) in (None, 0)


def capacity_client(value):
    client = MagicMock()
    query = client.collection.return_value
    query.where.return_value = query
    query.count.return_value.get.return_value = [[type('Count', (), {'value': value})()]]
    return client


def test_real_firestore_sdk_zero_count_is_valid_empty_capacity():
    from google.cloud.firestore_v1.base_aggregation import _query_response_to_result
    from google.cloud.firestore_v1.types.firestore import RunAggregationQueryResponse

    response = RunAggregationQueryResponse(result={'aggregate_fields': {'count': {'integer_value': 0}}})
    result = _query_response_to_result(response)[0].value
    assert type(result) is float and result == 0.0
    assert ready_for_capacity(capacity_client(result), 'synthetic', 0, 100) == 0


@pytest.mark.parametrize('value', [0, 7])
def test_firestore_integer_capacity(value):
    assert ready_for_capacity(capacity_client(value), 'synthetic', 0, 100) == value


@pytest.mark.parametrize('value', [None, True, -1, 1.5, float('nan'), float('inf')])
def test_malformed_firestore_count_never_becomes_zero(value):
    with pytest.raises(ValueError, match='nonnegative integer'):
        ready_for_capacity(capacity_client(value), 'synthetic', 0, 100)


def _shadow_snapshot(monkeypatch, jobs, extra=None, *, omit=False, overflow=False):
    from types import SimpleNamespace
    from tests.unit.fixtures.offline_firestore_sdk import OfflineFirestoreClient
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.scheduler import owner_key

    client = OfflineFirestoreClient(project='synthetic')
    namespace = 'batch_pipeline_test_shadow'
    transaction = object()
    view = SimpleNamespace(namespace=namespace, client=client, transaction=transaction)
    rows = {f'{namespace}_{table}/{key}': value for (table, key), value in jobs.items()}
    rows['users/heavy'] = {}
    rows['batch_pipeline_privacy/' + owner_key('heavy')] = {'generation': 0}
    rows.update(extra or {})

    def snapshot(path):
        return SimpleNamespace(
            reference=client.document(path),
            id=path.rsplit('/', 1)[-1],
            exists=path in rows,
            to_dict=lambda: rows.get(path),
        )

    def points(refs, **kwargs):
        assert kwargs['transaction'] is transaction and kwargs['retry'] is None
        assert 0 < kwargs['timeout'] <= 10 and len(refs) <= 256
        assert kwargs['field_paths']
        return [snapshot(ref.path) for ref in reversed(refs)] if not omit else []

    monkeypatch.setattr(client, 'get_all', points)
    monkeypatch.setattr(census, 'read_snapshot', lambda store, body, budget: body(view))
    docs = [snapshot(path) for path in rows if path.startswith(namespace + '_jobs/')]

    def due_rows(*args):
        if overflow:
            raise census.RowBudget('row budget')
        yield from docs

    monkeypatch.setattr(census, 'due_rows', due_rows)
    budget = census.Budget()
    return census.sample(None, 100, budget), budget


@pytest.mark.parametrize('authority', ['ok', 'generation', 'journal', 'deleted', 'redirect', 'private'])
def test_shadow_projects_real_fifo_and_authority_without_writes(monkeypatch, authority):
    from dataclasses import replace
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.scheduler import owner_key
    from utils.batch_pipeline.contracts import Priority

    store = MemoryStore()
    scheduler = Scheduler(store)
    for name in ('one', 'two'):
        scheduler.enqueue(replace(item(name), conversation_id='source'), 20)
    owner = owner_key('heavy')
    store.rows['jobs', 'one']['privacy_generation'] = 0
    monkeypatch.setattr(census, 'stage_name', lambda: 'dev')
    monkeypatch.setattr(census.protected, 'enabled', lambda: False)
    extra = {}
    if authority == 'generation':
        extra['batch_pipeline_privacy/' + owner] = {'generation': 1}
    if authority == 'journal':
        store.rows['jobs', 'one']['journal_generation'] = 2
        extra['pendant_journal_dev/' + owner] = {'generation': 3, 'state': 'open'}
    if authority == 'deleted':
        extra['users/heavy/deleted_conversations/source'] = {}
    if authority == 'redirect':
        extra['users/heavy/conversations/source'] = {'deleted': True, 'sync_merged_into': 'target'}
        extra['users/heavy/deleted_conversations/target'] = {}
    if authority == 'private':
        extra['users/heavy'] = {'data_protection_level': 'e2ee'}
    totals, budget = _shadow_snapshot(monkeypatch, store.rows, extra)
    assert budget.rows == 2 and 0 < budget.points <= census.MAX_POINTS
    assert set(totals) == set(census.PRIORITIES)
    counts = totals[Priority.DEEP]
    assert counts[None] == (2 if authority == 'ok' else 0)
    assert counts['privacy'] == counts['behind_privacy'] == (0 if authority == 'ok' else 1)
    assert sum(counts.values()) == 2


def test_incomplete_shadow_never_truncates_into_a_count(monkeypatch):
    from utils.batch_pipeline import claimable_ready as census

    store = MemoryStore()
    scheduler = Scheduler(store)
    for key in ('first', 'sentinel'):
        scheduler.enqueue(item(key), 0)
    with pytest.raises(census.Incomplete, match='partial batch'):
        _shadow_snapshot(monkeypatch, store.rows, omit=True)
    monkeypatch.setattr(census, 'MAX_POINTS', 1)
    with pytest.raises(census.Incomplete, match='point budget'):
        _shadow_snapshot(monkeypatch, store.rows)
    monkeypatch.setattr(census, 'MAX_ROWS', 1)
    with pytest.raises(census.Incomplete, match='row budget'):
        _shadow_snapshot(monkeypatch, store.rows)
    monkeypatch.setattr(census, 'TIMEOUT', 0)
    with pytest.raises(census.Incomplete, match='deadline'):
        _shadow_snapshot(monkeypatch, store.rows)


def test_claimable_scan_uses_only_due_projected_metadata_and_overflow_sentinel():
    from utils.batch_pipeline import claimable_ready as census

    client, tx = MagicMock(), object()
    collection = client.collection.return_value
    ready = collection.where.return_value
    due = ready.where.return_value
    limited = due.limit.return_value
    count = limited.count.return_value.get
    count.return_value = [[MagicMock(value=0.0)]]
    assert list(census.due_rows(client, 'synthetic', 123, tx, 4)) == []
    assert collection.where.call_args.kwargs['filter'].value == 'ready'
    cutoff = ready.where.call_args.kwargs['filter']
    assert (cutoff.field_path, cutoff.op_string, cutoff.value) == ('available_at', '<=', 123)
    assert 'projection_binding' not in census.JOB_FIELDS
    assert {'audio', 'transcript', 'text', 'content', 'result', 'blob'}.isdisjoint(census.JOB_FIELDS)
    due.limit.assert_called_once_with(census.MAX_ROWS + 1)
    count.assert_called_once_with(transaction=tx, retry=None, timeout=4)
    limited.select.assert_called_once_with(census.JOB_FIELDS)
    stream = limited.select.return_value.stream
    kwargs = stream.call_args.kwargs
    assert kwargs['transaction'] is tx and kwargs['retry'] is None and 0 < kwargs['timeout'] <= 4
    for value in (census.MAX_ROWS + 1, -1, True, 0.5):
        count.return_value = [[MagicMock(value=value)]]
        with pytest.raises(census.Incomplete):
            list(census.due_rows(client, 'synthetic', 123, tx, 4))
    assert stream.call_count == 1
    count.return_value = [[MagicMock(value=1)]]
    with pytest.raises(census.Incomplete, match='partial stream'):
        list(census.due_rows(client, 'synthetic', 123, tx, 4))


def _within_limits_snapshot(
    monkeypatch,
    jobs,
    extra=None,
    *,
    now=100,
    max_ahead=64,
    max_deep=32,
    omit=False,
    budget=None,
):
    from types import SimpleNamespace
    from tests.unit.fixtures.offline_firestore_sdk import OfflineFirestoreClient
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.scheduler import owner_key

    client = OfflineFirestoreClient(project='synthetic')
    namespace = 'batch_pipeline_test_idle'
    transaction = object()
    view = SimpleNamespace(namespace=namespace, client=client, transaction=transaction)
    rows = {f'{namespace}_{table}/{key}': value for (table, key), value in jobs.items()}
    rows.setdefault('users/heavy', {})
    rows.setdefault('batch_pipeline_privacy/' + owner_key('heavy'), {'generation': 0})
    rows.update(extra or {})

    def snapshot(path):
        return SimpleNamespace(
            reference=client.document(path),
            id=path.rsplit('/', 1)[-1],
            exists=path in rows,
            to_dict=lambda: rows.get(path),
        )

    def points(refs, **kwargs):
        assert kwargs['transaction'] is transaction and kwargs['retry'] is None
        assert 0 < kwargs['timeout'] <= 10 and len(refs) <= 256
        assert kwargs['field_paths']
        return [snapshot(ref.path) for ref in reversed(refs)] if not omit else []

    monkeypatch.setattr(client, 'get_all', points)
    monkeypatch.setattr(census, 'read_snapshot', lambda store, body, b: body(view))
    probe_budget = (
        census.Budget(timeout=census.IDLE_PROBE_TIMEOUT, max_points=census.IDLE_PROBE_MAX_POINTS)
        if budget is None
        else budget
    )
    return (
        census.within_limits(None, now, max_ahead=max_ahead, max_deep=max_deep, budget=probe_budget),
        probe_budget,
    )


def test_within_limits_skips_recent_privacy_parked_fifo_without_walking_tail(monkeypatch):
    from dataclasses import replace
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.contracts import Priority
    from utils.batch_pipeline.scheduler import owner_key

    store = MemoryStore()
    scheduler = Scheduler(store)
    for index in range(100):
        scheduler.enqueue(
            replace(item(f'parked-{index}'), owner_id='parked', priority=Priority.RECENT, conversation_id='gone'),
            99,
        )
    for index in range(2):
        scheduler.enqueue(replace(item(f'live-{index}'), owner_id='live', priority=Priority.RECENT), 99)

    monkeypatch.setattr(census, 'stage_name', lambda: 'dev')
    extra = {
        'users/parked': {},
        'batch_pipeline_privacy/' + owner_key('parked'): {'generation': 0},
        'users/parked/deleted_conversations/gone': {},
        'users/live': {},
        'batch_pipeline_privacy/' + owner_key('live'): {'generation': 0},
    }
    idle, budget = _within_limits_snapshot(monkeypatch, store.rows, extra, now=100, max_ahead=64, max_deep=32)
    assert idle is True
    # 64 shards + 2 queues + 3 jobs (1 parked head + 2 live) + small authority set; never walks the 99 behind-privacy jobs.
    assert budget.points < 90


def test_within_limits_skips_deleted_capture_source_fifo_head(monkeypatch):
    from dataclasses import replace
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.contracts import Priority
    from utils.batch_pipeline.scheduler import owner_key

    assert 'capture_source_conversation_id' in census.JOB_FIELDS
    store = MemoryStore()
    scheduler = Scheduler(store)
    for index in range(40):
        scheduler.enqueue(
            replace(
                item(f'receipt-parked-{index}'),
                owner_id='parked-source',
                priority=Priority.DEEP,
                conversation_id=f'receipt-{index}',
                capture_source_conversation_id='source-gone',
            ),
            99,
        )

    monkeypatch.setattr(census, 'stage_name', lambda: 'dev')
    extra = {
        'users/parked-source': {},
        'batch_pipeline_privacy/' + owner_key('parked-source'): {'generation': 0},
        'users/parked-source/deleted_conversations/source-gone': {},
    }
    idle, budget = _within_limits_snapshot(monkeypatch, store.rows, extra, now=100, max_ahead=64, max_deep=32)
    assert idle is True
    # 64 shards + 1 queue + 1 parked head + authority docs; never walks the 39 behind-privacy units.
    assert budget.points < 80


def test_within_limits_stops_early_on_ahead_and_deep_thresholds(monkeypatch):
    from dataclasses import replace
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.contracts import Priority

    store = MemoryStore()
    scheduler = Scheduler(store)
    for index in range(10):
        scheduler.enqueue(replace(item(f'recent-{index}'), priority=Priority.RECENT), 50)
    monkeypatch.setattr(census, 'stage_name', lambda: 'dev')
    idle_at_5, budget_at_5 = _within_limits_snapshot(monkeypatch, store.rows, max_ahead=5, max_deep=32)
    assert idle_at_5 is False
    idle_at_11, budget_at_11 = _within_limits_snapshot(monkeypatch, store.rows, max_ahead=11, max_deep=32)
    assert idle_at_11 is True
    assert budget_at_5.points < budget_at_11.points

    deep_store = MemoryStore()
    deep_scheduler = Scheduler(deep_store)
    for index in range(5):
        deep_scheduler.enqueue(replace(item(f'deep-{index}'), priority=Priority.DEEP), 50)
    assert _within_limits_snapshot(monkeypatch, deep_store.rows, max_ahead=64, max_deep=5)[0] is False
    assert _within_limits_snapshot(monkeypatch, deep_store.rows, max_ahead=64, max_deep=6)[0] is True


def test_within_limits_skips_duration_blocked_head_without_walking_tail(monkeypatch):
    from dataclasses import replace
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.contracts import Priority

    dur_store = MemoryStore()
    dur_scheduler = Scheduler(dur_store)
    for index in range(10):
        dur_scheduler.enqueue(replace(item(f'long-{index}'), priority=Priority.RECENT, duration_seconds=7200.0), 50)
    monkeypatch.setattr(census, 'stage_name', lambda: 'dev')
    monkeypatch.setenv('BATCH_PIPELINE_UNIT_SECONDS', '3600')
    idle_dur, budget_dur = _within_limits_snapshot(monkeypatch, dur_store.rows, max_ahead=5, max_deep=32)
    assert idle_dur is True
    assert budget_dur.points < 80


def test_within_limits_skips_not_yet_due_head_and_counts_due_follower(monkeypatch):
    from dataclasses import replace
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.contracts import Priority

    store = MemoryStore()
    scheduler = Scheduler(store)
    scheduler.enqueue(replace(item('future'), priority=Priority.RECENT), 50)
    scheduler.enqueue(replace(item('due-1'), priority=Priority.RECENT), 50)
    scheduler.enqueue(replace(item('due-2'), priority=Priority.RECENT), 50)
    store.rows['jobs', 'future']['available_at'] = 200
    monkeypatch.setattr(census, 'stage_name', lambda: 'dev')
    assert _within_limits_snapshot(monkeypatch, store.rows, now=100, max_ahead=2, max_deep=32)[0] is False
    assert _within_limits_snapshot(monkeypatch, store.rows, now=100, max_ahead=3, max_deep=32)[0] is True


def test_within_limits_fails_closed_on_broken_fifo_or_budget(monkeypatch):
    from dataclasses import replace
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.contracts import Priority
    from utils.batch_pipeline.scheduler import owner_key

    store = MemoryStore()
    scheduler = Scheduler(store)
    scheduler.enqueue(replace(item('first'), priority=Priority.RECENT), 50)
    scheduler.enqueue(replace(item('second'), priority=Priority.RECENT), 50)
    monkeypatch.setattr(census, 'stage_name', lambda: 'dev')

    with pytest.raises(census.Incomplete, match='partial batch'):
        _within_limits_snapshot(monkeypatch, store.rows, omit=True)
    with pytest.raises(census.Incomplete, match='point budget'):
        _within_limits_snapshot(monkeypatch, store.rows, budget=census.Budget(max_points=10))
    with pytest.raises(census.Incomplete, match='deadline'):
        _within_limits_snapshot(monkeypatch, store.rows, budget=census.Budget(timeout=0))

    # Tail mismatch fails closed.
    qkey = f'{int(Priority.RECENT)}_{owner_key("heavy")}'
    bad_tail = dict(store.rows)
    bad_tail['queues', qkey] = {**store.rows['queues', qkey], 'tail': 'other'}
    with pytest.raises(census.Incomplete, match='tail mismatch'):
        _within_limits_snapshot(monkeypatch, bad_tail)

    # Missing link fails closed.
    missing = {k: v for k, v in store.rows.items() if k != ('jobs', 'second')}
    with pytest.raises(census.Incomplete, match='missing ready link'):
        _within_limits_snapshot(monkeypatch, missing)

    # Cycle fails closed.
    cyclic = dict(store.rows)
    cyclic['jobs', 'second'] = {**store.rows['jobs', 'second'], 'next': 'first'}
    with pytest.raises(census.Incomplete, match='broken FIFO'):
        _within_limits_snapshot(monkeypatch, cyclic)


def test_row_budget_overflow_publishes_bounded_ring_census(monkeypatch):
    """SCA-5987: a due count above MAX_ROWS walks ring heads instead of emptying the gauge."""
    from dataclasses import replace
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.contracts import Priority
    from utils.batch_pipeline.scheduler import owner_key

    store = MemoryStore()
    scheduler = Scheduler(store)
    for index in range(100):
        scheduler.enqueue(
            replace(item(f'parked-{index}'), owner_id='parked', priority=Priority.RECENT, conversation_id='gone'), 99
        )
    for index in range(3):
        scheduler.enqueue(replace(item(f'live-{index}'), owner_id='live', priority=Priority.RECENT), 99)
    scheduler.enqueue(replace(item('deep-0'), owner_id='live', priority=Priority.DEEP), 99)
    monkeypatch.setattr(census, 'stage_name', lambda: 'dev')
    monkeypatch.setattr(census.protected, 'enabled', lambda: False)
    extra = {
        'users/parked': {},
        'batch_pipeline_privacy/' + owner_key('parked'): {'generation': 0},
        'users/parked/deleted_conversations/gone': {},
        'users/live': {},
        'batch_pipeline_privacy/' + owner_key('live'): {'generation': 0},
    }
    totals, budget = _shadow_snapshot(monkeypatch, store.rows, extra, overflow=True)
    assert budget.bounded is True and budget.rows == 0
    assert set(totals) == set(census.PRIORITIES)
    assert totals[Priority.RECENT] == {None: 3, 'privacy': 1}
    assert totals[Priority.DEEP] == {None: 1}
    assert totals[Priority.FRESH] == {}
    # 64 shards + 3 queues + 5 jobs + authority; never walks the 99 links behind the parked head.
    assert budget.points < 100

    # The walk stops at the cap: past HPA saturation every count scales identically.
    monkeypatch.setattr(census, 'BOUNDED_MAX_UNITS', 2)
    totals, capped = _shadow_snapshot(monkeypatch, store.rows, extra, overflow=True)
    assert sum(row[None] for row in totals.values()) == 2 and capped.points < budget.points

    # A backed-off shard priority is not reachable, as in the full census.
    from config.batch_pipeline import scheduler_control_key

    shard = scheduler_control_key(owner_key('live'))
    backed_off = dict(store.rows)
    backed_off['control', shard] = {**store.rows['control', shard], f'p{int(Priority.RECENT)}_batch_available_at': 500}
    monkeypatch.setattr(census, 'BOUNDED_MAX_UNITS', 1_024)
    totals, _ = _shadow_snapshot(monkeypatch, backed_off, extra, overflow=True)
    assert totals[Priority.RECENT][None] == 0 and totals[Priority.DEEP] == {None: 1}


def test_bounded_census_counts_foreground_before_idle_only_deep(monkeypatch):
    """SCA-5987 (2026-12-18): a 175k DEEP backlog filled the 1,024 cap in shard order, so the
    walk could stop before a later shard's RECENT FIFO. The HPA sizes on FRESH + RECENT only,
    so those rings are walked first; DEEP keeps the remaining cap."""
    from dataclasses import replace
    from config.batch_pipeline import SCHEDULER_SHARDS, scheduler_control_key
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.contracts import Priority
    from utils.batch_pipeline.scheduler import owner_key

    def shard(owner):
        return scheduler_control_key(owner_key(owner))

    last = f'scheduler_{SCHEDULER_SHARDS - 1:02d}'
    candidates = (f'owner-{index}' for index in range(100_000))
    recent_owner = next(owner for owner in candidates if shard(owner) == last)
    # One batch of ring heads (64) of DEEP FIFOs, all in shards walked before the RECENT one.
    deep_owners = [owner for owner in (f'deep-{index}' for index in range(400)) if shard(owner) != last][:64]
    assert len(deep_owners) == census.IDLE_PROBE_HEAD_BATCH
    store = MemoryStore()
    scheduler = Scheduler(store)
    for owner in deep_owners:
        scheduler.enqueue(replace(item(f'{owner}-unit', owner), priority=Priority.DEEP), 99)
    for index in range(2):
        scheduler.enqueue(replace(item(f'recent-{index}', recent_owner), priority=Priority.RECENT), 99)
    monkeypatch.setattr(census, 'stage_name', lambda: 'dev')
    monkeypatch.setattr(census.protected, 'enabled', lambda: False)
    extra = {}
    for owner in (*deep_owners, recent_owner):
        extra['users/' + owner] = {}
        extra['batch_pipeline_privacy/' + owner_key(owner)] = {'generation': 0}

    # Shard order alone would stop on the 64 DEEP heads and report RECENT as 0.
    monkeypatch.setattr(census, 'BOUNDED_MAX_UNITS', 64)
    totals, budget = _shadow_snapshot(monkeypatch, store.rows, extra, overflow=True)
    assert budget.bounded is True
    assert totals[Priority.RECENT] == {None: 2}
    assert totals[Priority.DEEP] == {None: 62}
    assert totals[Priority.FRESH] == {}

    # Uncapped, every unit counts, as before.
    monkeypatch.setattr(census, 'BOUNDED_MAX_UNITS', 1_024)
    totals, _ = _shadow_snapshot(monkeypatch, store.rows, extra, overflow=True)
    assert totals[Priority.RECENT] == {None: 2} and totals[Priority.DEEP] == {None: 64}


def test_bounded_ring_census_still_fails_closed(monkeypatch):
    from utils.batch_pipeline import claimable_ready as census

    store = MemoryStore()
    scheduler = Scheduler(store)
    for key in ('first', 'second'):
        scheduler.enqueue(item(key), 0)
    monkeypatch.setattr(census, 'stage_name', lambda: 'dev')
    with pytest.raises(census.Incomplete, match='partial batch'):
        _shadow_snapshot(monkeypatch, store.rows, omit=True, overflow=True)
    monkeypatch.setattr(census, 'MAX_POINTS', 10)
    with pytest.raises(census.Incomplete, match='point budget'):
        _shadow_snapshot(monkeypatch, store.rows, overflow=True)
    monkeypatch.setattr(census, 'MAX_POINTS', 8_192)
    missing = {k: v for k, v in store.rows.items() if k != ('jobs', 'second')}
    with pytest.raises(census.Incomplete, match='missing ready link'):
        _shadow_snapshot(monkeypatch, missing, overflow=True)


def test_bounded_census_counts_nothing_behind_prod_parked_heads(monkeypatch):
    """SCA-5987 prod shape (2026-12-17): all 44 ring heads failed privacy for one of four reasons
    while about 20.9k admissible units sat behind them. Each such FIFO counts 0 reachable (only
    its head, under 'privacy'), a healthy FIFO still counts, and the walk caps at 1,024."""
    from dataclasses import replace
    from utils.batch_pipeline import claimable_ready as census
    from utils.batch_pipeline.contracts import Priority
    from utils.batch_pipeline.scheduler import owner_key

    store = MemoryStore()
    scheduler = Scheduler(store)

    def fifo(owner, head_conversation, behind, priority=Priority.RECENT):
        scheduler.enqueue(
            replace(item(f'{owner}-head', owner), priority=priority, conversation_id=head_conversation), 99
        )
        for index in range(behind):
            # Units behind a parked head would pass the gate on their own (no conversation doc yet).
            work = replace(item(f'{owner}-{index}', owner), priority=priority, conversation_id=f'{owner}-span-{index}')
            scheduler.enqueue(work, 99)

    parked = {
        'tombstoned': 'gone',  # deleted conversation with a tombstone (24 of 44 heads)
        'sync-off': 'live-capture',  # batch_live_v1 conversation, account cloud sync off (14)
        'pending-deletion': 'any',  # account in pending_deletion (5)
    }
    for owner, conversation in parked.items():
        fifo(owner, conversation, 10)
    fifo('held', 'any', 10, Priority.DEEP)  # owner privacy hold (1)
    fifo('live', 'live-head', 4)
    monkeypatch.setattr(census, 'stage_name', lambda: 'dev')
    monkeypatch.setattr(census.protected, 'enabled', lambda: False)
    extra = {}
    for owner in (*parked, 'held', 'live'):
        extra['users/' + owner] = {}
        extra['batch_pipeline_privacy/' + owner_key(owner)] = {'generation': 0}
    extra['users/tombstoned/deleted_conversations/gone'] = {}
    extra['users/sync-off'] = {'private_cloud_sync_enabled': False}
    extra['users/sync-off/conversations/live-capture'] = {'record_lane_owner': 'batch_live_v1'}
    extra['account_deletions/pending-deletion'] = {'wipe_status': 'pending_deletion'}
    extra['batch_pipeline_privacy/' + owner_key('held')] = {'generation': 0, 'blocked': True}

    totals, budget = _shadow_snapshot(monkeypatch, store.rows, extra, overflow=True)
    assert budget.bounded is True
    assert totals[Priority.RECENT] == {None: 5, 'privacy': 3}
    assert totals[Priority.DEEP] == {'privacy': 1} and totals[Priority.FRESH] == {}
    # The 40 admissible units behind the parked heads are never read.
    assert budget.points < 100

    # A healthy FIFO deeper than the cap stops the walk at exactly BOUNDED_MAX_UNITS.
    assert census.BOUNDED_MAX_UNITS == 1_024
    # Extend the FIFO by direct links: each enqueue copies the whole MemoryStore.
    rows, queue = store.rows, ('queues', f'{int(Priority.RECENT)}_{owner_key("live")}')
    last = rows[queue]['tail']
    for index in range(4, 1_100):
        segment = f'live-{index}'
        rows['jobs', segment] = {
            **rows['jobs', last],
            'segment_id': segment,
            'audio_uri': f'gs://synthetic/{segment}',
            'conversation_id': f'live-span-{index}',
        }
        rows['jobs', segment].pop('next', None)
        rows['jobs', last]['next'] = segment
        last = segment
    rows[queue]['tail'] = last
    totals, budget = _shadow_snapshot(monkeypatch, store.rows, extra, overflow=True)
    assert sum(counts[None] for counts in totals.values()) == 1_024
    assert budget.points <= census.MAX_POINTS
