"""Bridge polling keeps two independent owner checks without rendering an open target."""

from unittest.mock import Mock

import pytest

from database import firestore_read_metrics
from models.finalization_owner import python_owns_finalization
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreDocument,
)
from utils.sync import fsr_metadata


@pytest.fixture
def target(monkeypatch):
    from database import conversations
    from utils.sync import bridge

    store = StrictFirestore()
    row = {'id': 'live', 'status': 'in_progress', 'transcript_segments': [{'text': 'Synthetic'}], 'has_photos': False}
    store.rows[('users', 'u', 'conversations', 'live')] = row
    reads = []
    get = StrictFirestoreDocument.get

    def counted(ref, *args, **kwargs):
        reads.append(ref.path)
        return get(ref, *args, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', counted)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"backfill_task_reads":100}')
    monkeypatch.setenv('SYNC_OPERATION_SNAPSHOT_ENABLED', 'true')
    monkeypatch.setattr(conversations, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(conversations, 'db', store)
    return bridge, conversations, row, reads


@pytest.mark.parametrize(
    'fields,owned',
    [
        ({}, True),
        ({'finalization_owner_epoch': None}, False),
        ({'finalization_engine': 'go', 'finalization_owner_epoch': 4}, False),
        ({'finalization_engine': 'pending'}, False),
        ({'finalization_engine': 'python', 'finalization_owner_epoch': 4}, True),
        ({'finalization_engine': 'python', 'finalization_owner_epoch': True}, False),
    ],
)
def test_wait_header_preserves_exact_owner_presence(target, monkeypatch, fields, owned):
    _, db, row, reads = target
    row.update(fields, deleted=True)
    monkeypatch.setattr(db, 'get_conversation', Mock(side_effect=AssertionError('hydrated open target')))
    observed = fsr_metadata.read_bridge_target(db, 'u', 'live', wait_only=True)
    assert observed == {'status': 'in_progress', 'deleted': True, **fields}
    assert python_owns_finalization(observed) is owned
    assert len(reads) == 1


@pytest.mark.parametrize(
    'status,wait_only,extra',
    [
        ('completed', True, {}),
        ('completed', False, {}),
        ('processing', False, {}),
        ('in_progress', False, {'data_protection_level': 'enhanced'}),
        ('in_progress', True, {'transcript_segments': {'format': 'pointer'}}),
        ('in_progress', True, {'data_protection_level': 'unknown'}),
        ('in_progress', True, {'owner_uid': 'other'}),
        ('in_progress', True, {'id': 'other'}),
    ],
)
def test_content_and_projection_paths_hydrate_the_same_snapshot(target, monkeypatch, status, wait_only, extra):
    _, db, row, reads = target
    row.update(extra, status=status)
    hydrate = Mock(return_value=None)
    monkeypatch.setattr(db, 'get_conversation', hydrate)
    assert fsr_metadata.read_bridge_target(db, 'u', 'live', wait_only=wait_only) is None
    assert hydrate.call_args.kwargs['source_snapshot'].to_dict() == row
    assert hydrate.call_args.kwargs['firestore_client'] is db.db
    assert len(reads) == 1


@pytest.mark.parametrize('status', ['in_progress', 'processing'])
@pytest.mark.parametrize('switch', ['SYNC_OPERATION_SNAPSHOT_ENABLED', 'FIRESTORE_READ_LEVERS'])
def test_rollback_uses_the_ordinary_reader(target, monkeypatch, status, switch):
    _, db, row, reads = target
    row['status'] = status
    monkeypatch.setenv(switch, 'false' if switch == 'SYNC_OPERATION_SNAPSHOT_ENABLED' else '{"backfill_task_reads":0}')
    hydrate = Mock(return_value=row)
    monkeypatch.setattr(db, 'get_conversation', hydrate)
    assert fsr_metadata.read_bridge_target(db, 'u', 'live', wait_only=True) is row
    hydrate.assert_called_once_with('u', 'live')
    assert not reads


@pytest.mark.parametrize('change', ['open', 'processing', 'completed', 'deleted', 'foreign', 'missing'])
def test_resume_rechecks_after_overlap_and_keeps_the_original_clock(target, monkeypatch, change):
    bridge, db, row, reads = target
    source = {'id': 'wal', 'sync_bridge_pending': {'target_id': 'live', 'expires_at': 900}}
    monkeypatch.setattr(bridge, 'sync_finalize_target_recovery_enabled', lambda: True)
    monkeypatch.setattr(bridge.bridge_pending, 'current_time', lambda: 1000)
    monkeypatch.setattr(bridge.capture_deadline, 'finishing', lambda *_: True)  # Past the deadline, still live.
    monkeypatch.setattr(bridge, 'read_metadata', lambda *a, **kw: source)
    hydrate = db.get_conversation
    monkeypatch.setattr(
        db, 'get_conversation', lambda uid, cid, **kw: source if cid == 'wal' else hydrate(uid, cid, **kw)
    )
    monkeypatch.setattr(bridge, 'choose_live_overlap', Mock(side_effect=AssertionError('open target used as proof')))
    metrics = Mock()
    monkeypatch.setattr(firestore_read_metrics.FIRESTORE_DOCUMENT_READS, 'labels', metrics)
    finish = bridge.finish_sync_bridges

    def finishing(*args, **kwargs):
        result = finish(*args, **kwargs)
        if change == 'foreign':
            row.update(finalization_engine='go', finalization_owner_epoch=3)
        elif change == 'missing':
            db.db.rows.pop(('users', 'u', 'conversations', 'live'))
        elif change == 'deleted':
            row['deleted'] = True
        elif change != 'open':
            row['status'] = change
        return result

    monkeypatch.setattr(bridge, 'finish_sync_bridges', finishing)
    context = {}
    if change == 'foreign':
        with pytest.raises(bridge.processing_hold.ProcessingDeferred):
            bridge.resume_pending('u', 'wal', source, context)
    else:
        result = bridge.resume_pending('u', 'wal', source, context)
        if change in ('open', 'processing'):
            assert result == ('wal', None)
            assert context == {'defer_reason': 'pending_live_bridge', 'defer_until': 1600}
        else:
            assert result == ('wal', source)
            assert not context
    assert reads == [('users', 'u', 'conversations', 'live')] * 2
    assert [c.kwargs for c in metrics.call_args_list] == [
        {'site': 'unattributed', 'outcome': 'hit'},
        {'site': 'unattributed', 'outcome': 'miss' if change == 'missing' else 'hit'},
    ]
