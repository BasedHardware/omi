"""A5: batch privacy erasure reaches the Postgres copy synchronously, not through the best-effort mirror.

The primary is the simulator store; the shadow is a real ``PostgresStore`` (local Postgres, or the staging
database via OMI_TEST_POSTGRES_IAM). Each case first lets the mirror copy an owner's rows, then removes them
from the primary *without* a mirror refresh (the dropped-refresh case a full queue or the 200 ms budget can
cause), and requires ``purge_owner_now`` to leave Postgres holding exactly the primary's state.
"""

from __future__ import annotations

import uuid

import pytest

from config.batch_pipeline import scheduler_control_key
from database.batch_pipeline_privacy import privacy_owner_key
from testing.pipeline_sim.store import CustomerData, SimStore
from testing.store_fixtures import BackendUnavailable, postgres_connect, required_backends

pytestmark = pytest.mark.integration


@pytest.fixture
def stores():
    from database.jobstore.connection import Pool
    from database.jobstore.dual_store import DualStore
    from database.jobstore.postgres_store import PostgresStore

    try:
        connect = postgres_connect()
    except BackendUnavailable as exc:
        if 'postgres' in required_backends():
            pytest.fail(f'required postgres backend unavailable: {exc}')
        pytest.skip(str(exc))
    namespace = f'batch_pipeline_test_{uuid.uuid4().hex[:12]}'
    customer = CustomerData()
    primary = SimStore(customer, namespace=namespace)
    pool = Pool('', connect=connect)
    erasure_pool = Pool('', size=1, connect=connect)
    shadow = PostgresStore(namespace, pool=pool, customer_client=customer.client, harness_customer_tables=True)
    dual = DualStore(primary, shadow, inline=True, erasure_pool=erasure_pool)
    yield customer, primary, shadow, dual
    shadow.purge_namespace()
    pool.close()
    erasure_pool.close()


def _owner_rows(uid: str, segment: str) -> list[tuple[str, str, dict]]:
    key = privacy_owner_key(uid)
    job = {'segment_id': segment, 'owner_id': uid, 'owner_key': key, 'priority': 1, 'state': 'committed'}
    return [
        ('jobs', segment, job),
        ('results', segment, {'segment_id': segment, 'owner_key': key, 'projection_state': 'completed'}),
        ('owners', key, {'revision': 1, 'projection_watermark': segment}),
        ('queues', f'1_{key}', {'head': '', 'tail': ''}),
        ('intakes', f'in-{segment}', {'owner_key': key, 'segment_ids': [segment]}),
        ('artifacts', f'ar-{segment}', {'owner_id': uid, 'segment_id': segment}),
    ]


def _write(dual, rows) -> None:
    def body(tx):
        for table, key, doc in rows:
            tx.put(table, key, doc)

    dual.run(body)


def _postgres(shadow, table: str, key: str) -> dict:
    with shadow.pool.connection() as conn:
        return shadow.read_doc(conn, table, key)


def test_account_purge_erases_rows_the_mirror_never_heard_about(stores):
    customer, primary, shadow, dual = stores
    gone, kept = 'synthetic-gone', 'synthetic-kept'
    for uid in (gone, kept):
        customer.add_user(uid)
    rows, others = _owner_rows(gone, 'g1') + _owner_rows(gone, 'g2'), _owner_rows(kept, 'k1')
    _write(dual, rows + others)
    assert all(_postgres(shadow, table, key) for table, key, _ in rows)

    for table, key, _ in rows:  # the primary's purge, with every mirror refresh dropped
        primary.delete(table, key)

    reconciled = dual.purge_owner_now(gone)
    assert reconciled >= len({(table, key) for table, key, _ in rows})
    assert not any(_postgres(shadow, table, key) for table, key, _ in rows)
    assert all(_postgres(shadow, table, key) == primary.get(table, key) != {} for table, key, _ in others)


def test_conversation_purge_leaves_postgres_equal_to_the_erased_primary(stores):
    customer, primary, shadow, dual = stores
    uid = 'synthetic-conversation'
    customer.add_user(uid)
    rows = _owner_rows(uid, 'c1')
    _write(dual, rows)
    erased = {'segment_id': 'c1', 'owner_key': privacy_owner_key(uid), 'projection_state': 'erased'}
    primary.apply(('results', 'c1'), erased)  # a conversation purge keeps an erased result for ordering
    primary.delete('artifacts', 'ar-c1')

    dual.purge_owner_now(uid)
    assert _postgres(shadow, 'results', 'c1') == erased
    assert _postgres(shadow, 'artifacts', 'ar-c1') == {}
    assert _postgres(shadow, 'jobs', 'c1') == primary.get('jobs', 'c1')


def test_shard_control_is_reconciled_with_the_owner(stores):
    customer, primary, shadow, dual = stores
    uid = 'synthetic-shard'
    customer.add_user(uid)
    shard = scheduler_control_key(privacy_owner_key(uid))
    _write(dual, [('control', shard, {'rings': {'1': [f'1_{privacy_owner_key(uid)}']}, 'p1_active': True})])
    primary.apply(('control', shard), {'rings': {'1': []}, 'p1_active': False})  # fairness purge, refresh dropped

    dual.purge_owner_now(uid)
    assert _postgres(shadow, 'control', shard) == {'rings': {'1': []}, 'p1_active': False}


