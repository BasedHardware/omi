"""A pending first file must not keep the next file out of recording admission."""

import time
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from database import record_custody_append
from routers import sync
from tests.unit.test_sync_poll_limit import poll_client, poll_lua, poll_redis  # noqa: F401
from tests.unit.test_wal_retry_precheck import URL, expired_wal, multipart_sync  # noqa: F401
from utils.batch_pipeline import live_upload as live


@pytest.mark.parametrize('outcome', ['covered', 'deleted', 'still_waiting'])
def test_next_file_reaches_current_recording_state(poll_client, expired_wal, monkeypatch, outcome):
    wal = expired_wal
    rows = wal.rows
    cid = 'target'
    sid = 'recording'
    owner = ('users', 'owner')
    path = (*owner, 'conversations', cid)
    job = ('batch_pipeline_dev_jobs', wal.segment)
    intake = ('batch_pipeline_dev_intakes', 'bp_' + wal.record)
    ledger = (*owner, 'sync_content_ledger_dev', wal.record)
    now = int(time.time())
    rows[job]['capture_at'] = now - 100
    # These fixtures represent the single job and proof arriving after the first upload.
    pending = {key: rows.pop(key) for key in (job, intake, ledger)}
    rows[path].update(
        status='in_progress',
        created_at=datetime.now(timezone.utc) - timedelta(minutes=2),
        server_batch_only=True,
        record_audio_closed=False,
        external_data={'recording_session_id': sid},
    )
    rows[(*owner, 'recording_sessions', sid)] = dict(uid='owner', conversation_id=cid, recording_session_id=sid)
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_RECOVERY_PERCENT', '0')
    monkeypatch.setattr(live, 'gap_fill_enabled', lambda _: False)
    monkeypatch.setattr(record_custody_append, 'get_firestore_client', lambda: wal.firestore)
    store = live.FirestoreStore('batch_pipeline_dev')
    monkeypatch.setattr(store, 'run_read_only', store.run)
    monkeypatch.setattr(live.record_wal_handoff.receipts, 'get_data_plane_firestore_client', lambda: wal.firestore)
    monkeypatch.setattr(live, '_covered', Mock(return_value=True))
    monkeypatch.setattr(sync, 'memoized_record_wait', live.memoized_record_wait)
    memo = {}
    monkeypatch.setattr(live, 'time', lambda: now + second)
    monkeypatch.setattr(live, 'remember_record_wait', lambda u, c, r: memo.update({(u, c): (second + 30, r)}))

    def lookup(uid, conversation):
        expires, reason = memo.get((uid, conversation), (0, None))
        return reason if second < expires else None

    monkeypatch.setattr(live, 'cached_record_wait', lookup)

    def send(first=False):
        stamp = now - (100 if first else 80)
        args = dict(recording_session_id=sid, audio_start_seconds=stamp, audio_end_seconds=stamp + 1)
        if not first:
            args['conversation_id'] = cid
        part = (f'audio_omimobilebatch001_opus_16000_1_fs160_{stamp}.bin', b'\0\0\0\1' + (b'a' if first else b'b'))
        return poll_client.post(URL, params=args, headers=wal.headers, files=[('files', part)])

    second = 0
    response = send(first=True)
    assert response.status_code == 503, response.text
    assert response.json()['code'] == 'record_capture_pending'
    assert sync.archive_mobile_batch_raw_files.call_count == 1
    second = 5
    if outcome == 'covered':
        rows.update(pending)
    elif outcome == 'deleted':
        rows[path]['deleted'] = True
        rows[(*owner, 'deleted_conversations', cid)] = {'deleted': True}
    for second in (9, 19, 31):
        result = send()
        if outcome == 'covered':
            assert result.status_code == 202, result.text
            assert result.json()['job_id'] == 'bp_' + wal.record
        elif outcome == 'deleted':
            assert rows[path]['deleted'] is True
            assert result.status_code == 503, result.text
            assert rows[(*owner, 'deleted_conversations', cid)]['deleted']
            assert ledger not in rows and intake not in rows
        else:
            assert result.status_code == 503, result.text
        assert [k for k in rows if k[0].endswith('_jobs')] == ([job] if outcome == 'covered' else [])
    assert sync.archive_mobile_batch_raw_files.call_count == (1 if outcome == 'deleted' else 4)
    assert not memo
