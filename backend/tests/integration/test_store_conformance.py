"""Batch ``Store`` / ``Transaction`` conformance across sim, Firestore emulator and Postgres.

Every behaviour here is one that scheduler / merge / admission / recovery code relies on and that
all three implementations must share (plan A0). The suite only speaks the protocol
(``database/batch_pipeline_store.py``) plus the read helpers the real code calls on the concrete
store; it never reaches into a backend's internals, so a fourth implementation is checked by adding
a factory in ``testing/store_fixtures.py``.

Run all three (a missing backend SKIPS locally; ``OMI_REQUIRE_STORE_BACKENDS=all`` makes it fail)::

    cd backend && firebase emulators:exec --only firestore --project demo-omi-isolated-tests \\
        'OMI_REQUIRE_STORE_BACKENDS=all python -m pytest -m integration tests/integration/test_store_conformance.py'
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config.batch_pipeline import scheduler_control_key
from config.batch_pipeline_vendor_health import HealthSettings, Thresholds
from config.policy import BatchUnitPolicy
from database import batch_pipeline_intake
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason
from database import batch_pipeline_projection_outbox as projection_outbox
from database.batch_pipeline_store import AGED_READY_SCAN_LIMIT
from database.jobstore.outbox_pg import PostgresOutbox
from database.outbox import Claim, OutboxKind
from database.outbox_provider_stt import FirestoreProviderSttOutbox
from testing.outbox_sim import SimOutbox
from testing.store_fixtures import store_backend  # noqa: F401  (the parametrized fixture)
from utils.batch_pipeline import overflow_pump
from utils.batch_pipeline import scheduler as scheduler_module
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem, WorkResult
from utils.batch_pipeline.merge import OrderedMerge
from utils.batch_pipeline.projection_discovery import ProjectionDiscovery
from utils.batch_pipeline.projection_outbox import ProjectionOutbox
from utils.batch_pipeline.provider_stt_admission import PENDING
from utils.batch_pipeline.scheduler import Scheduler, owner_key as scheduler_owner_key
from utils.batch_pipeline.vendor_health import MemoryStore, VendorHealthService

pytestmark = pytest.mark.integration


def owner_key(owner: str) -> str:
    return f'ok-{owner}'


def job(harness, segment, owner='o', **fields):
    uid = harness.uid(owner)
    base = {
        'segment_id': segment,
        'owner_id': uid,
        'owner_key': owner_key(uid),
        'conversation_id': None,
        'priority': 1,
        'state': 'ready',
        'capture_at': 1.0,
        'enqueued_at': 1.0,
        'merge_pending': False,
    }
    base.update(fields)
    if base['conversation_id'] is None:
        del base['conversation_id']
    return base


def put_all(harness, rows):
    def body(tx):
        for table, key, doc in rows:
            tx.put(table, key, doc)

    harness.store.run(body)


@pytest.fixture
def h(store_backend):
    store_backend.seed_user('o')
    store_backend.seed_user('p')
    return store_backend


def need(harness, *names):
    """Skip a test that does not apply to a backend by design."""
    if harness.name in names:
        pytest.skip(f'not applicable to the {harness.name} backend')


def test_shared_ready_cursor_rejects_stale_progress_and_reaches_fresh_owner(h, monkeypatch):
    from utils.batch_pipeline.ready_discovery import ReadyDiscovery

    monkeypatch.setenv('BATCH_PIPELINE_READY_DISCOVERY_CURSOR_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_READY_DISCOVERY_OWNERS_PER_TICK', '2')
    monkeypatch.setenv('BATCH_PIPELINE_READY_DISCOVERY_TICK_SECONDS', '60')
    put_all(
        h,
        [
            (
                'jobs',
                key,
                job(
                    h,
                    key,
                    owner_key=key,
                    state='result_ready',
                    merge_pending=True,
                    fresh_capture=key == 'z',
                    stt_route={'stt_route': 'provider'},
                ),
            )
            for key in ('b', 'd', 'f', 'h', 'z')
        ],
    )
    serving, pump = ReadyDiscovery(h.store, 'serving'), ReadyDiscovery(h.store, 'pump')
    stale = serving.page()
    for expected in (['b', 'd'], ['f', 'h']):
        page = pump.page()
        assert [key for key, _ in pump.owners(page)] == expected
        assert pump.finish(page)
    progress = h.store.run(lambda tx: tx.get('merge_discovery', 'cursor'))
    assert progress['after_owner_key'] == 'h' and progress['revision'] == 2
    assert [key for key, _ in serving.owners(stale)] == ['b', 'd']
    assert serving.finish(stale)
    assert h.store.run(lambda tx: tx.get('merge_discovery', 'cursor')) == progress
    page = pump.page()
    assert [key for key, _ in pump.owners(page)] == ['z']
    assert pump.finish(page)
    assert h.store.run(lambda tx: tx.get('merge_discovery', 'cursor'))['revision'] == 3


# -- document semantics ------------------------------------------------------------------------------
def test_missing_document_reads_as_empty_dict(h):
    assert h.store.run(lambda tx: tx.get('jobs', 'nope')) == {}


def test_put_get_round_trip_preserves_types_and_nesting(h):
    doc = job(
        h,
        's1',
        capture_at=1700000000.123456,
        enqueued_at=3,  # int must stay int, float must stay float
        lease_until=0.0,
        nested={'a': [1, 2.5, 'x', None, True], 'b': {'c': 'ünï'}},
        projection_binding={'target': 'c1', 'flags': [False, True]},
    )
    put_all(h, [('jobs', 's1', doc)])
    got = h.store.run(lambda tx: tx.get('jobs', 's1'))
    assert got == {**doc, 'privacy_generation': got['privacy_generation']}
    assert type(got['enqueued_at']) is int and type(got['lease_until']) is float
    assert got['nested'] == doc['nested']


def test_firestore_native_values_round_trip(h):
    from datetime import datetime, timezone

    stamp = datetime(2026, 10, 19, 12, 30, 15, 123456, tzinfo=timezone.utc)
    put_all(h, [('jobs', 's1', job(h, 's1', expires_at=stamp, blob=b'\x00\xffbytes'))])
    got = h.store.run(lambda tx: tx.get('jobs', 's1'))
    assert got['expires_at'] == stamp and got['blob'] == b'\x00\xffbytes'


def test_reads_inside_a_transaction_see_its_own_writes_but_returns_copies(h):
    put_all(h, [('jobs', 's1', job(h, 's1'))])

    def body(tx):
        before = tx.get('jobs', 's1')
        tx.put('jobs', 's1', {**before, 'state': 'leased', 'lease_until': 9.0})
        seen = tx.get('jobs', 's1')
        seen['state'] = 'mutated-locally'  # must not leak back into the transaction or the store
        return tx.get('jobs', 's1')['state']

    assert h.store.run(body) == 'leased'
    assert h.store.run(lambda tx: tx.get('jobs', 's1'))['state'] == 'leased'


def test_exception_in_body_discards_every_buffered_write(h):
    put_all(h, [('jobs', 'keep', job(h, 'keep'))])

    def body(tx):
        tx.put('jobs', 'keep', {**job(h, 'keep'), 'state': 'changed'})
        tx.put('jobs', 'new', job(h, 'new'))
        raise KeyError('boom')

    with pytest.raises(KeyError):
        h.store.run(body)
    assert h.store.run(lambda tx: tx.get('jobs', 'keep'))['state'] == 'ready'
    assert h.store.run(lambda tx: tx.get('jobs', 'new')) == {}


def test_writes_to_one_table_do_not_leak_to_another(h):
    put_all(h, [('owners', 'x', {'revision': 1}), ('gpus', 'x', {'token': 't'}), ('queues', 'x', {'head': 'a'})])
    assert h.store.run(lambda tx: (tx.get('owners', 'x'), tx.get('gpus', 'x'), tx.get('queues', 'x'))) == (
        {'revision': 1},
        {'token': 't'},
        {'head': 'a'},
    )
    assert h.store.run(lambda tx: tx.get('intakes', 'x')) == {}


def test_namespaces_are_isolated(h, store_backend):
    from testing.store_fixtures import build_backend

    second = build_backend(h.name)
    try:
        second.seed_user('o')
        put_all(h, [('owners', 'shared-key', {'v': 'first'})])
        assert second.store.run(lambda tx: tx.get('owners', 'shared-key')) == {}
    finally:
        second.close()


def test_write_budget_is_450(h):
    def rows(n):
        def body(tx):
            for i in range(n):
                tx.put('gpus', f'g{i}', {'i': i})

        return body

    h.store.run(rows(450))
    with pytest.raises(RuntimeError, match='write budget'):
        h.store.run(rows(451))
    assert h.store.run(lambda tx: tx.get('gpus', 'g450')) == {}


def test_conversation_documents_cannot_be_set_and_only_route_owner_patches(h):
    with pytest.raises(ValueError):
        h.store.run(lambda tx: tx.put('conversations', f"{h.uid('o')}/c1", {'x': 1}))
    with pytest.raises(ValueError):
        h.store.run(lambda tx: tx.patch('conversations', f"{h.uid('o')}/c1", {'other': 1}))


# -- ordered-head and recovery queries ----------------------------------------------------------------
def test_first_pending_orders_by_capture_then_segment_and_scopes_to_owner(h):
    rows = [
        ('jobs', 'b', job(h, 'b', capture_at=2.0, merge_pending=True)),
        ('jobs', 'a2', job(h, 'a2', capture_at=1.0, merge_pending=True)),
        ('jobs', 'a1', job(h, 'a1', capture_at=1.0, merge_pending=True)),  # tie on capture_at: segment id decides
        ('jobs', 'done', job(h, 'done', capture_at=0.5, merge_pending=False)),
        ('jobs', 'other', job(h, 'other', owner='p', capture_at=0.1, merge_pending=True)),
    ]
    put_all(h, rows)
    mine = owner_key(h.uid('o'))
    assert h.store.run(lambda tx: tx.first_pending(mine))['segment_id'] == 'a1'
    assert h.store.run(lambda tx: tx.first_pending(owner_key(h.uid('p'))))['segment_id'] == 'other'
    assert h.store.run(lambda tx: tx.first_pending('ok-nobody')) is None


def test_ready_predecessor_requires_exactly_one_ready_link(h):
    ok = owner_key(h.uid('o'))
    put_all(
        h,
        [
            ('jobs', 'p1', job(h, 'p1', next='target')),
            ('jobs', 'stale', job(h, 'stale', state='leased', next='target')),  # not ready: ignored
            ('jobs', 'wrongprio', job(h, 'wrongprio', priority=2, next='target')),
        ],
    )
    assert h.store.run(lambda tx: tx.ready_predecessor(ok, 1, 'target'))['segment_id'] == 'p1'
    put_all(h, [('jobs', 'p2', job(h, 'p2', next='target'))])
    assert h.store.run(lambda tx: tx.ready_predecessor(ok, 1, 'target')) is None  # two matches fail closed
    assert h.store.run(lambda tx: tx.ready_predecessor(ok, 1, 'absent')) is None


@pytest.mark.parametrize(
    'state,field',
    [
        ('leased', 'lease_until'),
        ('retry', 'available_at'),
        ('result_ready', 'enqueued_at'),
        ('record_pending', 'available_at'),
    ],
)
def test_due_returns_only_due_rows_oldest_first_with_clamped_limit(h, state, field):
    rows = [(f'd{i}', {field: float(10 - i)}) for i in range(5)]  # d4 oldest
    rows.append(('future', {field: 100.0}))
    put_all(h, [('jobs', key, job(h, key, state=state, **extra)) for key, extra in rows])
    put_all(h, [('jobs', 'wrong-state', job(h, 'wrong-state', state='ready', **{field: 1.0}))])
    assert h.store.due(state, 50.0, 100) == ['d4', 'd3', 'd2', 'd1', 'd0']
    assert h.store.due(state, 50.0, 2) == ['d4', 'd3']
    assert h.store.due(state, 50.0, 0) == ['d4']  # limit is clamped to at least one


def test_due_boundary_is_inclusive_and_default_limit_applies(h):
    put_all(h, [('jobs', f'r{i}', job(h, f'r{i}', state='retry', available_at=float(i))) for i in range(3)])
    assert h.store.due('retry', 1.0) == ['r0', 'r1']
    assert h.store.due('retry', 0.999) == ['r0']
    assert h.store.due('retry', -1.0) == []


def test_due_records_returns_clocks_and_reads_past_seal_wakes(h):
    clocks = {'wake-b': 0, 'wake-a': 0, 'old': 1.0, 'new': 2.0, 'future': 100.0}
    put_all(
        h, [('jobs', key, job(h, key, state='record_pending', available_at=clock)) for key, clock in clocks.items()]
    )
    assert h.store.due_records(50.0) == [('wake-a', 0), ('wake-b', 0), ('old', 1.0), ('new', 2.0)]
    assert h.store.due_records(50.0, 1) == [('wake-a', 0)]
    assert h.store.due_records(50.0, above=0) == [('old', 1.0), ('new', 2.0)]


def test_due_rejects_non_recoverable_states(h):
    with pytest.raises(ValueError):
        h.store.due('ready', 1.0)


def test_oldest_ready_and_pending_gauges(h):
    put_all(
        h,
        [
            ('jobs', 'r1', job(h, 'r1', state='ready', enqueued_at=5.0)),
            ('jobs', 'r2', job(h, 'r2', state='ready', enqueued_at=3.0)),
            ('jobs', 'm1', job(h, 'm1', state='result_ready', enqueued_at=1.0, merge_pending=True)),
            ('jobs', 'hi', job(h, 'hi', priority=2, state='ready', enqueued_at=0.5)),
        ],
    )
    assert h.store.oldest(1, ready_only=True) == 3.0
    assert h.store.oldest(1, ready_only=False) == 1.0
    assert h.store.oldest(2, ready_only=True) == 0.5
    assert h.store.oldest(0, ready_only=True) is None


def test_oldest_retry_ignores_rows_that_never_retried(h):
    put_all(
        h,
        [
            ('jobs', 'a', job(h, 'a', state='retry', retry_started_at=40.0)),
            ('jobs', 'b', job(h, 'b', state='retry', retry_started_at=20.0)),
            ('jobs', 'c', job(h, 'c', state='ready')),
        ],
    )
    assert h.store.oldest_retry(1) == 20.0
    assert h.store.oldest_retry(0) is None


def test_control_candidate_picks_lowest_service_then_availability(h):

    def control(**kw):
        base = {'p1_active': True, 'p1_service': 5.0, 'p1_batch_available_at': 0.0, 'p1_live_available_at': 0.0}
        base.update(kw)
        return base

    put_all(
        h,
        [
            ('control', 'low', control(p1_service=1.0)),
            ('control', 'high', control(p1_service=9.0)),
            ('control', 'idle', control(p1_service=0.0, p1_active=False)),
            ('control', 'later', control(p1_service=1.0, p1_batch_available_at=50.0)),
            ('control', 'neg', control(p1_service=-1.0)),
            ('control', 'backlog', {'p3_active': True, 'p3_service': 2.0, 'p3_batch_available_at': 1.0}),
        ],
    )
    assert h.store.control_candidate(1, 'batch', 10.0) == 'low'
    assert h.store.control_candidate(1, 'batch', 60.0) == 'low'  # 'later' ties on service; availability breaks it
    assert h.store.control_candidate(0, 'batch', 10.0) is None
    assert h.store.control_candidate(1, 'live', 10.0) == 'later'  # live availability and service tie: key breaks it
    assert h.store.control_candidates(1, 'batch', 10.0, worker_id='worker') == ['low', 'high']
    assert h.store.control_candidates(1, 'batch', 10.0, worker_id='worker', fanout=1) == ['low']
    assert h.store.control_candidates(1, 'batch', 10.0, worker_id='worker', fanout=64) == ['low', 'high']

    choices = h.store.control_candidates(1, 'batch', 60.0, worker_id='worker')
    assert set(choices[:2]) == {'low', 'later'} and choices[-1] == 'high'
    assert h.store.control_candidate(1, 'batch', 60.0, worker_id='worker', exclude=choices[:2]) == 'high'
    assert h.store.control_candidate(Priority.BACKLOG, 'batch', 1.0) == 'backlog'
    with pytest.raises(ValueError):
        h.store.control_candidate(4, 'batch', 1.0)
    with pytest.raises(ValueError):
        h.store.control_candidate(1, 'gpu', 1.0)


@pytest.mark.parametrize('fanout', [1, 16, 64])
def test_control_candidates_limit_query_order_before_worker_affinity(h, fanout):
    rows = [
        (
            'control',
            f'shard-{n:02}',
            {'p1_active': True, 'p1_service': n // 10, 'p1_batch_available_at': float(29 - n)},
        )
        for n in range(30)
    ]
    put_all(h, rows)
    # Firestore/SQL first limit by service, availability, then document key.
    # Affinity only reorders equal-service rows inside that query prefix.
    prefix = sorted(rows, key=lambda row: (row[2]['p1_service'], row[2]['p1_batch_available_at'], row[1]))[:fanout]
    expected = sorted(prefix, key=lambda row: (row[2]['p1_service'], sha256(f'worker:{row[1]}'.encode()).digest()))
    assert h.store.control_candidates(1, 'batch', 30, worker_id='worker', fanout=fanout) == [row[1] for row in expected]


@pytest.mark.parametrize('case', ['first-tie', 'second-tie', 'lower-service', 'higher-priority', 'busy-shard'])
def test_pl144_worker_affinity_preserves_service_and_priority(h, monkeypatch, case):
    monkeypatch.setenv('BATCH_SHARD_SPREAD_ENABLED', 'true')
    monkeypatch.setenv('BATCH_CONTROL_CANDIDATE_FANOUT', '2')
    monkeypatch.setenv('BATCH_PIPELINE_PROTECTED_SHARE_ENABLED', 'false')
    owners = {}
    for index in range(64):
        owner = h.uid(f'affinity-{index}')
        owners.setdefault(scheduler_control_key(scheduler_owner_key(owner)), owner)
        if len(owners) == 2:
            break
    first, second = sorted(owners)
    preferred = second if case == 'second-tie' else first
    worker = next(
        worker
        for worker in (f'worker-{index}' for index in range(64))
        if min(owners, key=lambda shard: sha256(f'{worker}:{shard}'.encode()).digest()) == preferred
    )
    queue = Scheduler(h.store, worker_id=worker)
    for shard, owner in owners.items():
        h.customer.add_user(owner)
        priority = Priority.RECENT if case == 'higher-priority' and shard == first else Priority.FRESH
        assert queue.enqueue(WorkItem(shard, owner, 900, 'sim://audio', 30, priority), 1000)

    if case == 'lower-service':
        control = h.store.run(lambda tx: tx.get('control', first))
        put_all(h, [('control', first, {**control, 'p0_service': 1.0})])
    if case == 'busy-shard':
        assert h.store.acquire_pull_claim(first, 'busy', 1001, 30)

    expected = first if case == 'first-tie' else second
    (lease,) = queue.pull(1001)
    assert (lease.item.segment_id, lease.item.priority) == (expected, Priority.FRESH)
    if case == 'busy-shard':
        assert h.store.run(lambda tx: tx.get('pull_claims', first)) == {'token': 'busy', 'expires_at': 1031}


def test_scheduler_refills_saturated_candidates_without_stranding_the_seventeenth_shard(h, monkeypatch):
    from config.batch_pipeline import scheduler_control_key
    from utils.batch_pipeline.contracts import Priority, WorkItem
    from utils.batch_pipeline.scheduler import Scheduler, owner_key

    monkeypatch.setenv('BATCH_CONTROL_CANDIDATE_FANOUT', '16')
    monkeypatch.setenv('BATCH_SHARD_SPREAD_ENABLED', 'true')
    owners = {}
    for n in range(10000):
        uid = h.uid(f'refill-{n}')
        owners.setdefault(scheduler_control_key(owner_key(uid)), uid)
        if len(owners) == 17:
            break
    assert len(owners) == 17
    queue = Scheduler(h.store, worker_id='worker')
    for shard, uid in owners.items():
        h.customer.add_user(uid)
        assert queue.enqueue(WorkItem(shard, uid, 1, 'sim://audio', 30, Priority.FRESH), 1)
    prefix = h.store.control_candidates(0, 'batch', 2, worker_id='worker')
    assert len(prefix) == 16
    for shard in prefix:
        assert h.store.acquire_pull_claim(shard, 'busy', 2, 30)

    select_candidates = h.store.control_candidates
    requested_widths = []

    def record_selection(priority, pool, now, *, worker_id, fanout):
        requested_widths.append(fanout)
        return select_candidates(priority, pool, now, worker_id=worker_id, fanout=fanout)

    monkeypatch.setattr(h.store, 'control_candidates', record_selection)
    leases = queue.pull(2)

    assert requested_widths == [16, 64]
    assert [lease.item.segment_id for lease in leases] == list(set(owners) - set(prefix))
    assert all(h.store.run(lambda tx, shard=shard: tx.get('jobs', shard))['state'] == 'ready' for shard in prefix)


def test_purging_adjacent_jobs_rereads_repaired_links_before_next_admission(h):
    from utils.batch_pipeline.contracts import Priority, WorkItem
    from utils.batch_pipeline.scheduler import Scheduler

    # Postgres mirrors the authoritative Firestore privacy purge; it has no
    # standalone conversation-purge operation in this protocol.
    need(h, 'postgres')
    uid = h.uid('o')
    h.customer.add_conversation(uid, 'gone')
    queue = Scheduler(h.store)
    # Purge walks IDs lexically: tail first, then the predecessor whose next
    # pointer it repaired. A stale row snapshot would restore the deleted tail.
    for segment in ('z-head', 'a-tail'):
        assert queue.enqueue(WorkItem(segment, uid, 1, 'sim://audio', 30, Priority.FRESH, conversation_id='gone'), 1)
    h.customer.delete_conversation(uid, 'gone')
    if h.name == 'sim':
        h.store.purge(uid, 'gone')
    else:
        from database.batch_pipeline_purge import purge_batch_owner

        purge_batch_owner(
            uid,
            firestore_client=h.store.client,
            namespaces=(h.namespace,),
            conversation_id='gone',
            delete_uri=lambda owner, uri: None,
        )

    assert queue.enqueue(WorkItem('survivor', uid, 2, 'sim://audio', 30, Priority.FRESH), 2)
    assert [lease.item.segment_id for lease in queue.pull(3)] == ['survivor']


def test_service_frontier_is_the_maximum_virtual_time_or_zero(h):
    assert h.store.run(lambda tx: tx.service_frontier(1)) == 0.0
    put_all(
        h,
        [
            ('control', 'a', {'p1_service': 2.5}),
            ('control', 'b', {'p1_service': 7.5}),
            ('control', 'c', {'p2_service': 99.0, 'p3_service': 3.5}),
        ],
    )
    assert h.store.run(lambda tx: tx.service_frontier(1)) == 7.5
    assert h.store.run(lambda tx: tx.service_frontier(2)) == 99.0
    assert h.store.run(lambda tx: tx.service_frontier(Priority.BACKLOG)) == 3.5
    with pytest.raises(ValueError):
        h.store.run(lambda tx: tx.service_frontier(4))


# -- privacy fence ---------------------------------------------------------------------------------------
def test_first_job_write_records_the_privacy_generation_and_a_stale_one_is_refused(h):
    put_all(h, [('jobs', 's1', job(h, 's1'))])
    stored = h.store.run(lambda tx: tx.get('jobs', 's1'))
    assert stored['privacy_generation'] == 0  # no generation document yet
    h.customer.block_privacy(h.uid('o'))  # generation 1, blocked
    with pytest.raises(BatchPrivacyBlocked):
        put_all(h, [('jobs', 's1', {**stored, 'state': 'leased'})])
    assert h.store.run(lambda tx: tx.get('jobs', 's1'))['state'] == 'ready'


def test_blocked_account_missing_account_and_deletion_are_refused_atomically(h):
    h.customer.delete_account(h.uid('p'))
    with pytest.raises(BatchPrivacyBlocked):
        put_all(h, [('jobs', 'ok-first', job(h, 'ok-first')), ('jobs', 'bad', job(h, 'bad', owner='p'))])
    assert h.store.run(lambda tx: tx.get('jobs', 'ok-first')) == {}  # the allowed write rolled back too
    ghost = job(h, 'ghost', owner='never-seeded')
    with pytest.raises(BatchPrivacyBlocked):
        put_all(h, [('jobs', 'ghost', ghost)])


def test_deleted_conversation_is_refused_and_merged_redirects_are_followed(h):
    uid = h.uid('o')
    h.customer.add_conversation(uid, 'live')
    put_all(h, [('jobs', 'ok', job(h, 'ok', conversation_id='live'))])
    h.customer.delete_conversation(uid, 'gone')
    with pytest.raises(BatchPrivacyBlocked):
        put_all(h, [('jobs', 'dead', job(h, 'dead', conversation_id='gone'))])
    h.customer.merge_conversation(uid, 'src', 'dst')
    put_all(h, [('jobs', 'merged', job(h, 'merged', conversation_id='src'))])  # follows src -> dst
    h.customer.delete_conversation(uid, 'dst')
    with pytest.raises(BatchPrivacyBlocked):
        put_all(h, [('jobs', 'merged2', job(h, 'merged2', conversation_id='src'))])  # user intent dominates


def test_results_writes_are_fenced_through_their_job(h):
    put_all(h, [('jobs', 's1', job(h, 's1'))])
    h.customer.block_privacy(h.uid('o'))
    with pytest.raises(BatchPrivacyBlocked):
        put_all(h, [('results', 's1', {'segment_id': 's1', 'projection_state': 'pending', 'committed_at': 1.0})])
    assert h.store.run(lambda tx: tx.get('results', 's1')) == {}


def test_check_privacy_returns_the_current_generation(h):
    uid = h.uid('o')
    assert h.store.run(lambda tx: tx.check_privacy(uid)) == 0
    h.customer.block_privacy(uid)
    with pytest.raises(BatchPrivacyBlocked):
        h.store.run(lambda tx: tx.check_privacy(uid))
    with pytest.raises(BatchPrivacyBlocked):
        h.store.run(lambda tx: tx.check_privacy(uid, expected_generation=0))


def test_quarantine_fenced_revokes_only_fenced_leases_and_retries(h):
    put_all(
        h,
        [
            ('jobs', 'leased', job(h, 'leased', state='leased', token='t1', lease_until=99.0, merge_pending=True)),
            ('jobs', 'retry', job(h, 'retry', state='retry', token='t2', available_at=5.0, merge_pending=True)),
            ('jobs', 'ready', job(h, 'ready', state='ready')),
            ('jobs', 'other', job(h, 'other', owner='p', state='leased', token='t3', lease_until=99.0)),
        ],
    )
    assert h.store.quarantine_fenced('leased', 10.0) is False  # not fenced yet
    h.customer.block_privacy(h.uid('o'))
    assert h.store.quarantine_fenced('leased', 10.0) is True
    revoked = h.store.run(lambda tx: tx.get('jobs', 'leased'))
    assert revoked['state'] == 'privacy_blocked' and revoked['token'] == '' and revoked['lease_until'] == 0.0
    assert revoked['privacy_blocked_at'] == 10.0 and revoked['owner_id'] == h.uid('o')  # identity untouched
    assert revoked['privacy_blocked_reason'] in {reason.value for reason in BatchPrivacyReason}
    assert revoked['merge_pending'] is False  # a fenced unit must not hold the owner's merge FIFO
    assert h.store.quarantine_fenced('retry', 11.0) is True
    assert h.store.run(lambda tx: tx.get('jobs', 'retry'))['merge_pending'] is False
    assert h.store.quarantine_fenced('ready', 11.0) is False  # not a detached lease/retry
    assert h.store.quarantine_fenced('other', 11.0) is False  # other owner unfenced
    assert h.store.quarantine_fenced('leased', 12.0) is False  # already revoked
    assert h.store.quarantine_fenced('missing', 12.0) is False


def test_privacy_defer_moves_only_due_blocked_record_pending_available_at(h):
    put_all(
        h,
        [
            ('jobs', 'rp', job(h, 'rp', state='record_pending', available_at=5.0)),
            ('jobs', 'later', job(h, 'later', state='record_pending', available_at=50.0)),
            ('jobs', 'ready', job(h, 'ready', state='ready', available_at=5.0)),
            ('jobs', 'other', job(h, 'other', owner='p', state='record_pending', available_at=5.0)),
        ],
    )
    before = h.store.run(lambda tx: tx.get('jobs', 'rp'))
    assert h.store.defer_privacy_blocked_record('rp', 910.0, 10.0) is False  # not blocked: the claim owns it
    h.customer.block_privacy(h.uid('o'))
    assert h.store.defer_privacy_blocked_record('rp', 910.0, 10.0) is True
    after = h.store.run(lambda tx: tx.get('jobs', 'rp'))
    assert after == {**before, 'available_at': 910.0}  # nothing but available_at changed
    assert h.store.defer_privacy_blocked_record('rp', 1810.0, 20.0) is False  # no longer due
    assert h.store.defer_privacy_blocked_record('later', 910.0, 10.0) is False  # not due yet
    assert h.store.defer_privacy_blocked_record('ready', 910.0, 10.0) is False  # not record_pending
    assert h.store.defer_privacy_blocked_record('other', 910.0, 10.0) is False  # other owner unblocked
    assert h.store.defer_privacy_blocked_record('missing', 910.0, 10.0) is False  # purged: never created
    assert h.store.run(lambda tx: tx.get('jobs', 'missing')) == {}


def test_overflow_privacy_defer_moves_only_due_blocked_stamped_ready_overflow_due_at(h):
    # #27881: the overflow pump's scan defer, the same contract as the record defer above.
    stamped = {'compute_decision': {'outcome': 'unattempted'}, 'overflow_language': 'en', 'overflow_due_at': 5.0}
    put_all(
        h,
        [
            ('jobs', 'due', job(h, 'due', **stamped)),
            ('jobs', 'later', job(h, 'later', **{**stamped, 'overflow_due_at': 50.0})),
            ('jobs', 'unstamped', job(h, 'unstamped', compute_decision={'outcome': 'unattempted'})),
            ('jobs', 'offered', job(h, 'offered', **{**stamped, 'compute_decision': {'outcome': 'admitted'}})),
            ('jobs', 'leased', job(h, 'leased', **{**stamped, 'state': 'leased'})),
            ('jobs', 'other', job(h, 'other', owner='p', **stamped)),
        ],
    )
    before = h.store.run(lambda tx: tx.get('jobs', 'due'))
    assert h.store.defer_privacy_blocked_overflow('due', 910.0, 10.0) is False  # not blocked: the pump owns it
    h.customer.block_privacy(h.uid('o'))
    assert h.store.defer_privacy_blocked_overflow('due', 910.0, 10.0) is True
    after = h.store.run(lambda tx: tx.get('jobs', 'due'))
    assert after == {**before, 'overflow_due_at': 910.0}  # nothing but overflow_due_at changed
    assert h.store.defer_privacy_blocked_overflow('due', 1810.0, 20.0) is False  # no longer due
    for segment in ('later', 'unstamped', 'offered', 'leased', 'other'):
        row = h.store.run(lambda tx, segment=segment: tx.get('jobs', segment))
        assert h.store.defer_privacy_blocked_overflow(segment, 910.0, 10.0) is False, segment
        assert h.store.run(lambda tx, segment=segment: tx.get('jobs', segment)) == row
    assert h.store.defer_privacy_blocked_overflow('missing', 910.0, 10.0) is False  # purged: never created
    assert h.store.run(lambda tx: tx.get('jobs', 'missing')) == {}


# -- projection keyset scan -----------------------------------------------------------------------------
def _projection_rows(h):
    states = ['pending', 'persisted', 'ready', 'completed', 'pending']
    rows = []
    for i, state in enumerate(states):
        sid = f'r{i}'
        rows.append(('jobs', sid, job(h, sid)))
        rows.append(
            ('results', sid, {'segment_id': sid, 'projection_state': state, 'committed_at': float(10 - i // 2)})
        )
    return rows


def test_projection_outbox_merge_and_token_conformance(h, monkeypatch):
    # This test advances a synthetic domain clock. Host load must not expire the scheduler's setup claim.
    monkeypatch.setattr(scheduler_module, 'monotonic', lambda: 100.0)
    queue = Scheduler(h.store)
    merge = OrderedMerge(h.store, head_wait_seconds=0, catch_up_depth=0)
    uid = h.uid('o')

    def commit(segment, now):
        assert queue.enqueue(WorkItem(segment, uid, now, 'gs://synthetic/input', 30, Priority.FRESH), now)
        (lease,) = queue.pull(now + 1)
        assert queue.complete(WorkResult(segment, 'gs://synthetic/result'), lease.token, now + 2)
        return merge.commit_next(uid, now + 3)

    outbox = projection_outbox
    monkeypatch.setenv('BATCH_PROJECTION_OUTBOX', 'false')
    assert outbox.KIND_FIELD not in commit('old', 10)
    monkeypatch.setenv('BATCH_PROJECTION_OUTBOX', 'true')
    entry = commit('new', 20)
    assert entry[outbox.DUE_FIELD] == 23 and merge.commit_next(uid, 24) is None
    assert h.store.projection_outbox_page(22, 10) == []
    (due,) = h.store.projection_outbox_page(23, 10)
    key = outbox.Obligation('new', 2)
    assert due == outbox.DueObligation(key, 23)
    assert h.store.projection_page_with_outbox() == (['old', 'new'], None, {'new'})
    assert outbox.claim(h.store, outbox.Obligation('new', 1), lambda: 23) is None
    token = outbox.claim(h.store, key, lambda: 23)
    assert token and outbox.claim(h.store, key, lambda: 23) is None
    assert h.store.projection_outbox_page(23, 10) == []
    assert outbox.settle(h.store, key, token, lambda: 24, 'incomplete') == 'incomplete'
    assert h.store.projection_outbox_page(83, 10) == []
    assert h.store.projection_outbox_page(84, 10) == [outbox.DueObligation(key, 84)]
    second = outbox.claim(h.store, key, lambda: 84)
    assert second and second != token
    assert outbox.settle(h.store, key, token, lambda: 85, 'retry') is None
    snapshot = h.store.run(lambda tx: tx.get('results', 'new'))
    assert snapshot['projection_state'] == 'pending' and snapshot[outbox.TOKEN_FIELD] == second


@pytest.mark.parametrize('coverage_loss', ['overdue_debt', 'failed_scan'])
def test_pl668_legacy_projection_recovers_when_outbox_coverage_is_lost(h, monkeypatch, coverage_loss):
    monkeypatch.setenv('BATCH_PROJECTION_OUTBOX', 'on')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_STRIPING_ENABLED', 'off')
    put_all(
        h,
        [
            ('jobs', 'covered', job(h, 'covered')),
            ('jobs', 'unstamped', job(h, 'unstamped')),
            ('jobs', 'legacy', job(h, 'legacy')),
            (
                'results',
                'covered',
                {
                    'segment_id': 'covered',
                    'projection_state': 'pending',
                    'committed_at': 48.0,
                    'log_sequence': 1,
                    projection_outbox.KIND_FIELD: projection_outbox.KIND,
                    **projection_outbox.metadata(48.0, None, None),
                },
            ),
            ('results', 'unstamped', {'segment_id': 'unstamped', 'projection_state': 'pending', 'committed_at': 49.0}),
            (
                'results',
                'legacy',
                {
                    'segment_id': 'legacy',
                    'projection_state': 'pending',
                    'committed_at': 50.0,
                    'log_sequence': 3,
                    projection_outbox.KIND_FIELD: projection_outbox.KIND,
                    **projection_outbox.metadata(None, None, 'legacy'),
                },
            ),
        ],
    )
    now = 100.0
    projector = SimpleNamespace(store=SimpleNamespace(store=h.store))
    coordinator = ProjectionOutbox(h.store, projector, clock=lambda: now)
    discovery = ProjectionDiscovery(h.store, outbox_coverage=coordinator.has_coverage)
    assert not coordinator.has_coverage()
    assert discovery.next(limit=4) == ['covered', 'unstamped', 'legacy']
    assert coordinator.scan(10) == [projection_outbox.DueObligation(projection_outbox.Obligation('covered', 1), 48.0)]

    now = 105.0  # The follower refreshes its cached view of the elected scanner.
    assert discovery.next(limit=1) == []
    assert discovery.after == (48.0, 'covered')

    now = 110.0
    if coverage_loss == 'overdue_debt':
        # A successful but lagging scan withdraws coverage before the original witness expires.
        coordinator.scan(10)
    else:

        def fail_scan(*_args):
            raise RuntimeError('synthetic projection scan failure')

        with monkeypatch.context() as fault:
            fault.setattr(h.store, 'projection_outbox_page', fail_scan)
            with pytest.raises(RuntimeError, match='synthetic projection scan failure'):
                coordinator.scan(10)
        now = 129.0
        assert coordinator.has_coverage()
        now = 130.0  # A failed query does not renew the 30-second witness.

    assert not coordinator.has_coverage()
    # Coverage disappeared while the cursor sat after a filtered row. Rebase
    # before the next page so legacy discovery sees it without a full wrap.
    assert discovery.next(limit=1) == ['covered']


def test_pl665_projection_debt_commits_with_result(h, monkeypatch):
    monkeypatch.setattr(scheduler_module, 'monotonic', lambda: 100.0)
    monkeypatch.setenv('BATCH_PROJECTION_OUTBOX', 'true')
    queue = Scheduler(h.store)
    uid = h.uid('o')
    segment = 'projection-debt'
    assert queue.enqueue(WorkItem(segment, uid, 10, 'gs://synthetic/input', 30, Priority.FRESH), 10)
    (lease,) = queue.pull(11)
    assert queue.complete(WorkResult(segment, 'gs://synthetic/result'), lease.token, 12)

    run = h.store.run
    key = scheduler_owner_key(uid)

    def snapshot(tx):
        return tx.get('jobs', segment), tx.get('owners', key), tx.get('results', segment)

    before = run(snapshot)
    ready_job, _, absent_result = before
    assert ready_job['state'] == 'result_ready' and ready_job['merge_pending']
    assert absent_result == {}
    outbox = projection_outbox
    due = outbox.DueObligation(outbox.Obligation(segment, 1), 13)

    class BeforeCommitFailure(RuntimeError):
        pass

    def abort_after_body(body):
        def abort(tx):
            entry = body(tx)
            assert outbox.due_obligation(segment, entry) == due
            raise BeforeCommitFailure('after scheduling, before commit')

        return run(abort)

    merge = OrderedMerge(h.store, head_wait_seconds=0, catch_up_depth=0)
    with monkeypatch.context() as failure:
        failure.setattr(h.store, 'run', abort_after_body)
        with pytest.raises(BeforeCommitFailure, match='after scheduling, before commit'):
            merge.commit_next(uid, 13)

    assert run(snapshot) == before
    assert h.store.projection_outbox_page(13, 1) == []

    # Restart the merge and leave the wake unsent. Discovery uses only the durable result.
    assert OrderedMerge(h.store, head_wait_seconds=0, catch_up_depth=0).commit_next(uid, 13)
    job_row, owner, entry = run(snapshot)
    assert job_row['state'] == 'committed' and not job_row['merge_pending']
    assert owner['log_tail'] == segment and owner['log_sequence'] == 1
    assert entry['projection_state'] == 'pending'
    assert outbox.due_obligation(segment, entry) == due
    assert h.store.projection_outbox_page(12.999, 1) == []
    assert h.store.projection_outbox_page(13, 1) == [due]
    assert merge.commit_next(uid, 13) is None


def test_pl666_projection_due_page_filters_before_limiting(h, monkeypatch):
    monkeypatch.setenv('BATCH_PROJECTION_OUTBOX', 'true')
    outbox = projection_outbox
    candidates = [
        ('a-future', outbox.KIND, 10.001),
        ('b-tie', outbox.KIND, 10),
        ('other-kind', 'another_obligation', 1),
        ('a-tie', outbox.KIND, 10),
        ('legacy', None, 2),
        ('first-due', outbox.KIND, 8),
    ]
    jobs = [('jobs', segment, job(h, segment, state='committed')) for segment, _, _ in candidates]
    results = [
        (
            'results',
            segment,
            {
                'segment_id': segment,
                'projection_state': 'pending',
                'log_sequence': 1,
                outbox.KIND_FIELD: kind,
                outbox.DUE_FIELD: due_at,
            },
        )
        for segment, kind, due_at in candidates
    ]
    put_all(h, jobs + results)
    first = outbox.DueObligation(outbox.Obligation('first-due', 1), 8)
    a_tie = outbox.DueObligation(outbox.Obligation('a-tie', 1), 10)
    b_tie = outbox.DueObligation(outbox.Obligation('b-tie', 1), 10)

    assert h.store.projection_outbox_page(10, 2) == [first, a_tie]
    # Both range bounds apply in the due index before the page cap, preserving
    # document-name order for equal times without admitting other writers or future work.
    assert h.store.projection_outbox_page(10, 2, due_after=8) == [a_tie, b_tie]
    assert h.store.projection_outbox_page(10, 1, due_after=8) == [a_tie]
    assert not h.store.projection_outbox_page(10, 2, due_after=10)
    assert outbox.claim(h.store, first.key, lambda: 10)
    assert h.store.projection_outbox_page(10, 2) == [a_tie, b_tie]
    assert outbox.claim(h.store, a_tie.key, lambda: 10)
    assert h.store.projection_outbox_page(10, 2) == [b_tie]
    assert h.store.projection_outbox_page(10.001, 2) == [
        b_tie,
        outbox.DueObligation(outbox.Obligation('a-future', 1), 10.001),
    ]


@pytest.fixture
def vendor_overflow(h, monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_ENABLED', 'true')
    monkeypatch.setenv('BATCH_VENDOR_OVERFLOW_ENTER_SECONDS', '1200')
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_MERGE_MEMBERSHIP_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_FRESH_CAPTURE_LAG_SECONDS', '3600')
    now = 1_800_000_000.0
    wakes = []

    def create_wake(row_id, token, available_at):
        wakes.append((row_id, token, available_at))

    if h.name == 'emulator':
        client = h.customer.client
        collection = f'{h.namespace}_provider_stt_outbox'
        outbox = FirestoreProviderSttOutbox(client, collection=collection, create_wake=create_wake)

        def cleanup():
            for doc in client.collection(collection).stream():
                doc.reference.delete()

        h.cleanup_steps.append(cleanup)
    elif h.name == 'postgres':
        outbox = PostgresOutbox(OutboxKind.PROVIDER_STT, h.store, create_wake=create_wake)
    else:
        outbox = SimOutbox(OutboxKind.PROVIDER_STT, create_wake=create_wake)
        run = h.store.run

        def run_with_outbox(body):
            with outbox.transaction():
                return run(body)

        monkeypatch.setattr(h.store, 'run', run_with_outbox)

    settings = HealthSettings(Thresholds(), {'modulate': Thresholds(max_in_flight=2)}, {})
    health = VendorHealthService(
        shared=MemoryStore(),
        settings=lambda: settings,
        enabled=lambda: True,
        clock=lambda: now,
        background=False,
    )
    return now, outbox, health, wakes


def admit_overflow_unit(h, segment, owner, enqueued_at, admission_lag):
    uid = h.uid(owner)
    work = WorkItem(
        segment,
        uid,
        enqueued_at - 30.0 - admission_lag,
        f'gs://synthetic/audio/{segment}',
        30.0,
        Priority.RECENT,
        privacy_generation=0,
        requires_compute_admission=True,
    )
    binding = ProjectionBinding(uid, f'bp_{segment}', f'content-{segment}', (segment,), language='en')
    receipt = batch_pipeline_intake.admit(
        h.store,
        [work],
        binding,
        enqueued_at,
        namespace=h.namespace,
        policy=BatchUnitPolicy(batch_enabled=True),
        overflow_language='en',
    )
    assert receipt['outcome'] == 'batch'


def run_overflow_pass(h, now, outbox, health):
    return overflow_pump.run_pass(
        h.store,
        outbox,
        health,
        now=now,
        vendors_for=lambda language: ('modulate',),
        in_cohort=lambda job: True,
    )


def test_pl1019_overflow_reaches_work_after_fenced_due_page(h, vendor_overflow, monkeypatch):
    # #27965 defers privacy-blocked rows out of aged_ready by default; switch the defer off here
    # so this test keeps pinning the #27885/#27940 tie-breaking continuation cursor fallback.
    monkeypatch.setenv('RECORD_DRAIN_PRIVACY_DEFER_SECONDS', '0')
    now, outbox, health, wakes = vendor_overflow
    blocked_ids = [f'{index:064x}' for index in range(1, AGED_READY_SCAN_LIMIT + 1)]
    eligible = f'{AGED_READY_SCAN_LIMIT + 1:064x}'
    # All jobs have the same due time. A timestamp-only continuation skips the eligible successor.
    for segment in blocked_ids:
        admit_overflow_unit(h, segment, 'o', now - 1300, admission_lag=10)
    admit_overflow_unit(h, eligible, 'p', now - 1300, admission_lag=10)
    before = h.store.aged_ready(now, AGED_READY_SCAN_LIMIT)
    assert [row['segment_id'] for row in before] == blocked_ids
    h.customer.block_privacy(h.uid('o'))

    result = run_overflow_pass(h, now, outbox, health)

    assert (result.scanned, result.settled, result.moved) == (AGED_READY_SCAN_LIMIT + 1, 0, 1)
    assert h.store.run(lambda tx: tx.get('jobs', eligible))['state'] == PENDING
    assert h.store.aged_ready(now, AGED_READY_SCAN_LIMIT) == before
    assert health.free_slots('modulate') == 1

    assert run_overflow_pass(h, now, outbox, health).moved == 0
    assert health.free_slots('modulate') == 1
    [(row_id, token, _)] = wakes
    claim = outbox.claim_key(row_id, token, 60.0, now=now)
    assert isinstance(claim, Claim)
    assert claim.owner_id == h.uid('p') and claim.payload == {'segment_id': eligible}


@pytest.mark.parametrize('idle_only', [True, False])
def test_pl1020_overflow_uses_destination_merge_class(h, vendor_overflow, monkeypatch, idle_only):
    if not idle_only:
        monkeypatch.setenv('BATCH_PIPELINE_AMBIENT_IDLE_ONLY_ENABLED', 'false')
    now, outbox, health, wakes = vendor_overflow
    reserve_slot = Mock(wraps=health.reserve_slot)
    monkeypatch.setattr(health, 'reserve_slot', reserve_slot)
    eligible, too_old = f'{1:064x}', f'{2:064x}'
    admit_overflow_unit(h, eligible, 'o', now - 1300, admission_lag=3600)
    admit_overflow_unit(h, too_old, 'p', now - 1300, admission_lag=3601)
    assert h.store.run(lambda tx: tx.get('jobs', eligible))['fresh_capture'] is False

    result = run_overflow_pass(h, now, outbox, health)

    if idle_only:
        assert (result.scanned, result.settled, result.moved) == (0, 0, 0)
        reserve_slot.assert_not_called()
        assert not wakes
        assert {lease.item.segment_id for lease in Scheduler(h.store).pull(now, limit=2)} == {eligible, too_old}
        return
    assert (result.scanned, result.settled, result.moved) == (2, 1, 1)
    reserve_slot.assert_called_once_with('modulate', eligible)
    moved = h.store.run(lambda tx: tx.get('jobs', eligible))
    assert moved['state'] == PENDING and moved['fresh_capture'] is True and moved['late_upload'] is True
    assert moved['stt_route']['provider_service'] == 'modulate'
    assert health.free_slots('modulate') == 1
    assert not h.store.aged_ready(now, AGED_READY_SCAN_LIMIT)
    assert [lease.item.segment_id for lease in Scheduler(h.store).pull(now, limit=1)] == [too_old]

    [(row_id, token, _)] = wakes
    claim = outbox.claim_key(row_id, token, 60.0, now=now)
    assert isinstance(claim, Claim)
    assert claim.owner_id == h.uid('o') and claim.payload == {'segment_id': eligible}


def test_pl939_lost_wake_recovers_behind_old_projection_debt(h, monkeypatch):
    monkeypatch.setenv('BATCH_PROJECTION_OUTBOX', 'true')
    outbox = projection_outbox
    now = 1000.0

    def commit_due(segment, due_at):
        put_all(
            h,
            [
                ('jobs', segment, job(h, segment, state='committed')),
                (
                    'results',
                    segment,
                    {
                        'segment_id': segment,
                        'projection_state': 'pending',
                        'log_sequence': 1,
                        outbox.KIND_FIELD: outbox.KIND,
                        outbox.DUE_FIELD: due_at,
                    },
                ),
            ],
        )
        return outbox.DueObligation(outbox.Obligation(segment, 1), due_at)

    oldest = commit_due('oldest', 100.0)
    commit_due('older', 110.0)
    query = Mock(wraps=h.store.projection_outbox_page)
    monkeypatch.setattr(h.store, 'projection_outbox_page', query)
    projector_store = SimpleNamespace(store=h.store)
    coordinator = ProjectionOutbox(h.store, SimpleNamespace(store=projector_store), clock=lambda: now)

    def scan_one_page():
        reads_before = query.call_count
        page = coordinator.scan(1)
        assert query.call_count == reads_before + 1
        assert query.call_args.args == (now, 1)
        return page

    for _ in range(3):
        assert scan_one_page() == [oldest]
        now += 5.0

    # The write survives a lost wake. The old page stays full, and a
    # future obligation sits beyond the recent turn's cutoff.
    recent = commit_due('recent', now)
    commit_due('future', now + 60.0)
    assert scan_one_page() == [recent]
    assert query.call_args.kwargs == {'due_after': now - 300.0}
    observer = ProjectionOutbox(h.store, SimpleNamespace(store=projector_store), clock=lambda: now)
    assert not observer.has_coverage()

    now += 5.0
    assert scan_one_page() == [oldest]


@pytest.mark.parametrize(
    ('terminal_state', 'reason'),
    [('completed', 'completed'), ('erased', 'erased'), ('quarantine_held', 'held')],
)
def test_pl667_projection_settlement_checks_lease_and_canonical_state(h, monkeypatch, terminal_state, reason):
    monkeypatch.setenv('BATCH_PROJECTION_OUTBOX', 'true')
    outbox = projection_outbox
    segment = 'projection-claim'
    key = outbox.Obligation(segment, 2)
    row = {
        'segment_id': segment,
        'log_sequence': 2,
        'projection_state': 'pending',
        'result': {'result_uri': 'gs://synthetic/result'},
    }
    put_all(
        h,
        [
            ('jobs', segment, job(h, segment, state='committed')),
            ('results', segment, {**row, **outbox.arm(row, 10)}),
        ],
    )

    def read():
        return h.store.run(lambda tx: tx.get('results', segment))

    first_token = outbox.claim(h.store, key, lambda: 10)
    assert first_token
    before = read()
    expires_at = 190  # The 180-second claim starts at 10.
    assert outbox.settle(h.store, key, first_token, lambda: expires_at, 'retry') is None
    assert read() == before
    assert h.store.projection_outbox_page(expires_at, 1) == [outbox.DueObligation(key, expires_at)]
    token = outbox.claim(h.store, key, lambda: expires_at)
    assert token and token != first_token
    before = read()
    assert outbox.settle(h.store, key, first_token, lambda: expires_at, 'retry') is None
    prior_revision = outbox.Obligation(segment, 1)
    assert outbox.settle(h.store, prior_revision, token, lambda: expires_at, 'retry') is None
    assert read() == before

    # A reported success cannot retire a pending result.
    assert outbox.settle(h.store, key, token, lambda: expires_at, 'completed') == 'incomplete'
    retry_at = 250  # The 60-second pending-state retry starts at expiry.
    assert read() == {
        **row,
        outbox.KIND_FIELD: outbox.KIND,
        outbox.DUE_FIELD: retry_at,
        outbox.TOKEN_FIELD: None,
        outbox.REASON_FIELD: 'incomplete',
    }
    assert h.store.projection_outbox_page(retry_at - 0.001, 1) == []
    assert h.store.projection_outbox_page(retry_at, 1) == [outbox.DueObligation(key, retry_at)]

    token = outbox.claim(h.store, key, lambda: retry_at)
    assert token
    canonical = {**read(), 'projection_state': terminal_state}
    put_all(h, [('results', segment, canonical)])
    assert outbox.settle(h.store, key, token, lambda: retry_at, 'retry') == reason
    assert read() == {
        **canonical,
        outbox.DUE_FIELD: None,
        outbox.TOKEN_FIELD: None,
        outbox.REASON_FIELD: reason,
    }
    assert h.store.projection_outbox_page(retry_at + 180, 1) == []


def test_projection_page_is_a_stable_keyset_scan(h):
    put_all(h, _projection_rows(h))
    ids, cursor = h.store.projection_page(2)
    assert ids == ['r4', 'r2'] and cursor is not None  # committed_at ascending, key breaks ties
    ids2, cursor2 = h.store.projection_page(2, after=cursor)
    assert ids2 == ['r0', 'r1'] and cursor2 is not None
    ids3, cursor3 = h.store.projection_page(2, after=cursor2)
    assert ids3 == [] and cursor3 is None
    assert h.store.projection_pending(100) == ['r4', 'r2', 'r0', 'r1']


def test_projection_cursor_survives_removal_of_its_source_row(h):
    put_all(h, _projection_rows(h))
    ids, cursor = h.store.projection_page(2)
    put_all(h, [('results', ids[-1], {'segment_id': ids[-1], 'projection_state': 'completed', 'committed_at': 1.0})])
    assert h.store.projection_page(10, after=cursor)[0] == ['r0', 'r1']


def test_projection_due_page_filters_orders_and_survives_cursor_removal(h):
    rows = []
    for key, state, committed, due in [
        ('a', 'ready', 3.0, 10.0),
        ('b', 'persisted', 3.0, 10.0),
        ('c', 'ready', 1.0, 11.0),
        ('future', 'ready', 0.0, 12.0),
        ('pending', 'pending', 0.0, 10.0),
        ('missing', 'ready', 0.0, None),
    ]:
        rows.append(('jobs', key, job(h, key)))
        doc = {'segment_id': key, 'projection_state': state, 'committed_at': committed}
        if due is not None:
            doc['projection_finish_due_at'] = due
        rows.append(('results', key, doc))
    put_all(h, rows)
    args = {'states': ('persisted', 'ready'), 'due_before': 11.0}
    assert h.store.projection_page(10, **args) == (['a', 'b', 'c'], None)
    ids, cursor = h.store.projection_page(2, **args)
    assert (ids, cursor) == (['a', 'b'], (10.0, 3.0, 'b'))
    put_all(h, [('results', 'b', {'segment_id': 'b', 'projection_state': 'completed', 'committed_at': 3.0})])
    assert h.store.projection_page(2, after=cursor, **args) == (['c'], None)
    assert h.store.projection_page(10, after=(10.0,), **args) == (['a', 'c'], None)
    assert h.store.projection_page(10, after=(11.0,), **args) == (['c'], None)
    assert h.store.projection_page(10, after=(12.0,), **args) == ([], None)
    assert h.store.projection_page(10, states=('pending',)) == (['pending'], None)
    assert h.store.projection_page(10, states=('ready',), after=(1.0, '')) == (['c', 'a'], None)


@pytest.mark.parametrize('limit, expected', [(0, 1), (1, 1), (150, 150), (200, 200), (500, 200)])
@pytest.mark.parametrize('due_before', [None, 10.0])
def test_projection_page_uses_firestore_page_bounds(h, limit, expected, due_before):
    rows = []
    for i in range(201):
        key = f'bound-{i:03}'
        rows.append(('jobs', key, job(h, key)))
        rows.append(
            (
                'results',
                key,
                {
                    'segment_id': key,
                    'projection_state': 'ready',
                    'committed_at': 1.0,
                    'projection_finish_due_at': 10.0,
                },
            )
        )
    put_all(h, rows)
    ids, cursor = h.store.projection_page(limit, due_before=due_before)
    assert ids == [f'bound-{i:03}' for i in range(expected)]
    assert cursor == ((1.0, ids[-1]) if due_before is None else (10.0, 1.0, ids[-1]))


# -- merge, capacity and projection hints (Store protocol parity, plan A3 step 1) ----------------------------
def _pending(h, segment, owner='o', **fields):
    return ('jobs', segment, job(h, segment, owner=owner, merge_pending=True, **fields))


def test_first_ready_pending_is_the_earliest_pending_row_with_a_result(h):
    put_all(
        h,
        [
            _pending(h, 'a', capture_at=1.0, state='leased'),
            _pending(h, 'c', capture_at=3.0, state='result_ready'),
            _pending(h, 'b', capture_at=2.0, state='result_ready'),
            _pending(h, 'd', owner='p', capture_at=0.5, state='result_ready'),
            ('jobs', 'e', job(h, 'e', capture_at=0.1, state='result_ready', merge_pending=False)),
        ],
    )
    key = owner_key(h.uid('o'))
    assert h.store.run(lambda tx: tx.first_ready_pending(key))['segment_id'] == 'b'
    assert h.store.run(lambda tx: tx.first_ready_pending(owner_key(h.uid('nobody')))) is None


def test_longest_ready_pending_orders_by_ready_at_and_ignores_rows_without_it(h):
    put_all(
        h,
        [
            _pending(h, 'a', state='result_ready', ready_at=5.0),
            _pending(h, 'b', state='result_ready', ready_at=2.0),
            _pending(h, 'c', state='result_ready'),
            _pending(h, 'd', state='ready', ready_at=1.0),
            ('jobs', 'e', job(h, 'e', state='result_ready', ready_at=0.5, merge_pending=False)),
        ],
    )
    assert h.store.longest_ready_pending(owner_key(h.uid('o')))['segment_id'] == 'b'
    assert h.store.longest_ready_pending(owner_key(h.uid('p'))) is None


def test_fresh_pending_returns_the_earliest_fresh_rows_in_any_state(h):
    put_all(
        h,
        [
            _pending(h, 'a', capture_at=3.0, fresh_capture=True),
            _pending(h, 'b', capture_at=1.0, fresh_capture=True),
            _pending(h, 'c', capture_at=0.0, fresh_capture=False),
            _pending(h, 'e', capture_at=2.0, fresh_capture=True, state='leased'),
            ('jobs', 'f', job(h, 'f', capture_at=0.5, fresh_capture=True, merge_pending=False)),
            _pending(h, 'g', owner='p', capture_at=0.1, fresh_capture=True),
        ],
    )
    key = owner_key(h.uid('o'))
    assert [row['segment_id'] for row in h.store.fresh_pending(key, 2)] == ['b', 'e']
    assert [row['segment_id'] for row in h.store.fresh_pending(key, 10)] == ['b', 'e', 'a']


def test_merge_poll_preserves_capture_order_and_fresh_wait(h):
    from utils.batch_pipeline.merge import _fresh_pick

    terminals = ('committed', 'dead', 'quarantined', 'privacy_blocked', 'partial_retired', 'provider_superseded')
    nonterminal = (
        'ready',
        'leased',
        'retry',
        'result_ready',
        'record_pending',
        'held',
        'provider_pending',
        'provider_running',
        'vendor_held',
        'future_state',
    )
    for state in (*terminals, *nonterminal):
        put_all(h, [_pending(h, state, capture_at=0.0 if state in terminals else 1.0, fresh_capture=True, state=state)])
    key = owner_key(h.uid('o'))
    rows = h.store.fresh_pending(key, 32)
    expected = set(nonterminal) | set(terminals)
    assert {r['state'] for r in rows} == expected
    assert h.store.run(lambda tx: tx.first_pending(key))['state'] == rows[0]['state']

    # Isolate a decisionless allowance retry ahead of a completed fresh result.
    for state in (*terminals, *nonterminal):

        def remove(tx):
            current = tx.get('jobs', state)
            tx.put('jobs', state, {**current, 'merge_pending': False})

        h.store.run(remove)
    put_all(
        h,
        [
            _pending(
                h,
                'waiting',
                capture_at=1.0,
                state='retry',
                fresh_capture=True,
                available_at=10.0,
                last_policy_hold={'reason': 'allowance_exhausted'},
            ),
            _pending(h, 'done', capture_at=2.0, state='result_ready', fresh_capture=True, ready_at=10.0),
        ],
    )
    rows = h.store.fresh_pending(key, 32)
    assert [r['segment_id'] for r in rows] == ['waiting', 'done']
    assert h.store.run(lambda tx: tx.first_pending(key))['segment_id'] == 'waiting'
    assert _fresh_pick(rows, 100, 300) == (None, None)
    assert _fresh_pick(rows, 311, 300)[1]['segment_ids'] == ['waiting']


def test_merge_poll_preserves_recovery_and_durable_terminal_transitions(h, monkeypatch):
    monkeypatch.setenv('BATCH_ALLOWANCE_PARK_ENABLED', 'off')  # Legacy retry behavior under rollback.
    from utils.batch_pipeline.contracts import WorkResult
    from utils.batch_pipeline.merge import OrderedMerge
    from utils.batch_pipeline.retry_policy import quarantine_job

    queue = Scheduler(h.store)
    uid = h.uid('o')
    assert queue.enqueue(WorkItem('recover-me', uid, 1, 'gs://synthetic/input', 30, Priority.FRESH), 100)
    lease = queue.pull(101)[0]
    assert queue.defer('recover-me', lease.token, 102, 30, held_reason='allowance_exhausted')
    assert h.store.due('retry', 133, 10) == ['recover-me']
    assert queue.recover(133) == 1
    lease = queue.pull(134)[0]
    assert queue.complete(WorkResult('recover-me', 'gs://synthetic/result'), lease.token, 135)
    assert OrderedMerge(h.store).commit_next(uid, 136) is not None
    assert h.store.run(lambda tx: tx.get('jobs', 'recover-me'))['state'] == 'committed'

    assert queue.enqueue(WorkItem('fail-me', uid, 2, 'gs://synthetic/input2', 30, Priority.FRESH), 140)

    def quarantine(tx):
        current = tx.get('jobs', 'fail-me')
        quarantine_job(tx, current, 141, 'worker_failed')
        tx.put('jobs', 'fail-me', current)

    h.store.run(quarantine)
    assert h.store.run(lambda tx: tx.get('jobs', 'fail-me'))['state'] == 'quarantined'

    # Retained terminal rows remain directly addressable for fenced redrive.
    def expire(tx):
        current = tx.get('jobs', 'fail-me')
        tx.put(
            'jobs',
            'fail-me',
            {**current, 'state': 'dead', 'merge_pending': True, 'dead_letter_reason': 'synthetic_failure'},
        )

    h.store.run(expire)
    assert h.store.run(lambda tx: tx.get('jobs', 'fail-me'))['state'] == 'dead'
    assert h.store.run(lambda tx: queue.redrive_in_transaction(tx, tx.get('jobs', 'fail-me'), 142, operator=True))
    assert h.store.run(lambda tx: tx.get('jobs', 'fail-me'))['state'] == 'ready'

    assert queue.enqueue(WorkItem('fenced', h.uid('p'), 3, 'gs://synthetic/private', 30, Priority.FRESH), 150)
    assert 'fenced' in {lease.item.segment_id for lease in queue.pull(151, 2)}
    h.customer.block_privacy(h.uid('p'))
    assert h.store.quarantine_fenced('fenced', 152)
    fenced = h.store.run(lambda tx: tx.get('jobs', 'fenced'))
    # A privacy-fenced unit leaves the owner's merge FIFO: only a taken-back account deletion restarts it, so a
    # merge_pending head would wedge every later recording of that owner (2026-12-03: 1,167 wedged units).
    assert fenced['state'] == 'privacy_blocked' and fenced['merge_pending'] is False
    pending = h.store.run(lambda tx: tx.first_pending(fenced['owner_key']))
    assert pending is None or pending['segment_id'] != 'fenced'


def test_held_merge_owners_rotates_markers_and_resolves_the_owner_from_pending_work(h):
    held = owner_key(h.uid('o'))
    put_all(
        h,
        [
            _pending(h, 'a', state='dead'),
            ('merge_holds', held, {'held': True}),
            ('merge_holds', 'ok-stale', {'held': True}),
            ('merge_holds', owner_key(h.uid('p')), {'held': False}),
        ],
    )
    expected = sorted([(held, h.uid('o')), ('ok-stale', None)])  # document-name (byte) order
    assert h.store.held_merge_owners(10) == expected
    assert h.store.held_merge_owners(1) == expected[:1]
    assert h.store.held_merge_owners(10, after=expected[0][0]) == expected[1:]


def test_projection_successor_follows_one_link_and_fails_closed_on_a_fork(h):
    key = 'ok-log'
    links = {'r1': None, 'r2': 'r1', 'r3': 'r2', 'r3b': 'r2'}
    rows = []
    for segment, previous in links.items():
        rows.append(('jobs', segment, job(h, segment)))
        rows.append(('results', segment, {'segment_id': segment, 'owner_key': key, 'previous_segment_id': previous}))
    rows.append(('jobs', 'r9', job(h, 'r9')))
    rows.append(('results', 'r9', {'segment_id': 'r9', 'owner_key': key}))  # no link field never equals None
    rows.append(('jobs', 'x1', job(h, 'x1')))
    rows.append(('results', 'x1', {'segment_id': 'x1', 'owner_key': 'ok-other', 'previous_segment_id': 'r1'}))
    put_all(h, rows)
    assert h.store.projection_successor(key, None) == 'r1'
    assert h.store.projection_successor(key, 'r1') == 'r2'
    assert h.store.projection_successor(key, 'r2') is None  # two successors: fail closed
    assert h.store.projection_successor(key, 'missing') is None


def test_ready_for_capacity_counts_only_due_admissible_ready_work(h):
    def row(segment, priority=1, state='ready', available_at=10.0, outcome='unattempted'):
        decision = {} if outcome is None else {'compute_decision': {'outcome': outcome}}
        return _pending(h, segment, priority=priority, state=state, available_at=available_at, **decision)

    put_all(
        h,
        [
            row('a'),
            row('b', outcome='allowed'),
            row('c', outcome='held'),
            row('d', outcome=None),
            row('e', available_at=500.0),
            row('f', state='leased'),
            row('g', priority=2),
            ('jobs', 'h', job(h, 'h', available_at=10.0, compute_decision={'outcome': 'unattempted'})),
        ],
    )
    assert h.store.ready_for_capacity(1, 100.0) == 2
    assert h.store.ready_for_capacity(2, 100.0) == 1
    assert h.store.ready_for_capacity(1, 100.0, since=9.0) == 2
    assert h.store.ready_for_capacity(1, 100.0, since=10.0) == 0  # due before the window: never counted
    empty = h.store.ready_for_capacity(0, 100.0)
    assert empty == 0 and type(empty) is int


@pytest.mark.parametrize('cap,expected', [(None, 5), (1, 1), (4, 4), (5, 5), (6, 5), (1000, 5)])
def test_ready_for_capacity_cap_limits_the_aggregation(h, monkeypatch, cap, expected):
    # SCA-6363: Firestore must honour limit() under count(); every backend answers min(true count, cap).
    monkeypatch.delenv('BATCH_READY_COUNT_CAP_ENABLED', raising=False)
    put_all(h, [_pending(h, f's{i}', available_at=10.0, compute_decision={'outcome': 'unattempted'}) for i in range(5)])
    count = h.store.ready_for_capacity(1, 100.0, cap=cap)
    assert count == expected and type(count) is int
    monkeypatch.setenv('BATCH_READY_COUNT_CAP_ENABLED', 'false')
    assert h.store.ready_for_capacity(1, 100.0, cap=cap) == 5  # the kill switch restores the full count


@pytest.mark.parametrize('mode', ['eligible', 'uncapped', 'paused', 'allowance_held', 'provider'])
def test_pl945_only_eligible_recent_unit_ends_promote_an_old_upload(h, monkeypatch, mode):
    from functools import partial

    from config import reliability_experiments
    from config.policy import BatchUnitPolicy
    from database import batch_pipeline_intake
    from database.batch_pipeline_allowance_hold import IntakeRefusal
    from utils.batch_pipeline import fresh_class, provider_stt_admission
    from utils.batch_pipeline.contracts import ProjectionBinding

    now = 1_800_000_000.0
    uid = h.uid('o')
    queue = Scheduler(h.store)
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv(reliability_experiments.ENV, fresh_class.EXPERIMENT)
    monkeypatch.setenv('BATCH_PIPELINE_PROTECTED_SHARE_ENABLED', 'false')
    monkeypatch.setattr(fresh_class, '_gate', fresh_class.Gate(limit=1))
    monkeypatch.setattr(fresh_class, 'time', SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(batch_pipeline_intake, 'time', SimpleNamespace(time=lambda: now))

    intake_refusal = None
    if mode == 'allowance_held':
        monkeypatch.setenv('BATCH_ALLOWANCE_PARK_ENABLED', 'true')
        monkeypatch.setenv('BATCH_ALLOWANCE_INTAKE_PARK_ENABLED', 'true')
        intake_refusal = IntakeRefusal(now, (None, None))

    paused = Mock()
    if mode == 'paused':
        monkeypatch.setenv('BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED', 'false')
    if mode in ('paused', 'uncapped'):
        monkeypatch.setattr(fresh_class.PROMOTIONS.labels('paused'), 'inc', paused)
        existing = WorkItem('existing-fresh', h.uid('p'), now - 40, 'gs://synthetic/existing', 30, Priority.FRESH)
        assert queue.enqueue(existing, now)
        assert h.store.ready_for_capacity(Priority.FRESH, now) == 1

    provider = mode == 'provider'
    enqueue = None
    policy = BatchUnitPolicy(batch_enabled=True)
    if provider:
        route = provider_stt_admission.SttRoute('provider', 'unsupported_language', 'modulate', 'ja')
        enqueue = partial(provider_stt_admission.enqueue_in_transaction, route=route)
        policy = BatchUnitPolicy(
            batch_enabled=True,
            stt_route=route.stt_route,
            provider_reason=route.provider_reason,
            provider_service=route.provider_service,
        )

    captures = [
        ('older', now - 900, None),
        ('untrusted', now - 70, 'untrusted'),
        ('just-ended', now - 40, None),
        ('future-end', now - 5, None),
    ]
    items = [
        WorkItem(
            segment,
            uid,
            start,
            f'gs://synthetic/{segment}',
            30,
            Priority.RECENT,
            unit_kind='capture_span',
            privacy_generation=0,
            requires_compute_admission=mode == 'allowance_held',
            capture_time_trust=trust,
        )
        for segment, start, trust in captures
    ]
    segments = tuple(item.segment_id for item in items)
    binding = ProjectionBinding(uid, 'synthetic-upload', 'synthetic-content', segments)
    result = fresh_class.admit_served(
        batch_pipeline_intake.admit,
        h.store,
        items,
        binding,
        now,
        namespace=h.namespace,
        intake={'owner_id': uid, 'lane': 'backfill', 'segment_ids': list(segments)},
        policy=policy,
        enqueue=enqueue,
        intake_refusal=intake_refusal,
        served=('backfill', 900.0, Priority.RECENT, provider),
    )
    assert result['outcome'] == 'batch'
    if mode == 'paused':
        paused.assert_called_once_with()
    elif mode == 'uncapped':
        paused.assert_not_called()
    promoted = mode in ('eligible', 'uncapped')

    rows, intake = h.store.run(
        lambda tx: ([tx.get('jobs', segment) for segment in segments], tx.get('intakes', binding.job_id))
    )
    assert intake['lane'] == 'backfill'
    assert [row['priority'] for row in rows] == [
        Priority.RECENT,
        Priority.RECENT,
        Priority.FRESH if promoted else Priority.RECENT,
        Priority.RECENT,
    ]
    assert {row['segment_id']: row['admitted_priority'] for row in rows if 'admitted_priority' in row} == (
        {'just-ended': Priority.RECENT} if promoted else {}
    )
    expected_state = {'allowance_held': 'allowance_held', 'provider': 'provider_pending'}.get(mode, 'ready')
    assert {row['state'] for row in rows} == {expected_state}
    expected = {
        'eligible': ['just-ended', 'older'],
        'paused': ['existing-fresh', 'older'],
        'uncapped': ['existing-fresh', 'just-ended'],
        'allowance_held': [],
        'provider': [],
    }
    pulled = [lease.item.segment_id for lease in queue.pull(now, limit=2)]
    # The two fresh owners can tie on service and land on different shards.
    if mode == 'uncapped':
        assert set(pulled) == set(expected[mode])
    else:
        assert pulled == expected[mode]


@pytest.mark.parametrize('first,second', [('live', 'receipt'), ('receipt', 'live')])
@pytest.mark.parametrize(
    'case', ['completed', 'incomplete', 'missing_result', 'changed', 'different_device', 'different_audio']
)
def test_pl972_cross_path_pcm_mask_requires_durable_transcription(h, monkeypatch, first, second, case):
    from random import Random
    from struct import pack

    from config.policy import BatchUnitPolicy
    from database.batch_pipeline_intake import admit
    from diarizer.batch_pipeline_models import StagedAudio
    from utils.batch_pipeline import live_receipt_overlap as overlap
    from utils.batch_pipeline.audio import RATE, audio_unit
    from utils.batch_pipeline.contracts import ProjectionBinding
    from utils.batch_pipeline.recovery_disposition import inspect_audio

    now = 1_800_000_000.0
    uid = h.uid('o')
    switch = 'BATCH_IOS_LIVE_RECEIPT_OVERLAP_ENABLED'
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setenv(switch, 'true')
    if h.name != 'emulator':
        # The production bounded snapshot currently speaks Firestore. Exercise
        # the same proof and commit over the replacement Store read interface.
        monkeypatch.setattr(overlap, '_snapshot', lambda store, read, budget: store.run(read))

    def pcm(seed, samples):
        rng = Random(seed)
        return pack(f'<{samples}h', *(rng.randrange(1, 30_000) for _ in range(samples)))

    shared_samples = 2 * RATE + 113
    shared = pcm(1, shared_samples)
    left, right = pcm(2, RATE // 3), pcm(3, RATE // 2)
    receipt_samples = pcm(4, shared_samples) if case == 'different_audio' else shared
    source = {'live': left + shared, 'receipt': receipt_samples + right}
    items, bindings, originals = {}, {}, {}
    for kind, samples in source.items():
        live = kind == 'live'
        device = 'second-phone' if kind == 'receipt' and case == 'different_device' else 'first-phone'
        conversation = 'native-capture' if live else None
        start = now - (60 if live or case == 'different_audio' else 29)
        uri = f'gs://synthetic-audio/{kind}#1'
        audio = audio_unit(start, samples)
        originals[uri] = audio.wav
        items[kind] = WorkItem(
            kind,
            uid,
            start,
            uri,
            audio.duration_seconds,
            Priority.FRESH,
            conversation_id=conversation,
            privacy_generation=0,
            capture_time_trust=None if live else 'untrusted',
        )
        bindings[kind] = ProjectionBinding(
            uid,
            f'upload-{kind}',
            f'content-{kind}',
            (kind,),
            client_device_id=device,
            client_platform='ios',
            private_cloud_sync_enabled=True,
            target_conversation_id=conversation,
            record_origin=live,
            native_record=live,
        )
    h.seed_admission_conversation(
        uid,
        'native-capture',
        {
            'status': 'completed',
            'record_lane_owner': 'batch_live_v1',
            'record_audio_closed': True,
            'private_cloud_sync_enabled': True,
            'server_batch_only': True,
            'client_device_id': 'first-phone',
            'client_platform': 'ios',
        },
    )
    native_reservation = {
        'state': 'record_pending',
        'owner_id': uid,
        'conversation_id': 'native-capture',
        'record_content_id': 'content-live',
        'privacy_generation': 0,
    }
    put_all(h, [('jobs', 'live', native_reservation)])

    def fetch_audio(item, **kwargs):
        return originals[item.audio_uri]

    def prepare(kind):
        return overlap.prepare(
            h.store, SimpleNamespace(fetch_audio=fetch_audio), [items[kind]], bindings[kind], now, kind=kind
        )

    def accept(kind, proposed):
        units, proof = proposed
        return admit(
            h.store,
            units,
            bindings[kind],
            now,
            namespace=h.namespace,
            live_receipt_proof=proof,
            policy=BatchUnitPolicy(batch_enabled=True),
        )

    assert accept(first, prepare(first)) == {'outcome': 'batch', 'job_id': bindings[first].job_id}
    queue = Scheduler(h.store)
    (lease,) = queue.pull(now, limit=1)
    assert lease.item.segment_id == first
    if case == 'missing_result':
        h.store.run(lambda tx: tx.put('jobs', first, {**tx.get('jobs', first), 'state': 'result_ready'}))
    elif case != 'incomplete':
        assert queue.complete(WorkResult(first, f'gs://synthetic-results/{first}'), lease.token, now)

    proposed = prepare(second)
    mask_start = len(left) // 2 if second == 'live' else 0
    expected_range = (mask_start, mask_start + shared_samples)
    assert proposed[0][0].live_receipt_overlap_samples == (expected_range if case in {'completed', 'changed'} else ())
    if case == 'changed':
        before = h.store.run(lambda tx: tx.get('jobs', second))
        h.store.run(lambda tx: tx.put('jobs', first, {**tx.get('jobs', first), 'state': 'allowance_held'}))
        with pytest.raises(overlap.OverlapChanged):
            accept(second, proposed)
        assert h.store.run(lambda tx: tx.get('jobs', second)) == before
        proposed = prepare(second)
        assert proposed[0][0].live_receipt_overlap_samples == ()

    receipt = accept(second, proposed)
    assert receipt == {'outcome': 'batch', 'job_id': bindings[second].job_id}
    monkeypatch.delenv(switch)
    assert accept(second, prepare(second)) == receipt  # Lost ACK after rollback of the writer switch.

    expected = source.copy()
    if case == 'completed':
        start_byte, end_byte = (sample * 2 for sample in expected_range)
        expected[second] = source[second][:start_byte] + bytes(end_byte - start_byte) + source[second][end_byte:]
    for kind in (first, second):
        row = h.store.run(lambda tx: tx.get('jobs', kind))
        item = WorkItem.from_dict(row)
        assert item.audio_uri == items[kind].audio_uri
        assert item.capture_at == items[kind].capture_at
        assert item.duration_seconds == items[kind].duration_seconds
        gpu = (StagedAudio(fetch_audio).decode(item) * 32_768).astype('<i2').tobytes()
        provider, _, _ = inspect_audio(item, fetch_audio(item), vad=lambda _: [])
        assert gpu == provider == expected[kind]


def test_oldest_uncommitted_age_skips_allowance_holds(h):
    hold = {'compute_decision': {'outcome': 'held', 'reason': 'allowance_exhausted'}}
    parked = {'last_policy_hold': {'reason': 'allowance_exhausted'}}
    put_all(h, [_pending(h, 'a', enqueued_at=1.0, **hold), _pending(h, 'b', enqueued_at=2.0, **parked)])
    assert h.store.oldest(1) is None  # only holds, and the scan was not truncated
    put_all(h, [_pending(h, 'c', enqueued_at=3.0)])
    assert h.store.oldest(1) == 3.0
    assert h.store.oldest(1, ready_only=True) == 1.0


@pytest.fixture
def incident_window(monkeypatch):
    # Incident share can lend slots to old captures only on rollback.
    monkeypatch.setenv('BATCH_PIPELINE_AMBIENT_IDLE_ONLY_ENABLED', 'false')
    now = 1_800_000_000.0
    floor = now - 26 * 3600
    monkeypatch.setenv('BATCH_PIPELINE_PROTECTED_SHARE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROTECTED_SHARE_PERCENT', '100')
    monkeypatch.setenv('BATCH_PIPELINE_PROTECTED_CAPTURED_SINCE', str(floor))
    monkeypatch.setenv('BATCH_PIPELINE_HEAD_PRIORITY_ENABLED', 'false')
    return now, floor


def test_pl919_incident_captures_lease_before_backlog_and_lend_unused_slots(h, incident_window):
    now, floor = incident_window
    queue = Scheduler(h.store)
    captures = {
        'stock-recent': (floor - 1, Priority.RECENT),
        'stock-deep': (floor - 3600, Priority.DEEP),
        'at-floor': (floor, Priority.RECENT),
        'after-floor': (floor + 1, Priority.RECENT),
    }
    for segment, (capture_end, priority) in captures.items():
        # Same owner and admission class for the recent rows. Only the capture
        # window can move the incident work ahead of the older queue head.
        item = WorkItem(segment, h.uid('o'), capture_end - 30, f'gs://synthetic/{segment}', 30, priority)
        assert queue.enqueue(item, now)

    leases = queue.pull(now, 4)
    assert {lease.item.segment_id for lease in leases[:2]} == {'at-floor', 'after-floor'}
    assert {lease.item.segment_id for lease in leases[2:]} == {'stock-recent', 'stock-deep'}
    for lease in leases:
        capture_end, priority = captures[lease.item.segment_id]
        row = h.store.run(lambda tx: tx.get('jobs', lease.item.segment_id))
        assert lease.item.priority == row['priority'] == priority
        assert 'admitted_priority' not in row
        assert row['capture_at'] == capture_end - 30
        assert row['merge_pending'] is True
        assert row['fresh_capture'] is False


def test_pl919_full_protected_share_preserves_oldest_due_retry_service(h, incident_window):
    now, floor = incident_window
    queue = Scheduler(h.store)
    captures = {
        'stock-a': floor - 3600,
        'stock-b': floor - 3500,
        'stock-c': floor - 3400,
        'incident-a': floor + 600,
        'incident-b': floor + 700,
        'incident-c': floor + 800,
    }
    for offset, (segment, start) in enumerate(captures.items()):
        attempt_at = now - 600 + offset
        item = WorkItem(segment, h.uid('o'), start, f'gs://synthetic/{segment}', 30, Priority.RECENT)
        assert queue.enqueue(item, attempt_at)
        [lease] = queue.pull(attempt_at)
        assert lease.item.segment_id == segment
        assert queue.fail(segment, lease.token, attempt_at)

    assert Scheduler(h.store).recover(now, limit=4) == 4
    states = h.store.run(lambda tx: {segment: tx.get('jobs', segment)['state'] for segment in captures})
    assert states['stock-a'] == states['stock-b'] == 'ready'
    assert states['stock-c'] == 'retry'
    assert sorted(states[segment] for segment in ('incident-a', 'incident-b', 'incident-c')) == [
        'ready',
        'ready',
        'retry',
    ]


def test_key_tie_breaks_use_firestore_byte_order_not_the_database_collation(h):
    """Firestore orders names bytewise; a locale collation would put 'a' before 'B' and 'ä' before 'z'."""
    keys = ['ä', 'a', 'z', 'B']  # byte order: B < a < z < ä
    rows = []
    for key in keys:
        rows.append(_pending(h, key, capture_at=1.0, state='retry', available_at=1.0))
        rows.append(('results', key, {'segment_id': key, 'projection_state': 'pending', 'committed_at': 1.0}))
    put_all(h, rows)
    assert h.store.run(lambda tx: tx.first_pending(owner_key(h.uid('o'))))['segment_id'] == 'B'
    assert h.store.due('retry', 5.0, 100) == ['B', 'a', 'z', 'ä']
    first, cursor = h.store.projection_page(2)
    assert first == ['B', 'a'] and h.store.projection_page(2, after=cursor)[0] == ['z', 'ä']


def test_projection_page_narrows_to_requested_drain_states(h):
    rows = []
    for i, state in enumerate(('pending', 'quarantine_held', 'completed', 'ready')):
        rows.append(('jobs', f'q{i}', job(h, f'q{i}')))
        rows.append(('results', f'q{i}', {'segment_id': f'q{i}', 'projection_state': state, 'committed_at': 1.0 + i}))
    put_all(h, rows)
    assert h.store.projection_page(10)[0] == ['q0', 'q3']
    assert h.store.projection_page(10, states=('quarantine_held',))[0] == ['q1']
    with pytest.raises(ValueError):
        h.store.projection_page(10, states=('completed',))


# -- contention ---------------------------------------------------------------------------------------------
def test_concurrent_read_modify_write_never_loses_an_update(h):
    need(h, 'sim')  # the simulator is single-threaded by design
    put_all(h, [('owners', 'ctr', {'n': 0})])

    def bump(_):
        def body(tx):
            row = tx.get('owners', 'ctr')
            tx.put('owners', 'ctr', {'n': row['n'] + 1})

        h.store.run(body)

    with ThreadPoolExecutor(max_workers=2) as pool:  # Firestore aborts after 5 attempts under heavier contention
        list(pool.map(bump, range(6)))
    assert h.store.run(lambda tx: tx.get('owners', 'ctr'))['n'] == 6


# -- daily parity: fenced scheduler pulls (PL-141/142/143, source PR #23927) ---------------------------
@pytest.fixture
def pull_case(h, monkeypatch):
    from utils.batch_pipeline import scheduler as scheduler_module

    monkeypatch.setenv('BATCH_SHARD_SPREAD_ENABLED', 'true')
    # All timestamps, including time spent between claim and commit, are explicit.
    clock = [100.0]
    monkeypatch.setattr(scheduler_module, 'monotonic', lambda: clock[0])
    queue = Scheduler(h.store)
    for segment in ('a', 'b'):
        assert queue.enqueue(WorkItem(segment, h.uid('o'), 1, f'gs://synthetic/{segment}', 30, Priority.FRESH), 1000)
    key = scheduler_owner_key(h.uid('o'))
    shard = scheduler_control_key(key)
    keys = [('jobs', 'a'), ('jobs', 'b'), ('queues', f'0_{key}'), ('owners', key), ('control', shard)]

    def snapshot():
        return h.store.run(lambda tx: [tx.get(table, name) for table, name in keys])

    return queue, shard, clock, snapshot


def test_pl141_busy_pull_claim_leaves_queue_and_control_untouched(h, pull_case, monkeypatch):
    queue, shard, _, snapshot = pull_case
    assert h.store.acquire_pull_claim(shard, 'holder', 1000, 30)
    before = snapshot()
    run = h.store.run
    reads, writes = [], []

    class ObservedTransaction:
        def __init__(self, tx):
            self.tx = tx

        def __getattr__(self, name):
            return getattr(self.tx, name)

        def get(self, table, key):
            reads.append(table)
            return self.tx.get(table, key)

        def put(self, table, key, value):
            writes.append(table)
            return self.tx.put(table, key, value)

        def delete(self, table, key):
            writes.append(table)
            return self.tx.delete(table, key)

    def observed_run(body):
        return run(lambda tx: body(ObservedTransaction(tx)))

    monkeypatch.setattr(h.store, 'run', observed_run)
    assert queue.pull(1001) == []
    # Postgres acquires through a transaction; Firestore uses conditional CAS.
    # Neither may enter the queue/control read set or write anything when busy.
    assert set(reads) <= {'pull_claims'} and writes == []
    monkeypatch.setattr(h.store, 'run', run)
    assert snapshot() == before
    assert run(lambda tx: tx.get('pull_claims', shard)) == {'token': 'holder', 'expires_at': 1030}
    assert not h.store.acquire_pull_claim(shard, 'follower', 1029.999, 30)
    assert run(lambda tx: tx.get('pull_claims', shard)) == {'token': 'holder', 'expires_at': 1030}


@pytest.mark.parametrize('takeover', [False, True], ids=['expired', 'replaced'])
def test_pl142_paused_holder_cannot_mutate_or_release_a_new_claim(h, pull_case, monkeypatch, takeover):
    queue, shard, clock, snapshot = pull_case
    before = snapshot()
    acquire = h.store.acquire_pull_claim
    issued = []

    def pause_after_acquisition(key, token, now, ttl):
        won = acquire(key, token, now, ttl)
        assert won and key == shard
        issued.append(token)
        clock[0] += ttl  # expires exactly at the transaction's current time
        if takeover:
            assert acquire(key, 'replacement', now + ttl, ttl)
        return won

    monkeypatch.setattr(h.store, 'acquire_pull_claim', pause_after_acquisition)
    assert queue.pull(1000) == []
    assert len(issued) == 1
    assert snapshot() == before
    claim = h.store.run(lambda tx: tx.get('pull_claims', shard))
    assert claim == {
        'token': 'replacement' if takeover else issued[0],
        'expires_at': 1060 if takeover else 1030,
    }
    monkeypatch.setattr(h.store, 'acquire_pull_claim', acquire)
    # A reconstructed scheduler cannot renew/clear a live replacement either.
    if takeover:
        assert Scheduler(h.store).pull(1059) == []
        assert h.store.run(lambda tx: tx.get('pull_claims', shard)) == claim
    (lease,) = Scheduler(h.store).pull(1060 if takeover else 1030)
    assert lease.item.segment_id == 'a' and lease.attempt == 1


def test_pl143_failed_pull_rolls_back_release_and_restart_recovers_after_expiry(h, pull_case, monkeypatch):
    queue, shard, _, snapshot = pull_case
    before = snapshot()
    run = h.store.run

    class BeforeCommitFailure(RuntimeError):
        pass

    def abort_after_body(body):
        def abort(tx):
            result = body(tx)
            if isinstance(result, bool):  # Postgres's separate claim-acquisition transaction
                return result
            assert result[0] is not None  # the real pull buffered a job lease and claim release
            raise BeforeCommitFailure('synthetic abort after pull body, before commit')

        return run(abort)

    monkeypatch.setattr(h.store, 'run', abort_after_body)
    with pytest.raises(BeforeCommitFailure, match='before commit'):
        queue.pull(1000)
    monkeypatch.setattr(h.store, 'run', run)
    assert snapshot() == before
    claim = run(lambda tx: tx.get('pull_claims', shard))
    assert claim['token'] and claim['expires_at'] == 1030
    restarted = Scheduler(h.store)
    assert restarted.pull(1029.999) == []
    assert snapshot() == before
    first, second = restarted.pull(1030, 2)
    assert [first.item.segment_id, second.item.segment_id] == ['a', 'b']
    assert first.token != second.token and first.attempt == second.attempt == 1
    assert run(lambda tx: tx.get('pull_claims', shard)) == {'token': '', 'expires_at': 0.0}
    assert Scheduler(h.store).pull(1031) == []  # issued job leases remain exclusive
    for lease in (first, second):
        row = run(lambda tx: tx.get('jobs', lease.item.segment_id))
        assert row['state'] == 'leased' and row['token'] == lease.token


def test_reading_a_missing_document_fences_a_concurrent_create(h):
    need(h, 'sim')  # the simulator is single-threaded by design

    def create(i):
        def body(tx):
            if tx.get('gpus', 'slot'):
                return False
            tx.put('gpus', 'slot', {'token': f't{i}'})
            return True

        return h.store.run(body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        created = list(pool.map(create, range(4)))
    assert created.count(True) == 1
    assert h.store.run(lambda tx: tx.get('gpus', 'slot'))['token'] in {f't{i}' for i in range(4)}


def test_concurrent_schedulers_lease_every_job_exactly_once(h):
    """Four pullers over one store (A3 contention gate): no job is lost, none is leased twice."""
    need(h, 'sim')  # the simulator is single-threaded by design
    import threading
    import time

    from utils.batch_pipeline.contracts import Priority, WorkItem
    from utils.batch_pipeline.scheduler import Scheduler

    owners = [h.seed_user(f'c{i}') for i in range(4)]
    expected = set()
    seed = Scheduler(h.store)
    for i, uid in enumerate(owners):
        for j in range(3):
            segment = f'c{i}-{j}'
            expected.add(segment)
            seed.enqueue(WorkItem(segment, uid, 1000.0 + j, f'gs://synthetic/{segment}', 30.0, Priority.DEEP), 1.0)
    leased: list[str] = []
    lock = threading.Lock()

    def drain(worker):
        scheduler = Scheduler(h.store, worker_id=f'w{worker}')
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            with lock:
                if len(leased) >= len(expected):
                    return
            got = scheduler.pull(time.time(), 1)
            with lock:
                leased.extend(lease.item.segment_id for lease in got)
            if not got:
                time.sleep(0.05)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(drain, range(4)))
    assert sorted(leased) == sorted(expected)


def test_ordered_merge_retained_terminal_head_and_later_result(h):
    from utils.batch_pipeline.contracts import WorkResult
    from utils.batch_pipeline.merge import OrderedMerge

    uid = h.uid('o')
    queue = Scheduler(h.store)
    for segment, capture in [('terminal', 1), ('later', 2)]:
        assert queue.enqueue(WorkItem(segment, uid, capture, 'gs://synthetic/input', 30, Priority.FRESH), 100)
    leases = {lease.item.segment_id: lease for lease in queue.pull(101, 2)}
    assert queue.complete(WorkResult('later', 'gs://synthetic/result'), leases['later'].token, 102)

    def retain(tx):
        old = tx.get('jobs', 'terminal')
        old.update(state='dead', merge_pending=True, token='', lease_until=0, dead_letter_reason='synthetic_failure')
        tx.put('jobs', 'terminal', old)
        return old

    terminal = h.store.run(retain)
    merge = OrderedMerge(h.store, head_wait_seconds=0, catch_up_depth=0)
    entry = merge.commit_next(uid, 103)
    assert h.store.run(lambda tx: tx.get('jobs', 'terminal')) == terminal
    assert entry is None
    assert h.store.run(lambda tx: tx.get('results', 'later')) == {}


@pytest.mark.parametrize('head_state', ['dead', 'future_state'])
def test_head_priority_never_promotes_past_a_terminal_or_unknown_predecessor(h, head_state):
    from utils.batch_pipeline.scheduler import _prefer_merge_head

    put_all(
        h,
        [
            _pending(h, 'head', capture_at=1, state=head_state, next='middle', duration_seconds=30),
            _pending(h, 'middle', capture_at=2, next='selected', duration_seconds=30, available_at=1),
            _pending(h, 'selected', capture_at=3, next=None, duration_seconds=30, available_at=1),
        ],
    )
    observations = []

    def pick(tx):
        return _prefer_merge_head(
            tx,
            {'tail': 'selected'},
            tx.get('jobs', 'selected'),
            [1],
            observations,
            now=10,
            max_seconds=60,
        )

    assert h.store.run(pick)['segment_id'] == 'selected'
    assert h.store.run(lambda tx: tx.get('jobs', 'head'))['state'] == head_state
    assert observations == []


@pytest.mark.parametrize('state', ['missing', None])
def test_missing_and_null_pending_state_stays_visible(h, state):
    legacy = job(h, 'legacy', state=state, merge_pending=True, fresh_capture=True, privacy_generation=0)
    if state == 'missing':
        del legacy['state']
    put_all(h, [('jobs', 'legacy', legacy)])
    key = owner_key(h.uid('o'))
    assert h.store.fresh_pending(key, 32) == [legacy]
    assert h.store.run(lambda tx: tx.first_pending(key)) == legacy
    assert h.store.run(lambda tx: tx.get('jobs', 'legacy')) == legacy


def test_state_census_counts_only_pending_missing_null_or_unknown_rows(h, monkeypatch):
    if h.name != 'emulator':
        pytest.skip('Firestore aggregate API only')
    from scripts.batch_pipeline_poll_state_census import KNOWN_STATES, census

    rows = [('jobs', state, job(h, state, state=state, merge_pending=True)) for state in KNOWN_STATES]
    put_all(h, rows)
    client = h.store.client
    collection = f'{h.store.namespace}_jobs'

    def forbid_document_reads(*args, **kwargs):
        pytest.fail('census must use aggregation COUNT, never document reads')

    commit = client._firestore_api.commit

    def aggregate_only_commit(request, **kwargs):
        assert not request['writes']
        return commit(request, **kwargs)

    with monkeypatch.context() as census_only:
        census_only.setattr(client._firestore_api, 'commit', aggregate_only_commit)
        census_only.setattr(client._firestore_api, 'run_query', forbid_document_reads)
        census_only.setattr(client._firestore_api, 'batch_get_documents', forbid_document_reads)
        assert census(client.transaction(read_only=True), client, collection) == 0
    missing = job(h, 'missing', merge_pending=True)
    del missing['state']
    put_all(
        h,
        [
            ('jobs', 'missing', missing),
            ('jobs', 'null', job(h, 'null', state=None, merge_pending=True)),
            ('jobs', 'unknown', job(h, 'unknown', state='future_state', merge_pending=True)),
            ('jobs', 'not_pending', job(h, 'not_pending', state=None, merge_pending=False)),
        ],
    )
    with monkeypatch.context() as census_only:
        census_only.setattr(client._firestore_api, 'commit', aggregate_only_commit)
        census_only.setattr(client._firestore_api, 'run_query', forbid_document_reads)
        census_only.setattr(client._firestore_api, 'batch_get_documents', forbid_document_reads)
        assert census(client.transaction(read_only=True), client, collection) == 3


def test_transactional_fresh_cursor_is_exclusive_and_orders_ties(h):
    rows = [
        job(h, segment, merge_pending=True, fresh_capture=segment != 'b', state=state)
        for segment, state in [('a', 'result_ready'), ('b', 'result_ready'), ('c', 'leased'), ('d', 'result_ready')]
    ]
    put_all(h, [('jobs', row['segment_id'], row) for row in rows])

    def following(segment):
        return h.store.run(lambda tx: tx.fresh_first_pending(rows[0]['owner_key'], after=(1.0, segment)))

    assert following('a')['segment_id'] == 'c'
    assert following('c')['segment_id'] == 'd'
    assert following('d') is None


def test_transactional_fresh_first_sees_ready_past_40_unready_rows_and_terminal_states(h):
    rows = [
        job(
            h,
            f'f{i:02}',
            capture_at=float(i),
            merge_pending=True,
            fresh_capture=True,
            state='result_ready' if i == 40 else 'leased',
        )
        for i in range(41)
    ]
    put_all(h, [('jobs', row['segment_id'], row) for row in rows])
    for state in ('leased', 'dead', 'quarantined', 'committed'):
        row = {**rows[0], 'state': state}
        put_all(h, [('jobs', row['segment_id'], row)])
        first, ready = h.store.run(
            lambda tx: (tx.fresh_first_pending(row['owner_key']), tx.fresh_first_ready_pending(row['owner_key']))
        )
        assert first['segment_id'] == 'f00' and ready['segment_id'] == 'f40'


@pytest.mark.parametrize('head_class', [True, None])
@pytest.mark.parametrize('wait', [0, 60])
@pytest.mark.parametrize('privacy_blocked', [False, True])
def test_unready_fresh_or_legacy_head_does_not_hide_fresh_behind_held_provider(
    h, monkeypatch, head_class, wait, privacy_blocked
):
    from utils.batch_pipeline.merge import OrderedMerge

    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_BACKLOG_RELEASE_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_PROVIDER_MERGE_MEMBERSHIP_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_MERGE_TX_FRESH_GATE_ENABLED', 'true')
    uid = h.uid('o')
    key = scheduler_owner_key(uid)
    rows = [
        job(
            h,
            name,
            owner_key=key,
            capture_at=float(i),
            merge_pending=True,
            fresh_capture=True,
            state='result_ready' if name in ('held', 'fresh') else 'retry',
            protocol_version=1,
            result={'text': ''},
            ready_at=1.0,
        )
        for i, name in enumerate(('head', *(f'blocked-{n}' for n in range(40)), 'held', 'fresh'))
    ]
    if head_class is None:
        rows[0].pop('fresh_capture')
    rows[-2].update(fresh_capture=False, stt_route={'stt_route': 'provider'})
    put_all(h, [('jobs', row['segment_id'], row) for row in rows])
    if privacy_blocked:
        h.customer.block_privacy(uid)
    entry = OrderedMerge(h.store, head_wait_seconds=wait, catch_up_depth=1).commit_next(uid, 100.0)
    assert (entry['segment_id'] if entry else None) == ('fresh' if wait and not privacy_blocked else None)
    assert h.store.run(lambda tx: tx.get('jobs', 'held'))['state'] == 'result_ready'


@pytest.mark.parametrize('initial_state', ['leased', 'dead'])
def test_fresh_settle_or_redrive_before_commit_beats_stale_probe(h, monkeypatch, initial_state):
    from unittest.mock import Mock

    from utils.batch_pipeline.merge import OrderedMerge

    uid = h.uid('o')
    key = scheduler_owner_key(uid)
    rows = [
        job(
            h,
            name,
            owner_key=key,
            capture_at=float(i),
            merge_pending=True,
            fresh_capture=i > 0,
            state=initial_state if i == 1 else 'leased',
            protocol_version=1,
            result={'text': ''},
            ready_at=1.0,
        )
        for i, name in enumerate(('backlog', 'early', 'later'))
    ]
    rows[2]['state'] = 'result_ready'
    put_all(h, [('jobs', row['segment_id'], row) for row in rows])
    stale = [rows[2].copy()]
    probe = Mock(return_value=stale)
    monkeypatch.setattr(h.store, 'fresh_pending', probe)
    tx_type = h.store.run(type)
    first_query, query, put = tx_type.fresh_first_pending, tx_type.fresh_first_ready_pending, tx_type.put
    firsts, reads, writes = [], [], []

    def first(tx, key):
        firsts.append(tx)
        return first_query(tx, key)

    def read(tx, key):
        reads.append(tx)
        return query(tx, key)

    def write(tx, table, key, value):
        if table == 'results':
            writes.append(tx)
        return put(tx, table, key, value)

    monkeypatch.setattr(tx_type, 'fresh_first_pending', first)
    monkeypatch.setattr(tx_type, 'fresh_first_ready_pending', read)
    monkeypatch.setattr(tx_type, 'put', write)
    run, calls = h.store.run, []

    def interleave(body):
        calls.append(body)
        result = run(body)
        if len(calls) == 1:
            assert result is None
            run(lambda tx: tx.put('jobs', 'early', {**rows[1], 'state': 'result_ready'}))
        return result

    monkeypatch.setattr(h.store, 'run', interleave)
    entry = OrderedMerge(h.store, head_wait_seconds=60, catch_up_depth=4).commit_next(uid, 100.0)
    assert entry['segment_id'] == 'early' and entry['fresh_first'] is True
    assert firsts and reads and writes and firsts[-1] is reads[-1] is writes[-1]
    probe.assert_not_called()


def test_ready_owners_skips_an_owner_block_and_ignores_nonpending_or_unready(h):
    rows = [('jobs', f's{i}', job(h, f's{i}', state='result_ready', merge_pending=True)) for i in range(5)]
    rows += [
        ('jobs', 'p', job(h, 'p', owner='p', state='result_ready', merge_pending=True)),
        ('jobs', 'unready', job(h, 'unready', owner_key='z1', merge_pending=True)),
        ('jobs', 'done', job(h, 'done', owner_key='z2', state='result_ready')),
    ]
    put_all(h, rows)
    expected = [(owner_key(h.uid(o)), h.uid(o)) for o in ('o', 'p')]
    assert h.store.ready_owners(None, 1) == expected[:1]
    assert h.store.ready_owners(expected[0][0], 1) == expected[1:]
    assert h.store.ready_owners(expected[1][0], 1) == []

    assert h.store.ready_owners(None, 1, descending=True) == expected[-1:]
    assert h.store.ready_owners(None, 2, ceiling_owner_key=expected[0][0]) == expected[:1]


def test_owner_serialization_prevents_a_pending_head_phantom(h):
    """Admission and merge take the same owner row before querying the head."""
    need(h, 'sim')
    import threading
    from concurrent.futures import TimeoutError as FutureTimeout

    key = owner_key(h.uid('o'))
    put_all(h, [('owners', key, {'revision': 0})])
    queried, attempted, release = threading.Event(), threading.Event(), threading.Event()

    def reader():
        def body(tx):
            owner = tx.get('owners', key)
            assert tx.first_pending(key) is None
            queried.set()
            assert release.wait(10)
            assert tx.first_pending(key) is None
            tx.put('owners', key, {'revision': owner['revision'] + 1})

        h.store.run(body)

    def admitter():
        def body(tx):
            attempted.set()
            owner = tx.get('owners', key)
            tx.put('owners', key, {'revision': owner['revision'] + 1})
            tx.put('jobs', 'phantom', job(h, 'phantom', merge_pending=True))

        h.store.run(body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        held = pool.submit(reader)
        try:
            assert queried.wait(10)
            inserted = pool.submit(admitter)
            assert attempted.wait(10)
            with pytest.raises(FutureTimeout):
                inserted.result(timeout=0.2)
        finally:
            release.set()
        held.result(timeout=30)
        inserted.result(timeout=30)
    assert h.store.run(lambda tx: tx.first_pending(key))['segment_id'] == 'phantom'
    assert h.store.run(lambda tx: tx.get('owners', key))['revision'] == 2