def test_shared_gpu_reservation_is_followed_through_the_owners_job(stores):
    customer, primary, shadow, dual = stores
    uid = 'synthetic-gpu'
    customer.add_user(uid)
    rows = _owner_rows(uid, 'gp1')
    rows[0][2]['shared_gpu_key'] = 'gpu-a'
    rows.append(('gpus', 'gpu-a', {'token': 't1', 'segment_id': 'gp1', 'lease_until': 99.0}))
    _write(dual, rows)
    primary.delete('jobs', 'gp1')
    with shadow.pool.connection() as conn:
        shadow.delete_doc(conn, 'jobs', 'gp1')  # the job's own refresh landed: nothing links the GPU row any more
    primary.apply(('gpus', 'gpu-a'), {'token': '', 'lease_until': 0.0, 'released_token': 't1'})  # refresh dropped

    dual.purge_owner_now(uid)
    assert _postgres(shadow, 'gpus', 'gpu-a') == {'token': '', 'lease_until': 0.0, 'released_token': 't1'}


@pytest.mark.parametrize('released', [False, True])
def test_the_copy_never_holds_a_gpu_reservations_segment(stores, released):
    """Purge leaves the reservation in the primary, and both the lease and its release keep the segment id."""
    customer, primary, shadow, dual = stores
    uid = 'synthetic-gpu-id'
    customer.add_user(uid)
    rows = _owner_rows(uid, 'gp2')
    rows[0][2]['shared_gpu_key'] = 'gpu-b'
    lease = {'token': 't2', 'segment_id': 'gp2', 'lease_until': 99.0}
    _write(dual, [*rows, ('gpus', 'gpu-b', lease)])
    assert _postgres(shadow, 'gpus', 'gpu-b') == {'token': 't2', 'lease_until': 99.0}  # the ordinary mirror path
    for table, name, _ in rows:
        primary.delete(table, name)
    if released:  # the release commits in the primary and its mirror copy is dropped
        primary.apply(('gpus', 'gpu-b'), {**lease, 'token': '', 'lease_until': 0.0, 'released_token': 't2'})

    dual.purge_owner_now(uid)
    copy = _postgres(shadow, 'gpus', 'gpu-b')
    assert copy and 'segment_id' not in copy
    assert primary.run(lambda tx: tx.get('gpus', 'gpu-b'))['segment_id'] == 'gp2'  # the primary keeps it, by design
    from database.jobstore.dual_store import compare

    assert compare(primary.run(lambda tx: tx.get('gpus', 'gpu-b')), copy, 'gpus').value == 'match'


def test_purge_waits_for_a_mirror_copy_that_read_the_pre_purge_primary(stores):
    """A copy that read the primary before the purge but has not committed must not survive the purge."""
    import threading
    import time

    customer, primary, shadow, dual = stores
    uid = 'synthetic-race'
    customer.add_user(uid)
    _write(dual, _owner_rows(uid, 'r1'))
    late = {**primary.get('jobs', 'r1')}
    primary.delete('jobs', 'r1')
    with shadow.pool.connection() as conn:
        shadow.delete_doc(conn, 'jobs', 'r1')  # Postgres has not seen the job yet: only the slow copy will add it
    read, release, purged = threading.Event(), threading.Event(), threading.Event()

    def slow_reader(_primary, keys):
        read.set()
        assert release.wait(10)
        return {address: late for address in keys}  # the pre-purge state it read

    def mirror():
        with shadow.pool.connection() as conn:
            with conn.transaction():
                dual.copy_current(conn, [('jobs', 'r1')], reader=slow_reader)

    def purge():
        dual.purge_owner_now(uid)
        purged.set()

    copier = threading.Thread(target=mirror)
    copier.start()
    assert read.wait(10)
    purger = threading.Thread(target=purge)
    purger.start()
    time.sleep(0.5)
    assert not purged.is_set(), 'the purge scan must wait for the in-flight copy'
    release.set()
    copier.join(10)
    purger.join(30)
    assert purged.is_set()
    assert _postgres(shadow, 'jobs', 'r1') == {}


def test_second_scan_erases_a_copy_from_a_worker_without_the_barrier(stores, monkeypatch):
    """Rolling deploy: an older mirror worker (no barrier) commits a pre-purge copy after the first scan."""
    from database.jobstore import dual_store

    customer, primary, shadow, dual = stores
    uid = 'synthetic-rollout'
    customer.add_user(uid)
    _write(dual, _owner_rows(uid, 'o1'))
    late = {**primary.get('jobs', 'o1')}
    primary.delete('jobs', 'o1')
    with shadow.pool.connection() as conn:
        shadow.delete_doc(conn, 'jobs', 'o1')

    def old_worker_commits(_seconds):
        with shadow.pool.connection() as conn:
            with conn.transaction():
                shadow.write_doc(conn, 'jobs', 'o1', late)  # no barrier, no primary re-read

    monkeypatch.setattr(dual_store.time, 'sleep', old_worker_commits)
    dual.purge_owner_now(uid)
    assert _postgres(shadow, 'jobs', 'o1') == {}


