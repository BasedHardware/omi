"""Uncertain/abandoned intake uploads cannot outlive cleanup or lose accepted audio."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from database.batch_pipeline_intake import admit
from database.batch_pipeline_staging import artifact_id, ORPHAN_GRACE, reap_one
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction, item
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.scheduler import owner_key

NOW = datetime(2026, 10, 15, tzinfo=timezone.utc)


def stage(store, *, kind='audio', deadline=None):
    work = replace(item('segment', owner='synthetic-owner'), privacy_generation=0, audio_uri='gs://synthetic/audio#1')
    key = artifact_id(work.segment_id, work.audio_uri)
    store.rows['artifacts', key] = {
        'segment_id': work.segment_id,
        'owner_id': work.owner_id,
        'privacy_generation': 0,
        'uri': work.audio_uri.split('#')[0],
        'kind': kind,
        'write_pending_until': deadline or NOW - ORPHAN_GRACE - timedelta(minutes=1),
    }
    return work, key


def test_abandoned_staging_becomes_durable_cleanup_obligation():
    store = MemoryStore()
    deadline = NOW - ORPHAN_GRACE
    _, key = stage(store, deadline=deadline)
    assert reap_one(store, key, NOW)
    assert store.rows['artifacts', key]['cleanup_after'] == NOW
    assert store.rows['artifacts', key]['late_erasure_pending_until'] == deadline
    assert not reap_one(store, key, NOW)


def test_accepted_audio_never_expires_because_the_queue_is_old():
    store = MemoryStore()
    work, key = stage(store)
    store.rows['jobs', work.segment_id] = {**work.__dict__, 'state': 'dead'}
    assert reap_one(store, key, NOW)
    assert 'cleanup_after' not in store.rows['artifacts', key]
    assert 'write_pending_until' not in store.rows['artifacts', key]
    assert store.rows['artifacts', key]['uri']  # D completion/deletion owns cleanup.


def test_recent_http_intake_and_live_compute_result_reservations_are_retained():
    store = MemoryStore()
    _, recent = stage(store, deadline=NOW - timedelta(minutes=2))
    assert not reap_one(store, recent, NOW)
    work, key = stage(store, kind='results')
    store.rows['jobs', work.segment_id] = {'state': 'leased', 'lease_until': NOW.timestamp() + 30}
    assert not reap_one(store, key, NOW)


def test_admission_and_reaping_serialize_on_the_staging_reservation(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '100')
    store = MemoryStore()
    work, key = stage(store)
    binding = ProjectionBinding(work.owner_id, 'bp_job', 'content', (work.segment_id,))
    assert reap_one(store, key, NOW)
    with pytest.raises(ValueError, match='reclaimed'):
        admit(store, [work], binding, NOW.timestamp(), namespace='batch_pipeline_test_staging', require_artifacts=True)
    assert ('jobs', work.segment_id) not in store.rows
    work, key = stage(store)
    assert (
        admit(store, [work], binding, NOW.timestamp(), namespace='batch_pipeline_test_staging', require_artifacts=True)[
            'outcome'
        ]
        == 'batch'
    )
    assert 'write_pending_until' not in store.rows['artifacts', key]
    assert not reap_one(store, key, NOW)


def test_unpinned_orphan_cleanup_has_unchanged_receipt_and_one_extra_read(monkeypatch):
    store = MemoryStore()
    work, key = stage(store)
    before = store.rows['artifacts', key].copy()
    deadline = before.pop('write_pending_until')
    reads = []
    get = MemoryTransaction.get

    def count(tx, table, key):
        reads.append((table, key))
        return get(tx, table, key)

    monkeypatch.setattr(MemoryTransaction, 'get', count)
    assert reap_one(store, key, NOW)
    assert store.rows['artifacts', key] == {**before, 'cleanup_after': NOW, 'late_erasure_pending_until': deadline}
    assert reads == [
        ('artifacts', key),
        ('jobs', work.segment_id),
        ('coalesce_sources', work.segment_id),
        ('owners', owner_key(work.owner_id)),
    ]


@pytest.mark.parametrize('ledger', [{'engine': 'go', 'job_id': 'bp_first'}, {'batch_go': {'digest': 'receipt'}}])
def test_go_handle_or_receipt_protects_orphan_after_handback(ledger):
    store = MemoryStore()
    work, key = stage(store)
    store.rows['artifacts', key]['go_content_id'] = 'content'
    store.rows['owners', owner_key(work.owner_id)] = {'batch_engine': 'python', 'batch_engine_epoch': 9}
    store.rows['content', f'{work.owner_id}/content'] = ledger
    assert not reap_one(store, key, NOW)
    assert 'cleanup_after' not in store.rows['artifacts', key]


def test_owner_pin_protects_audio_before_the_go_ledger_bind():
    store = MemoryStore()
    work, key = stage(store)
    store.rows['owners', owner_key(work.owner_id)] = {'batch_engine': 'to_go', 'batch_engine_epoch': 8}
    assert not reap_one(store, key, NOW)
    assert 'cleanup_after' not in store.rows['artifacts', key]


def test_a_cleaned_receipt_with_no_uri_is_retired_without_reading_its_job(monkeypatch):
    """SCA-7909: a cleaned `results` receipt kept its reservation and raised KeyError on every pass."""
    store = MemoryStore()
    deadline = NOW - ORPHAN_GRACE - timedelta(days=30)
    store.rows['artifacts', 'cleaned'] = {
        'segment_id': 'segment',
        'owner_id': 'synthetic-owner',
        'kind': 'results',
        'write_pending_until': deadline,
        'expires_at': NOW,
    }
    reads = []
    get = MemoryTransaction.get
    monkeypatch.setattr(MemoryTransaction, 'get', lambda tx, table, key: reads.append(table) or get(tx, table, key))
    assert reap_one(store, 'cleaned', NOW)
    assert reads == ['artifacts']
    assert store.rows['artifacts', 'cleaned'] == {
        'segment_id': 'segment',
        'owner_id': 'synthetic-owner',
        'kind': 'results',
        'late_erasure_pending_until': deadline,
        'expires_at': NOW,
    }


def _unsettled(store):
    """``unsettled`` with its cursor over a MemoryStore: (write_pending_until, id) order."""

    def unsettled(_client, _namespace, before, limit, after=None):
        due = sorted(
            (row['write_pending_until'], name)
            for (table, name), row in store.rows.items()
            if table == 'artifacts' and row.get('write_pending_until') and row['write_pending_until'] <= before
        )
        return [
            (name, due_at, store.rows['artifacts', name]['kind'])
            for due_at, name in due
            if after is None or (due_at, name) > tuple(after)
        ][:limit]

    return unsettled


def test_a_raising_row_and_a_page_of_staying_rows_never_stop_the_reaper(monkeypatch):
    from database import batch_pipeline_staging as staging

    store = MemoryStore()
    old = NOW - ORPHAN_GRACE - timedelta(days=30)
    # Raises inside reap_one (no segment_id), then 100 receipts the reaper must leave due.
    store.rows['artifacts', '000-poison'] = {
        'uri': 'gs://synthetic/poison',
        'kind': 'audio',
        'write_pending_until': old,
    }
    for n in range(100):
        store.rows['artifacts', f'001-erasure-{n:03}'] = {
            'segment_id': f'erasure-{n}',
            'uri': f'gs://synthetic/erasure-{n}',
            'kind': 'audio',
            'erasure_requested': True,
            'write_pending_until': old,
        }
    work, key = stage(store)

    monkeypatch.setattr(staging, '_due_page', _unsettled(store))
    store.client, store.namespace = object(), 'batch_pipeline_test'
    staging.REAP_SCAN.reset()
    assert staging.reap(store, NOW) == 1
    assert store.rows['artifacts', key]['cleanup_after'] == NOW
    assert 'write_pending_until' in store.rows['artifacts', '000-poison']


def test_a_page_of_go_custody_rows_never_holds_the_reapers_page(monkeypatch):
    """Go custody returns before the reservation is retired, so those rows stay due; the scan reads past them."""
    from database import batch_pipeline_staging as staging

    store = MemoryStore()
    old = NOW - ORPHAN_GRACE - timedelta(days=30)
    for n in range(staging.REAP_SCAN.page_size):
        owner = f'go-owner-{n:03}'
        store.rows['artifacts', f'000-go-{n:03}'] = {
            'segment_id': f'go-{n}',
            'owner_id': owner,
            'uri': f'gs://synthetic/go-{n}',
            'kind': 'audio',
            'write_pending_until': old,
        }
        store.rows['owners', owner_key(owner)] = {'batch_engine': 'go', 'batch_engine_epoch': 1}
    work, key = stage(store)
    monkeypatch.setattr(staging, '_due_page', _unsettled(store))
    store.client, store.namespace = object(), 'batch_pipeline_test'
    staging.REAP_SCAN.reset()
    assert staging.reap(store, NOW) == 1
    assert store.rows['artifacts', key]['cleanup_after'] == NOW
    assert all('write_pending_until' in store.rows['artifacts', f'000-go-{n:03}'] for n in range(100))


@pytest.mark.parametrize('enabled', [False, True])
def test_receipt_attempts_on_callback_replay_and_redelivery(enabled):
    from database import batch_pipeline_staging as staging
    from prometheus_client import REGISTRY

    def attempts():
        return tuple(
            REGISTRY.get_sample_value(f'omi_batch_pipeline_result_reservation_{metric}_total', {'stage': 'attach'})
            for metric in ('candidates', 'reads')
        )

    before = attempts()
    calls = []

    class Receipt:
        def get(self, table, key):
            calls.append((table, key))
            raise TimeoutError('read failed')

    def commit(tx):
        staging.retire_attached_result(tx, {}, 'segment', 'gs://bucket/result#1', enabled=enabled)
        return True

    def replay(callback):
        for _ in range(2):
            try:
                callback(Receipt())
            except TimeoutError:
                assert enabled
        return True

    for _ in range(2):
        staging.run_result_attach(replay, commit, 'gs://bucket/result#1', enabled=enabled)
    for uri in ('shadow:segment', 'invalid'):
        staging.retire_attached_result(MemoryTransaction({}), {}, 'segment', uri, enabled=False)
    assert len(calls) == (4 if enabled else 0)
    candidates, reads = before
    assert candidates is not None and reads is not None
    assert attempts() == (candidates + (0 if enabled else 4), reads + (4 if enabled else 0))


def test_worker_exports_all_reservation_stages():
    from prometheus_client import CollectorRegistry
    from database.batch_pipeline_staging import RESULT_RESERVATION_COLLECTORS

    registry = CollectorRegistry()
    for collector in RESULT_RESERVATION_COLLECTORS:
        registry.register(collector)
    for metric, stages in [('candidates', ('upload', 'recover', 'attach')), ('reads', ('bind', 'attach'))]:
        for stage in stages:
            name = f'omi_batch_pipeline_result_reservation_{metric}_total'
            assert registry.get_sample_value(name, {'stage': stage}) is not None
