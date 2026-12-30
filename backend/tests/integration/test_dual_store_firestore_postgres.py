"""A2 on the real primary: ``DualStore(FirestoreStore on the emulator, PostgresStore)``.

Proves the mirror reads ``FirestoreTransaction``'s committed writes, and that Firestore's own value types
(``DatetimeWithNanoseconds``) compare equal to the Postgres copy. Needs the loopback Firestore emulator and
a Postgres; ``OMI_REQUIRE_STORE_BACKENDS=emulator,postgres`` makes a missing one a failure.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from database.batch_pipeline_projection_finish_backfill import BACKFILL_KEY, BACKFILL_VERSION
from testing.store_fixtures import BackendUnavailable, postgres_connect, required_backends

pytestmark = pytest.mark.integration


def _need(name: str, exc: Exception):
    if name in required_backends():
        pytest.fail(f'required {name} backend unavailable: {exc}')
    pytest.skip(str(exc))


@pytest.fixture
def dual(monkeypatch):
    from database.batch_pipeline_store import FirestoreStore
    from database.jobstore.connection import Pool
    from database.jobstore.dual_store import DualStore
    from database.jobstore.postgres_store import PostgresStore
    from testing.store_fixtures import _emulator_client, _new_ids  # type: ignore[attr-defined]

    monkeypatch.delenv('JOBSTORE_SHADOW_WRITES', raising=False)
    try:
        client = _emulator_client()
    except BackendUnavailable as exc:
        _need('emulator', exc)
    try:
        connect = postgres_connect()
    except BackendUnavailable as exc:
        _need('postgres', exc)
    namespace, _ = _new_ids()
    pool = Pool('', connect=connect)
    shadow = PostgresStore(namespace, pool=pool, customer_client=None)
    with pool.connection():  # observation never initiates a connection or credential refresh
        pass
    store = DualStore(FirestoreStore(namespace, firestore_client=client), shadow, budget_s=5.0)
    yield store, shadow, pool
    store.drain(30)
    from database.jobstore.dual_store import MIRRORED_TABLES

    for table in MIRRORED_TABLES:
        for doc in client.collection(f'{namespace}_{table}').stream():
            doc.reference.delete()
    shadow.purge_namespace()
    pool.close()
    client.close()


def _count(table: str, op: str, outcome: str) -> float:
    from database.jobstore.dual_store import SHADOW_PARITY_TOTAL

    return SHADOW_PARITY_TOTAL.labels(table=table, op=op, outcome=outcome)._value.get()


def test_firestore_commits_mirror_and_read_back_at_parity(dual):
    store, shadow, pool = dual
    at = datetime(2026, 10, 19, 12, 30, 1, 123456, tzinfo=timezone.utc)
    docs = {
        ('queues', '0_owner'): {'head': 's1', 'tail': 's2', 'updated_at': at, 'n': 2},
        ('owners', 'owner'): {'privacy_generation': 3, 'blob': b'\x00\x01', 'nested': {'a': [1, 2.5, None]}},
        ('control', 'c0'): {'p0_active': True, 'p0_service': 1.5, 'p0_batch_available_at': 10.0},
    }
    mirrored = {t: _count(t, 'write', 'mirrored') for t, _ in docs}
    matched = {t: _count(t, 'read', 'match') for t, _ in docs}

    store.run(lambda tx: [tx.put(t, k, v) for (t, k), v in docs.items()])
    assert store.drain(30)
    with pool.connection() as conn:
        for (table, key), value in docs.items():
            assert shadow.read_doc(conn, table, key) == value

    read = store.run(lambda tx: {(t, k): tx.get(t, k) for (t, k) in docs})
    assert store.drain(30)
    assert type(read[('queues', '0_owner')]['updated_at']).__name__ == 'DatetimeWithNanoseconds'
    for table, _ in docs:
        assert _count(table, 'write', 'mirrored') == mirrored[table] + 1
        assert _count(table, 'read', 'match') == matched[table] + 1


# Package C exercises the serving implementation, not a second hand-written SQL query.
READ_CASES = [
    ('due', ('retry', 10, 2), {}),
    ('due', ('record_pending', 10, 2), {}),
    ('due_records', (10, 2), {}),
    ('due_records', (10, 2), {'above': 0}),
    ('oldest', (1,), {}),
    ('oldest', (1,), {'ready_only': True}),
    ('oldest_retry', (1,), {}),
    ('oldest_admissible_ready', (1, 10), {}),
    ('ready_for_capacity', (1, 10), {}),
    ('control_candidate', (1, 'batch', 10), {'worker_id': 'synthetic', 'exclude': ('b',)}),
    ('control_candidates', (1, 'batch', 10), {'worker_id': 'synthetic', 'fanout': 2}),
    ('fresh_pending', ('owner', 2), {}),
    ('longest_ready_pending', ('owner',), {}),
    ('packing_candidates', ('owner',), {}),
    ('held_merge_owners', (2,), {}),
    ('held_merge_owners', (2,), {'after': 'owner'}),
    ('projection_pending', (2,), {}),
    ('projection_page', (2,), {}),
    ('projection_page', (2,), {'after': (1.0, 'a')}),
    ('projection_page', (2,), {'due_before': 10}),
    ('projection_successor', ('owner', None), {}),
    ('projection_successor', ('owner', 'a'), {}),
    ('projection_successor', ('owner', 'absent'), {}),
    ('projection_finish_backfill_complete', (), {}),
    ('ready_owners', (None, 2), {}),
    ('ready_owners', ('owner', 2), {}),
    ('ready_owners', (None, 1), {'descending': True}),
    ('ready_owners', (None, 2), {'ceiling_owner_key': 'owner'}),
    ('ready_owners', (None, 1), {}),
    ('allowance_owners', (10, 2), {}),
    ('allowance_owners', (0.5, 2), {}),
    ('allowance_page', (None, None, 2), {}),
    ('allowance_page', ('owner', None, 2), {}),
    ('allowance_page', ('owner', (1.0, 'h'), 2), {}),
    ('allowance_page', (None, (1.0, 'h'), 1), {}),
    ('unsettled_pieces', ('owner', 3), {}),
    ('unsettled_pieces', ('owner', 1), {}),
]
TX_READ_CASES = [
    ('get', ('queues', 'q'), {}),
    ('get', ('jobs', 'absent'), {}),
    ('get', ('gpus', 'g'), {}),
    ('first_pending', ('owner',), {}),
    ('first_ready_pending', ('owner',), {}),
    ('fresh_first_pending', ('owner',), {}),
    ('fresh_first_ready_pending', ('owner',), {}),
    ('ready_predecessor', ('owner', 1, 'target'), {}),
    ('service_frontier', (1,), {}),
    ('get_existing', ('queues', 'q'), {}),
    ('get_existing', ('queues', 'absent'), {}),
]


def _seed_queries(store):
    rows = {}
    for key, state in [('a', 'ready'), ('b', 'retry'), ('r', 'result_ready')]:
        rows['jobs', key] = {
            'segment_id': key,
            'owner_key': 'owner',
            'owner_id': 'synthetic',
            'state': state,
            'priority': 1,
            'capture_at': 1.0,
            'enqueued_at': 1.0,
            'available_at': 1.0,
            'retry_started_at': 1.0,
            'merge_pending': True,
            'fresh_capture': True,
            'next': 'target',
            'ready_at': 2.0,
            'compute_decision': {'outcome': 'unattempted'},
        }
        rows['results', key] = {
            'segment_id': key,
            'owner_key': 'owner',
            'projection_state': 'pending',
            'previous_segment_id': None if key == 'a' else 'a',
            'committed_at': 1.0,
            'projection_finish_due_at': 5.0,
        }
    # A seal wake writes int 0, which the copy's float column answers as 0.0.
    for key, available_at in [('woken', 0), ('waiting', 2.0)]:
        rows['jobs', key] = {
            'segment_id': key,
            'owner_key': 'owner',
            'owner_id': 'synthetic',
            'state': 'record_pending',
            'priority': 1,
            'capture_at': 1.0,
            'enqueued_at': 1.0,
            'available_at': available_at,
            'merge_pending': False,
        }
    rows['queues', 'q'] = {'head': 'a', 'tail': 'r', 'nullable': None}
    rows['merge_holds', 'owner'] = {'held': True}
    # The copy holds a reservation without its segment id; parity compares what the copy is meant to hold.
    rows['gpus', 'g'] = {'token': 't', 'segment_id': 'a', 'lease_until': 9.0}
    # An allowance-parked row and its owner hold (#25281), so those reads compare non-empty results.
    rows['jobs', 'h'] = {**rows['jobs', 'a'], 'segment_id': 'h', 'state': 'allowance_held', 'merge_pending': False}
    rows['jobs', 'h'].pop('fresh_capture')
    rows['allowance_holds', 'owner'] = {'active': True, 'check_at': 1.0}
    # A second owner, so a cursor has a page to return after the first owner, and a second parked row.
    rows['jobs', 'r2'] = {**rows['jobs', 'r'], 'segment_id': 'r2', 'owner_key': 'owner2', 'owner_id': 'synthetic2'}
    rows['jobs', 'h2'] = {**rows['jobs', 'h'], 'segment_id': 'h2', 'capture_at': 2.0}
    rows['allowance_holds', 'owner2'] = {'active': True, 'check_at': 20.0}
    rows['jobs', 'k'] = {**rows['jobs', 'h'], 'segment_id': 'k', 'state': 'quarantined', 'capture_at': 3.0}
    # A completed marker: an implementation that always answers False would otherwise pass.
    rows['control', BACKFILL_KEY] = {'version': BACKFILL_VERSION, 'complete': True}
    for key in ['a', 'b']:
        rows['control', key] = {'p1_active': True, 'p1_service': 1.0, 'p1_batch_available_at': 1.0}
    for (table, key), value in rows.items():
        store.primary.client.collection(f'{store.namespace}_{table}').document(key).set(value)
    store.refresh(list(rows))
    assert store.drain(30)


@pytest.mark.parametrize('query,args,kwargs', READ_CASES + TX_READ_CASES)
@pytest.mark.parametrize('populated', [False, True])
def test_frozen_actual_serving_methods_equal_firestore(dual, query, args, kwargs, populated):
    from database.jobstore.serving_parity import TRANSACTION_QUERIES, compare_serving_query

    store, shadow, _ = dual
    if populated:
        _seed_queries(store)
    assert (
        compare_serving_query(
            store.primary,
            shadow,
            query,
            *args,
            transaction=query in TRANSACTION_QUERIES,
            budget_s=5,
            **kwargs,
        )
        == 'match'
    )


def test_actual_query_drift_is_a_failure_and_mutations_are_refused(dual):
    from database.jobstore.serving_parity import compare_serving_query

    store, shadow, pool = dual
    _seed_queries(store)
    with pool.connection() as conn:
        shadow.delete_doc(conn, 'jobs', 'b')
    assert compare_serving_query(store.primary, shadow, 'due', 'retry', 10, 100, budget_s=5) == 'mismatch'
    with pytest.raises(ValueError, match='serving reads'):
        compare_serving_query(store.primary, shadow, 'acquire_pull_claim', 'a', 'token', 10, 30)


def test_a_copy_that_still_holds_a_reservations_segment_is_a_mismatch(dual):
    """A row copied before the field became Firestore-only must not read as parity."""
    from database.jobstore.serving_parity import compare_serving_query

    store, shadow, pool = dual
    _seed_queries(store)
    assert compare_serving_query(store.primary, shadow, 'get', 'gpus', 'g', transaction=True, budget_s=5) == 'match'
    with pool.connection() as conn:
        shadow.write_doc(conn, 'gpus', 'g', {'token': 't', 'segment_id': 'a', 'lease_until': 9.0})
    assert compare_serving_query(store.primary, shadow, 'get', 'gpus', 'g', transaction=True, budget_s=5) == 'mismatch'


def test_an_intake_whose_lineage_the_mirror_omits_is_a_serving_mismatch(dual):
    """repair_lineage stays Firestore-only; the omission is an activation gate, not parity."""
    from database.jobstore.serving_parity import compare_serving_query

    store, shadow, pool = dual
    client = store.primary.client
    client.collection(f'{store.namespace}_intakes').document('i').set({'owner_key': 'owner', 'segment_ids': ['a']})
    store.refresh([('intakes', 'i')])
    assert store.drain(30)
    assert compare_serving_query(store.primary, shadow, 'get', 'intakes', 'i', transaction=True, budget_s=5) == 'match'
    client.collection(f'{store.namespace}_intakes').document('i').set(
        {'owner_key': 'owner', 'segment_ids': ['a'], 'repair_lineage': {'capture': 'synthetic'}}
    )
    store.refresh([('intakes', 'i')])
    assert store.drain(30)
    with pool.connection() as conn:
        assert 'repair_lineage' not in shadow.read_doc(conn, 'intakes', 'i')
    assert (
        compare_serving_query(store.primary, shadow, 'get', 'intakes', 'i', transaction=True, budget_s=5) == 'mismatch'
    )


def test_complete_census_includes_claims_and_holds_without_claiming_on_pg(dual, monkeypatch):
    from database.jobstore.backfill import backfill
    from database.jobstore.dual_store import MIRRORED_TABLES

    store, shadow, _ = dual
    monkeypatch.setattr(shadow, 'acquire_pull_claim', lambda *a: pytest.fail('shadow must never claim'))
    assert store.acquire_pull_claim('scheduler_00', 'synthetic-token', 10, 30)
    store.run(lambda tx: tx.put('merge_holds', 'owner', {'held': True}))
    assert store.drain(30)
    report = backfill(store, store.primary.client, sorted(MIRRORED_TABLES), apply=False)
    assert report['pull_claims']['match'] == report['merge_holds']['match'] == 1
    assert not any(row['missing'] or row['mismatch'] or row['postgres_only'] for row in report.values())


@pytest.mark.parametrize('missing', [True, False], ids=['missing', 'null'])
@pytest.mark.parametrize(
    'query,args,kwargs',
    [
        ('fresh_pending', ('owner', 2), {}),
        ('longest_ready_pending', ('owner',), {}),
        ('packing_candidates', ('owner',), {}),
        ('projection_successor', ('owner', None), {}),
        ('projection_page', (1,), {'after': (1.0, '')}),
        ('held_merge_owners', (1,), {'after': 'owner'}),
    ],
)
def test_null_missing_and_inclusive_cursor_cases(dual, missing, query, args, kwargs):
    from database.jobstore.serving_parity import compare_serving_query

    store, shadow, _ = dual
    _seed_queries(store)
    client = store.primary.client
    ref = client.collection(f'{store.namespace}_jobs').document('r')
    doc = ref.get().to_dict()
    if missing:
        doc.pop('ready_at')
    else:
        doc['ready_at'] = None
        doc['last_policy_hold'] = None
    ref.set(doc)
    ref = client.collection(f'{store.namespace}_results').document('a')
    doc = ref.get().to_dict()
    if missing:
        doc.pop('previous_segment_id')
    else:
        doc['previous_segment_id'] = None
    ref.set(doc)
    store.refresh([('jobs', 'r'), ('results', 'a')])
    assert store.drain(30)
    assert compare_serving_query(store.primary, shadow, query, *args, budget_s=5, **kwargs) == 'match'


def test_opt_in_observation_runs_actual_queries_and_preserves_primary_result(dual, monkeypatch):
    from database.jobstore.serving_parity import SERVING_PARITY_TOTAL

    store, _, _ = dual
    _seed_queries(store)
    metric = SERVING_PARITY_TOTAL.labels(query='due', outcome='match')
    before = metric._value.get()
    monkeypatch.setenv('JOBSTORE_SHADOW_QUERY_PARITY', 'on')
    assert store.due('retry', 10, 100) == ['b']
    assert store.drain(30)
    assert metric._value.get() == before + 1


def test_observing_record_pending_never_promotes_recovery_state(dual, monkeypatch):
    from database import batch_pipeline_store as primary_module
    from database.jobstore.serving_parity import compare_serving_query

    store, shadow, _ = dual
    monkeypatch.setattr(
        primary_module, 'promote_record_recoveries', lambda *a: pytest.fail('observer attempted a write')
    )
    assert compare_serving_query(store.primary, shadow, 'due', 'record_pending', 10, 2, budget_s=5) == 'match'


@pytest.mark.parametrize('document', [None, {}, {'revision': 1}])
def test_actual_get_existing_distinguishes_absent_empty_and_present(dual, document):
    from database.jobstore.serving_parity import compare_serving_query, query_value

    store, shadow, _ = dual
    # Seed the readers independently: the mirror intentionally omits malformed
    # empty documents. This proves read semantics, not empty-document mirroring.
    if document is not None:
        store.primary.client.collection(f'{store.namespace}_owners').document('existence').set(document)
        with shadow.pool.connection() as conn, conn.transaction():
            shadow.write_doc(conn, 'owners', 'existence', document)
    for source in (store.primary, shadow):
        assert (
            query_value(source, 'get_existing', ('owners', 'existence'), {}, transaction=True, budget_s=5) == document
        )
    assert (
        compare_serving_query(
            store.primary, shadow, 'get_existing', 'owners', 'existence', transaction=True, budget_s=5
        )
        == 'match'
    )