def test_a_failed_reconcile_raises_so_the_deletion_retries(stores, monkeypatch):
    customer, primary, shadow, dual = stores
    uid = 'synthetic-failure'
    customer.add_user(uid)
    _write(dual, _owner_rows(uid, 'f1'))

    def fail(*args, **kwargs):
        raise RuntimeError('postgres unavailable')

    monkeypatch.setattr(dual, 'copy_current', fail)
    with pytest.raises(RuntimeError):
        dual.purge_owner_now(uid)


@pytest.mark.parametrize('cached', [False, True])
def test_cold_copy_erasure_ignores_mode_admission_and_write_switch(stores, monkeypatch, cached):
    from database import batch_pipeline_shadow_hook as hook
    from database.jobstore import dual_store

    customer, primary, shadow, dual = stores
    uid = 'synthetic-cold'
    customer.add_user(uid)
    key = privacy_owner_key(uid)
    rows = _owner_rows(uid, 'cold') + [
        ('merge_holds', key, {'held': True}),
        ('pull_claims', scheduler_control_key(key), {'token': 'old', 'expires_at': 20}),
        # Keyed by owner like merge_holds; erasure must not depend on the document naming its owner.
        ('allowance_holds', key, {'active': True, 'check_at': 1.0}),
    ]
    _write(dual, rows)
    for table, name, _ in rows:
        primary.delete(table, name)
    monkeypatch.setenv('BATCH_JOBSTORE_MODE', 'firestore')
    monkeypatch.setenv('JOBSTORE_SHADOW_WRITES', 'off')
    monkeypatch.delenv('JOBSTORE_SHADOW_NAMESPACES', raising=False)
    monkeypatch.setattr(dual_store, '_SHADOWED', {dual.namespace: dual} if cached else {})
    if not cached:
        monkeypatch.setenv('JOBSTORE_PG_HOST', 'synthetic-target-not-dialed')
        # Restart path: only the configured cold-copy target remains; no active mirror.
        from database.jobstore.connection import Pool
        from database.jobstore.postgres_store import PostgresStore

        cold_pool = Pool('', connect=postgres_connect())
        cold = PostgresStore(dual.namespace, pool=cold_pool, customer_client=None)
        monkeypatch.setattr(
            dual_store,
            '_configured_copy',
            lambda _primary: dual_store.DualStore(primary, cold, erasure_pool=dual.erasure_pool),
        )
    assert hook.purge_owner(dual.namespace, uid) >= len(rows)
    # Erasure commits through its reserved session, visible through the normal pool.
    assert not any(_postgres(shadow, table, name) for table, name, _ in rows)
    if not cached:
        cold_pool.close()


@pytest.mark.parametrize('resume_previous_reader', [False, True])
def test_bounded_shadow_pages_resume_and_preserve_unrelated_rows(stores, resume_previous_reader, monkeypatch):
    from database import rpc_deadline
    from database.jobstore import dual_store

    customer, primary, shadow, dual = stores
    gone, kept = 'synthetic-page-target', 'synthetic-page-retained'
    for uid in (gone, kept):
        customer.add_user(uid)
    gone_key, kept_key = privacy_owner_key(gone), privacy_owner_key(kept)
    stale = [('jobs', f'j{i:03}', {'owner_key': gone_key, 'owner_id': gone}) for i in range(80)]
    retained = [('jobs', f'a{i:03}', {'owner_key': kept_key, 'owner_id': kept}) for i in range(130)]
    fixture = retained + stale
    for offset in range(0, len(fixture), 16):
        _write(dual, fixture[offset : offset + 16])
    before = {key: _postgres(shadow, table, key) for table, key, _ in retained}
    assert all(before.values())
    for table, key, _ in stale:
        primary.delete(table, key)
    monkeypatch.setattr(dual_store, 'PURGE_SETTLE_S', 0)

    def page(after):
        with rpc_deadline.rpc_deadline(rpc_deadline.now() + 4):
            next_keyset, reconciled = dual.reconcile_owner_page(gone, after)
        assert 0 <= reconciled <= 32
        return next_keyset

    after = None
    passes_to_model = 1 if resume_previous_reader else 2
    for pass_number in range(passes_to_model):
        for _ in range(20):
            after = page(after)
            if after is None:
                break
            if resume_previous_reader and after[0] == 'jobs' and after[2].startswith('j'):
                break  # previous reader ignores the candidate's keyset and runs both passes
        else:
            pytest.fail('shadow pass did not converge')
        if not resume_previous_reader and pass_number == 0:
            with shadow.pool.connection() as conn:
                shadow.write_doc(conn, *stale[0])  # pre-barrier writer reaches the mirror before pass two
    if resume_previous_reader:
        dual.purge_owner_now(gone)
    assert not any(_postgres(shadow, table, key) for table, key, _ in stale)
    assert {key: _postgres(shadow, table, key) for table, key, _ in retained} == before
