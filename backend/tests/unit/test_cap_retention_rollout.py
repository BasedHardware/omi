"""Synthetic release, rollback, receipt and operator checks for settled sources."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi.responses import JSONResponse
from google.cloud import firestore
import pytest

from database import legal_holds, sync_cap_holds
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_cap_hold_batch_admission import _wav
from tests.unit.test_held_content_deletion import authority, artifacts, settled_source  # noqa: F401
from tests.unit.test_processing_backlog_reservation import UID, reservation, worker_reservation  # noqa: F401
from utils import processing_backlog_worker as worker
from utils.batch_pipeline import go_session, intake
from utils.support import held_uploads as support
from utils.sync import cap_hold_recovery as recovery, held_audio_summary


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv('CAP_HOLD_SOURCE_RETENTION_ENABLED', 'true')


async def test_reserved_release_continues_after_checkpoint_loss(worker_reservation, monkeypatch):
    recover = recovery.recover_selected
    h = worker_reservation()
    h.choice['cursor_audio'] = {'id': 'excluded', 'at': 20}
    h.source.update(
        state='retained',
        retain_audio=True,
        settled=True,
        cleanup_pending=False,
        retention_reason='retained_unknown',
        next_attempt_at=recovery.cap_hold.RETAINED_NEXT_ATTEMPT_AT,
    )
    monkeypatch.setenv('CAP_HOLD_SOURCE_RETENTION_ENABLED', 'false')

    async def resume(uid, snap):
        if snap.to_dict()['name'] == 'excluded':
            return await recover(uid, snap)
        return await h.provider(uid, snap)

    monkeypatch.setattr(recovery, 'recover_selected', resume)
    previous = h.choice['remaining']
    await worker.run(UID, continuation=True, max_items=1)
    assert not h.choice['reserved'] and h.choice['remaining'] == previous
    await worker.run(UID, continuation=True, max_items=1)
    assert h.provider.await_count == 1


@pytest.mark.parametrize('change', ['collapsed', 'foreign_keys', 'purged', 'valid'])
async def test_full_upload_requires_same_manifest(artifacts, settled_source, monkeypatch, tmp_path, change):
    row, paths, objects, _, snap = artifacts
    monkeypatch.setattr(recovery.cap_hold, 'metadata', lambda *a: dict(source='omi', timestamp=1000))
    monkeypatch.setattr(recovery.cap_hold, 'read_audio', lambda uid, row, path: _wav(path, 4))
    monkeypatch.setattr(
        recovery.cap_hold, 'recovery_directory', lambda uid: SimpleNamespace(name=str(tmp_path), cleanup=lambda: None)
    )
    keys = []

    async def send(**kwargs):
        for unit in kwargs['decode'](2):
            keys.append(go_session.chunk_key(b'synthetic', unit.wav, unit.capture_at))
        return JSONResponse(status_code=202, content={'job_id': go_session.upload_handle(sorted(keys))})

    monkeypatch.setattr(intake, 'accept_upload', send)
    row.update(state='held', lease_token='synthetic')
    monkeypatch.setattr(recovery, '_selected_lane', AsyncMock(return_value='sync'))
    monkeypatch.setattr(recovery.cap_hold, 'claim', lambda *a: dict(row))
    monkeypatch.setattr(recovery.cap_hold, 'checkpoint', lambda u, ref, t, update: row.update(update) or True)
    monkeypatch.setattr(recovery.cap_hold, 'release', lambda *a: None)
    monkeypatch.setattr(recovery.cap_hold_admission, 'enabled_for', lambda *args, **kw: True)
    monkeypatch.setattr(recovery, '_new_dispatch_allowed', lambda *a: True)
    monkeypatch.setattr(recovery, '_handoff_paced', AsyncMock(return_value=True))
    monkeypatch.setattr(recovery.cap_hold_reservations, 'reserve', lambda *args, **kw: None)
    assert await recovery.recover_selected('synthetic', snap)
    job = row['batch_job_id']
    assert len(keys) == 2 and row['whole_audio_job'] == job
    if change == 'collapsed':
        keys = [job[6:]]
        assert go_session.upload_handle(keys) == job
    elif change == 'foreign_keys':
        keys = ['1' * 64, '2' * 64]
    receipt = dict(
        job_id=job,
        projected=True,
        cancelled=False,
        seconds=3,
        remaining_audio_saved=True,
        purged_count=int(change == 'purged'),
        segments=len(keys),
        audio_parts=dict.fromkeys(keys, 'saved'),
    )
    monkeypatch.setattr(recovery.go_backfill, 'terminal_hold', lambda *_: receipt)
    monkeypatch.setattr(go_session, 'status', lambda *a, **kw: None)
    monkeypatch.setattr(recovery.cap_hold_reservations, 'settle_go', lambda *a: True)
    assert await recovery.finish_handoff('synthetic', snap) is (change == 'valid')
    assert objects == (set() if change == 'valid' else paths)


def test_support_explicit_completed_job_preserves_published_ledger(artifacts, settled_source, monkeypatch):
    row, paths, objects, _, snap = artifacts
    row.update(state='completed', text_coverage=True, finalized=True)
    uid = 'synthetic'
    key = ('users', uid, 'ledger', 'c')
    db = StrictFirestore(
        {
            key: dict(
                job_id='legacy',
                status='held',
                dispatch_protocol=sync_cap_holds.PROTOCOL,
                cap_hold_ids=[snap.id],
                pending_cap_hold_ids=[snap.id],
                result={'held_audio': True, 'total_segments': 1},
            )
        }
    )
    monkeypatch.setattr(sync_cap_holds, 'get_firestore_client', lambda: db)
    ref = db.collection('users').document(uid).collection('ledger').document('c')
    monkeypatch.setattr(sync_cap_holds, 'sync_content_reference', lambda *a: ref)
    monkeypatch.setattr(recovery.cap_hold, 'metadata', lambda *a: dict(content_id='c'))
    recovery._settle_and_erase(uid, snap, dict(row))
    original = dict(db.rows[key])
    assert original['status'] == 'completed' and objects == paths
    monkeypatch.setattr(support, '_resumable_ledger_row', lambda *args: db.rows[key])
    store = Mock()
    snap.exists = True
    store.client.collection.return_value.document.return_value.collection.return_value.document.return_value.get.return_value = (
        snap
    )
    monkeypatch.setattr(support, '_legacy_store', lambda: store)
    monkeypatch.setattr(support, 'held_uploads', lambda owner: dict(uploads=[], truncated=False))
    monkeypatch.setattr(support.sync_owner_cancel, 'enabled', lambda: True)
    monkeypatch.setattr(support, '_eraser', Mock())
    args = SimpleNamespace(uid=uid, job_ids=['legacy'], all_legacy=False, expected_count=1, approval_id='test')
    ctx = SimpleNamespace(apply=False)
    assert support.cancel(args, ctx, Mock())['would_cancel'][0]['retained_only']
    ctx.apply = True
    legal_holds.place_legal_hold(uid, issuer='admin')
    with pytest.raises(support.HeldUploadError):
        support.cancel(args, ctx, Mock())
    assert objects == paths
    legal_holds.place_legal_hold(uid, issuer='admin', active=False)
    result = support.cancel(args, ctx, Mock())['results'][0]
    assert result['outcome'] == 'already_processed' and result['erasure'] == 'complete'
    assert not objects and db.rows[key] == original


async def test_rollback_reader_refuses_stale_batch(artifacts, settled_source, monkeypatch):
    row, paths, objects, _, snap = artifacts
    row.update(state='batch_admitted', batch_job_id='bp_job')
    stale = dict(row)
    monkeypatch.setattr(recovery.cap_hold_admission, 'projected_result', lambda *a: dict(new_memories=['c']))
    monkeypatch.setattr(recovery.cap_hold_reservations, 'release_projected', lambda *a: None)
    assert not await recovery.finish_handoff('synthetic', snap)
    assert row['state'] == 'retained'
    monkeypatch.setenv('CAP_HOLD_SOURCE_RETENTION_ENABLED', 'false')
    monkeypatch.setattr(recovery, '_storage_disabled', lambda _: True)
    assert not await recovery.finish_handoff('synthetic', snap, stale)
    assert objects == paths


def test_stale_completion_cannot_rearm_cleanup(artifacts, settled_source, monkeypatch):
    row, paths, objects, _, snap = artifacts
    row.update(state='completed', finalized=True)
    stale = dict(row)
    monkeypatch.setattr(recovery.cap_hold, 'metadata', lambda *a: {})
    for _ in range(2):
        recovery._settle_and_erase('synthetic', snap, dict(stale))
    assert objects == paths and row['state'] == 'retained' and row['cleanup_pending'] is False
    with legal_holds.destructive_operation_gate('synthetic', kind=legal_holds.AUDIO_GATE_KIND):
        recovery._erase('synthetic', snap, row)
    assert not objects


async def test_twenty_newer_terminal_sources_do_not_hide_pending(artifacts, settled_source, monkeypatch):
    row, _, _, _, snap = artifacts
    row.update(state='completed', settled=True, cleanup_pending=True, listed_at=50, started_at=50, seconds=2)
    await recovery.finish_handoff('synthetic', snap)
    if row.get('listed_at') is firestore.DELETE_FIELD:
        row.pop('listed_at')
    docs = [dict(row) for _ in range(20)]
    docs.extend(
        [
            dict(state='held', listed_at=1, started_at=1, seconds=9),
            dict(state='retained', failed_reconciliation=True, listed_at=2, started_at=2, seconds=4),
        ]
    )

    class Query:
        def where(self, k, op, states):
            self.rows = [d for d in docs if d[k] in states]
            return self

        def order_by(self, k, direction):
            self.rows = sorted((d for d in self.rows if k in d), key=lambda d: d[k], reverse=True)
            return self

        def limit(self, n):
            self.rows = self.rows[:n]
            return self

        def stream(self):
            return [SimpleNamespace(id=str(d['listed_at']), to_dict=lambda d=d: d) for d in self.rows]

    monkeypatch.setattr(held_audio_summary, 'holds', lambda uid: Query())
    assert [r['seconds'] for r in held_audio_summary._load_rows('synthetic')] == [4, 9]


@pytest.mark.parametrize('value', [None, 'false', '', 'True', '1'])
async def test_reader_first_defaults_off(artifacts, settled_source, monkeypatch, caplog, value):
    row, _, objects, _, snap = artifacts
    key = 'CAP_HOLD_SOURCE_RETENTION_ENABLED'
    if value is None:
        monkeypatch.delenv(key)
    else:
        monkeypatch.setenv(key, value)
    row.update(state='completed', settled=True, cleanup_pending=True)
    assert await recovery.finish_handoff('synthetic', snap)
    assert not objects
    assert ('outcome=invalid_setting' in caplog.text) == (value not in (None, 'false'))


def test_optional_link_never_writes_unbounded_segments(artifacts, settled_source, monkeypatch):
    row, paths, objects, _, snap = artifacts
    job = 'bp_go_' + '1' * 64
    row.update(state='batch_admitted', batch_job_id=job)
    lookup = Mock(
        return_value=dict(
            job_id=job, status='completed', total_segments=1, result=dict(new_memories=['c'], total_segments=10**50)
        )
    )
    monkeypatch.setattr(go_session, 'status', lookup)
    recovery._erase_after_processing('synthetic', snap, row, {'segments': 1})
    assert 'retained_segments' not in row and objects == paths and row['state'] == 'retained'
    lookup.assert_called_once_with('synthetic', job, timeout=1)
