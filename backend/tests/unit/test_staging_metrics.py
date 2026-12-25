"""Synthetic staging observations. No Firestore, object storage or live exporter."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from prometheus_client import CollectorRegistry, REGISTRY
import pytest

from database import batch_pipeline_staging as staging, guarded_scan
from tests.unit.test_batch_pipeline_staging import NOW, stage, _unsettled
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from utils.batch_pipeline import retention


def sample(metric, **labels):
    return REGISTRY.get_sample_value(f'omi_batch_pipeline_staging_{metric}_total', labels)


@pytest.mark.parametrize('exists,abort,expected', [(False, False, 1), (True, False, 0), (False, True, 0)])
def test_only_acknowledged_winning_create(monkeypatch, exists, abort, expected):
    client = Mock()
    store = SimpleNamespace(client=client, namespace='test')
    ref = client.collection.return_value.document.return_value
    job = Mock()
    job.to_dict.return_value = {'owner_id': 'synthetic'}
    old = Mock(exists=exists)
    old.to_dict.return_value = {'write_pending_until': NOW}
    ref.get.side_effect = [job, Mock(exists=False), job, old]
    tx = client.transaction.return_value
    before = sample('reservations', kind='audio')

    def replay(callback):
        def run(transaction):
            callback(transaction)
            result = callback(transaction)
            assert sample('reservations', kind='audio') == before
            if abort:
                raise RuntimeError('commit failed')
            return result

        return run

    monkeypatch.setattr(retention.firestore, 'transactional', replay)
    monkeypatch.setattr(retention, 'assert_batch_write_allowed', Mock())
    monkeypatch.setattr(retention, 'mirror_refresh', Mock())
    args = (store, 'synthetic', 'segment', 'gs://synthetic/audio', 'audio', 0)
    if abort:
        with pytest.raises(RuntimeError, match='commit failed'):
            retention._register_batch_artifact(*args)
    else:
        assert retention._register_batch_artifact(*args) == staging.artifact_id(args[2], args[3])
    assert tx.create.call_count == 2 - int(exists)
    assert sample('reservations', kind='audio') == before + expected


@pytest.mark.parametrize(
    'reason',
    [
        'absent_deadline',
        'invalid_deadline',
        'future_deadline',
        'grace',
        'erasure',
        'accepted_source',
        'active_lease',
        'go_custody',
        'missing_uri',
        'matched',
        'orphan_scheduled',
        'error',
    ],
)
def test_final_visit(reason):
    store = MemoryStore()
    kind = 'result' if reason == 'active_lease' else 'audio'
    work, key = stage(store, kind=kind)
    row = store.rows['artifacts', key]
    if reason == 'absent_deadline':
        del row['write_pending_until']
    elif reason == 'invalid_deadline':
        row['write_pending_until'] = 'malformed'
    elif reason == 'future_deadline':
        row['write_pending_until'] = NOW + timedelta(minutes=1)
    elif reason == 'grace':
        row['write_pending_until'] = NOW
    elif reason == 'erasure':
        row['erasure_requested'] = True
    elif reason == 'accepted_source':
        store.rows['coalesce_sources', work.segment_id] = {'uri': row['uri']}
    elif reason == 'active_lease':
        store.rows['jobs', work.segment_id] = {'state': 'leased', 'lease_until': NOW.timestamp() + 1}
    elif reason == 'go_custody':
        row['owner_key'] = 'owner'
        store.rows['owners', 'owner'] = {'batch_engine': 'go', 'batch_engine_epoch': 1}
    elif reason == 'missing_uri':
        del row['uri']
    elif reason == 'matched':
        store.rows['jobs', work.segment_id] = {'audio_uri': work.audio_uri}
    elif reason == 'error':
        del row['segment_id']
    before = sample('visits', kind=kind, reason=reason)
    if reason == 'error':
        with pytest.raises(KeyError):
            staging.reap_one(store, key, NOW)
    else:
        assert staging.reap_one(store, key, NOW) is (reason in ('missing_uri', 'matched', 'orphan_scheduled'))
    assert sample('visits', kind=kind, reason=reason) == before + 1


@pytest.fixture
def scan(monkeypatch):
    store = MemoryStore()
    store.client, store.namespace = object(), 'test'
    monkeypatch.setattr(staging, '_due_page', _unsettled(store))
    monkeypatch.setattr(staging, 'REAP_SCAN', guarded_scan.GuardedScan('staging_reaper', page_size=2, max_pages=2))
    monkeypatch.delenv(guarded_scan.LEGACY_ENV, raising=False)
    return store


def test_replay_and_repeated_prefix(scan, monkeypatch):
    _, key = stage(scan)
    row = scan.rows.pop(('artifacts', key))
    for i in range(5):
        scan.rows['artifacts', str(i)] = dict(row, erasure_requested=i < 4)
    run = scan.run

    def replay(callback):
        callback(MemoryTransaction({}))
        return run(callback)

    monkeypatch.setattr(scan, 'run', replay)
    stayed = sample('visits', kind='audio', reason='erasure')
    absent = sample('visits', kind='audio', reason='absent_deadline')
    saturated = sample('passes', outcome='saturated')
    monkeypatch.setenv(guarded_scan.LEGACY_ENV, 'staging_reaper')
    for _ in range(2):
        assert staging.reap(scan, NOW) == 0
        assert staging.REAP_SCAN.cursor is None
    monkeypatch.delenv(guarded_scan.LEGACY_ENV)
    assert staging.reap(scan, NOW) == 0
    assert staging.REAP_SCAN.cursor == (row['write_pending_until'], '3')
    assert sample('passes', outcome='saturated') == saturated + 3
    assert sample('visits', kind='audio', reason='erasure') == stayed + 8
    assert sample('visits', kind='audio', reason='absent_deadline') == absent
    short = sample('passes', outcome='short')
    assert staging.reap(scan, NOW) == 1
    assert staging.REAP_SCAN.cursor is None
    assert staging.reap(scan, NOW, limit=5) == 0  # Four retained rows fill both pages.
    assert sample('passes', outcome='short') == short + 1


def test_short_page_interrupted_then_row_error(scan, monkeypatch):
    _, key = stage(scan)
    del scan.rows['artifacts', key]['segment_id']
    skipped = sample('skipped', kind='audio')
    errors = sample('visits', kind='audio', reason='error')
    deadline = sample('passes', outcome='deadline')
    short_error = sample('passes', outcome='short_with_row_error')
    monkeypatch.setattr(staging.REAP_SCAN, '_past_deadline', Mock(side_effect=[True, False]))
    assert staging.reap(scan, NOW) == 0
    assert sample('skipped', kind='audio') == skipped + 1
    assert sample('visits', kind='audio', reason='error') == errors
    assert sample('passes', outcome='deadline') == deadline + 1
    assert staging.reap(scan, NOW) == 0
    assert sample('passes', outcome='short_with_row_error') == short_error + 1
    assert sample('visits', kind='audio', reason='error') == errors + 1


def test_empty_exact_full_and_fetch_failure(scan, monkeypatch):
    short = sample('passes', outcome='short')
    saturated = sample('passes', outcome='saturated')
    errors = sample('passes', outcome='error')
    assert staging.reap(scan, NOW) == 0
    stage(scan)
    assert staging.reap(scan, NOW, limit=1) == 1
    monkeypatch.setattr(staging, '_due_page', Mock(side_effect=RuntimeError('fetch')))
    with pytest.raises(RuntimeError, match='fetch'):
        staging.reap(scan, NOW)
    assert sample('passes', outcome='short') == short + 1
    assert sample('passes', outcome='saturated') == saturated + 1
    assert sample('passes', outcome='error') == errors + 1


def test_export_failure_does_not_change_progress(scan, monkeypatch):
    stage(scan)
    for metric in (staging.STAGING_VISITS, staging.STAGING_PASSES, staging.STAGING_RESERVATIONS):
        monkeypatch.setattr(metric, 'labels', Mock(side_effect=RuntimeError))
    staging.observe_reservation('audio')
    assert staging.reap(scan, NOW) == 1


def test_private_export_and_absent_series():
    private = CollectorRegistry()
    metric = 'omi_batch_pipeline_staging_reservations_total'
    assert private.get_sample_value(metric, {'kind': 'audio'}) is None
    for collector in staging.RESULT_RESERVATION_COLLECTORS:
        private.register(collector)
    for kind in staging.RESERVATION_KINDS:
        assert private.get_sample_value(metric, {'kind': kind}) == sample('reservations', kind=kind)
    assert private.get_sample_value('omi_batch_pipeline_staging_passes_total', {'outcome': 'short'}) is None
    assert staging._kind_of({'kind': []}) == 'other'
    assert staging._pass_ending(SimpleNamespace(read=1, scanned=1, pages=1, complete=False), 2) == 'partial'


def test_query_retains_public_pairs_and_uses_existing_snapshot():
    scan = MemoryStore()
    scan.namespace = 'test'
    _, key = stage(scan)
    doc = Mock(id=key)
    doc.to_dict.return_value = {'kind': 'results', 'write_pending_until': NOW}
    scan.client = Mock()
    query = scan.client.collection.return_value.where.return_value.order_by.return_value
    query.limit.return_value.stream.return_value = [doc]
    assert staging.unsettled(scan.client, scan.namespace, NOW) == [(key, NOW)]
    doc.to_dict.assert_called_once_with()
    query.limit.return_value.stream.assert_called_once_with()


def test_failed_second_fetch_flushes_only_completed_visits(scan, monkeypatch):
    _, key = stage(scan)
    row = scan.rows['artifacts', key]
    row['erasure_requested'] = True
    fetch = Mock(side_effect=[[(key, row['write_pending_until'], 'results')], RuntimeError('second fetch')])
    monkeypatch.setattr(staging, '_due_page', fetch)
    before = sample('visits', kind='audio', reason='erasure')
    errors = sample('passes', outcome='error')
    with pytest.raises(RuntimeError, match='second fetch'):
        staging.reap(scan, NOW, limit=1)
    assert sample('passes', outcome='error') == errors + 1
    assert sample('visits', kind='audio', reason='erasure') == before + 1
    assert staging.REAP_SCAN.cursor == (row['write_pending_until'], key)


def test_vanished_row_uses_page_kind(scan, monkeypatch):
    monkeypatch.setattr(staging, '_due_page', Mock(return_value=[('gone', NOW, 'voice_evidence')]))
    before = sample('visits', kind='voice_evidence', reason='absent_deadline')
    assert staging.reap(scan, NOW) == 0
    assert sample('visits', kind='voice_evidence', reason='absent_deadline') == before + 1


def test_cursor_flags_on_the_existing_pass_log(scan, monkeypatch, caplog):
    caplog.set_level('INFO', logger=guarded_scan.__name__)
    _, key = stage(scan)
    row = scan.rows['artifacts', key]
    deadline = row['write_pending_until']
    monkeypatch.setenv(guarded_scan.LEGACY_ENV, 'staging_reaper')
    row['erasure_requested'] = True
    assert staging.reap(scan, NOW, limit=1) == 0
    monkeypatch.delenv(guarded_scan.LEGACY_ENV)
    scan.rows['artifacts', key]['erasure_requested'] = False
    assert staging.reap(scan, NOW, limit=1) == 1
    assert staging.REAP_SCAN.cursor == (deadline, key)
    assert staging.reap(scan, NOW) == 0
    assert staging.REAP_SCAN.cursor is None
    assert staging.reap(scan, NOW) == 0
    stage(scan)
    monkeypatch.setattr(staging.REAP_SCAN, '_past_deadline', Mock(return_value=True))
    assert staging.reap(scan, NOW) == 0
    monkeypatch.setattr(staging, '_due_page', Mock(side_effect=RuntimeError('fetch')))
    with pytest.raises(RuntimeError, match='fetch'):
        staging.reap(scan, NOW)

    passes = [line for line in caplog.messages if 'event=scan_loop_pass loop=staging_reaper' in line]
    flags = {'start_head=1', 'start_resume=1', 'advanced=1', 'unchanged=1', 'wrapped=1'}
    assert [flags.intersection(line.split()) for line in passes] == [
        {'start_head=1', 'unchanged=1'},  # Legacy
        {'start_head=1', 'advanced=1'},
        {'start_resume=1', 'wrapped=1'},
        {'start_head=1', 'wrapped=1'},
        {'start_head=1', 'unchanged=1'},  # Deadline
        {'start_head=1', 'unchanged=1'},  # Fetch failure
    ]
    assert all(key not in line for line in passes)
