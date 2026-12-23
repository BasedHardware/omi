"""An expired upload may wait for its own job, never claim a different one."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from database import record_custody_append
from database.batch_engine_pin import EnginePin
from database.batch_pipeline_store import FirestoreStore
from routers import sync
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_sync_poll_limit import poll_client, poll_lua, poll_redis  # noqa: F401
from tests.unit.test_wal_retry_precheck import multipart_sync  # noqa: F401
from tests.unit.test_record_wal_handoff import CID, ROW_PATH, UID, world  # noqa: F401
from utils.batch_pipeline import live_upload as live
from utils.batch_pipeline import record_gap_fill, record_lease_append, retry_partial_upload

from utils.sync import capture_manifest, fsr_metadata, provenance

HEADER = 'X-Omi-Record-Retry'
NOW = datetime.now(timezone.utc)
SESSION = 'fixture-session'


@pytest.fixture
def stalled(world, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true')
    monkeypatch.setattr(live, 'gap_fill_enabled', lambda _: False)
    monkeypatch.setattr(live, 'remember_record_wait', lambda *_: None)
    monkeypatch.setattr(live, 'time', lambda: NOW.timestamp())
    world.client.rows[ROW_PATH] = {
        **world.client.rows[ROW_PATH],
        'created_at': NOW - timedelta(hours=4),
        'status': 'in_progress',
        'server_batch_only': True,
        'server_batch_audio_received': False,
        'record_audio_closed': False,
        'external_data': {'recording_session_id': SESSION},
    }
    world.client.rows[('users', UID, 'recording_sessions', SESSION)] = {
        'uid': UID,
        'conversation_id': CID,
        'recording_session_id': SESSION,
        'lifecycle_phase': 'in_progress',
    }
    return world


@pytest.mark.parametrize('age', [3600, 7200, 86400, 28 * 86400])
async def test_jobless_upload_stays_retryable_without_receipt_or_new_owner(stalled, age):
    archive = AsyncMock()
    for seconds in (3599, age, age):
        result = await stalled.upload(
            audio_end_seconds=NOW.timestamp() - seconds, recording_session_id=SESSION, before_coverage=archive
        )
        assert result.status_code == 503
        body = json.loads(result.body)
        assert body['code'] == 'record_capture_pending'
        if seconds >= 3600:
            assert result.headers[HEADER] == 'missing-jobs-v1'
            assert body['retry_after_seconds'] >= 900
            assert parsedate_to_datetime(result.headers['Retry-After']) > NOW + timedelta(minutes=14)
        assert not stalled.rows('jobs') and not stalled.rows('wal_handoffs') and not stalled.rows('content')
        assert not stalled.client.rows[ROW_PATH]['record_audio_closed']
    assert archive.await_count == 3


@pytest.mark.parametrize(
    'patch',
    [
        {'source': 'phone'},
        {'client_device_id': 'other'},
        {'private_cloud_sync_enabled': False},
        {'is_locked': True},
        {'deferred': True},
        {'discarded': True},
        {'deleted': True},
        {'uses_custom_stt': True},
        {'sync_merged_into': 'target'},
        {'external_data': {'recording_session_id': 'other'}},
        {'created_at': NOW - timedelta(days=29)},
        {'created_at': None},
        {'created_at': NOW + timedelta(seconds=1)},
    ],
)
async def test_expired_mismatch_does_not_gain_job_retry(stalled, patch):
    stalled.client.rows[ROW_PATH].update(patch)
    result = await stalled.upload(audio_end_seconds=NOW.timestamp() - 3600, recording_session_id=SESSION)
    assert result.status_code == 409 and HEADER not in result.headers
    assert not stalled.rows('jobs') and not stalled.rows('wal_handoffs')


@pytest.mark.parametrize('session', [None, 'unbound'])
async def test_expired_request_requires_bound_session(stalled, session):
    result = await stalled.upload(audio_end_seconds=NOW.timestamp() - 3600, recording_session_id=session)
    assert result.status_code == 409 and HEADER not in result.headers


@pytest.fixture
def pinned(stalled, monkeypatch):
    """A Go-pinned account whose recording has no Go fence. Partial retry and gap fill are on; no writer may run."""
    monkeypatch.setattr(stalled.store, 'run_read_only', stalled.store.run)
    monkeypatch.setattr(live, 'gap_fill_enabled', lambda _: True)
    monkeypatch.setattr(live, 'retry_partial_selected', lambda _: True)
    writers = {
        (retry_partial_upload, 'attempt'): AsyncMock(),
        (record_gap_fill, 'run_gap_fill'): AsyncMock(),
        (record_lease_append, 'retain_upload'): AsyncMock(),
        (record_lease_append, 'rearm_partial'): AsyncMock(),
        (live.record_wal_handoff, 'handoff'): AsyncMock(),
    }
    for (module, name), writer in writers.items():
        monkeypatch.setattr(module, name, writer)

    async def upload(engine='go', seconds=3600):
        before = deepcopy(stalled.client.rows)
        result = await stalled.upload(
            audio_end_seconds=NOW.timestamp() - seconds,
            recording_session_id=SESSION,
            before_coverage=AsyncMock(),
            replay_pin=EnginePin(engine, 1),
        )
        assert stalled.client.rows == before and not stalled.bucket.rows
        assert not any(tx.sets for tx in stalled.client.transactions)
        for writer in writers.values():
            writer.assert_not_awaited()
        return result

    return SimpleNamespace(upload=upload, client=stalled.client, partial=writers[retry_partial_upload, 'attempt'])


@pytest.mark.parametrize('engine', ['go', 'to_python'])
@pytest.mark.parametrize('age', [3600, 86400, 28 * 86400])
async def test_pinned_owner_waits_for_open_recording_without_writing(pinned, engine, age):
    for _ in range(2):
        result = await pinned.upload(engine, age)
        assert result.status_code == 503
        assert json.loads(result.body)['code'] == 'record_capture_pending'
        assert result.headers[HEADER] == 'missing-jobs-v1'


@pytest.mark.parametrize(
    'closed',
    [
        {'status': 'completed'},
        {'status': 'processing'},
        {'record_audio_closed': True},
        {'server_batch_audio_closed': True},
        {'finalization_job_id': 'job'},
        {'created_at': NOW - timedelta(days=29)},
        # A finished partial waits only for the writer that a pinned owner never runs.
        {
            'status': 'completed',
            'finished_at': NOW,
            'record_upload_revision': 1,
            'record_retry_partial': {'version': 1, 'proof_sha256': 'c' * 64},
            'record_audio_partial': {
                'version': 1,
                'reason': 'tail_lagging',
                'upload_revision': 1,
                'finished_at': NOW,
            },
        },
    ],
)
async def test_pinned_wait_ends_when_the_recording_closes_without_jobs(pinned, closed):
    assert (await pinned.upload()).status_code == 503
    pinned.client.rows[ROW_PATH].update(closed)
    result = await pinned.upload()
    assert result.status_code == 409 and HEADER not in result.headers
    assert json.loads(result.body) == {
        'code': 'record_capture_conflict',
        'detail': 'Retain local audio',
        'retryable': False,
    }


async def test_python_owner_still_reaches_the_selected_partial_writer(stalled, pinned, monkeypatch):
    monkeypatch.setattr(live, 'gap_fill_enabled', lambda _: False)
    result = await stalled.upload(
        audio_end_seconds=NOW.timestamp() - 3600, recording_session_id=SESSION, before_coverage=AsyncMock()
    )
    assert result.status_code == 503 and result.headers[HEADER] == 'missing-jobs-v1'
    pinned.partial.assert_awaited_once()


CONTENT, SEGMENT = live.record_identity(UID, CID)


@pytest.fixture
def finished(stalled, monkeypatch):
    """Production's refused shape: the recording completed, its job waits, and no intake names the job yet."""
    monkeypatch.setattr(stalled.store, 'run_read_only', stalled.store.run)
    rows = stalled.client.rows
    rows[ROW_PATH].update(status='completed', finalization_job_id='job', finished_at=NOW - timedelta(hours=3))
    job_key = next((key for key in rows if key[-1] == SEGMENT), (f'{stalled.store.namespace}_jobs', SEGMENT))
    rows[job_key] = {
        'state': 'record_pending',
        'segment_id': SEGMENT,
        'owner_id': UID,
        'conversation_id': CID,
        'record_content_id': CONTENT,
    }

    async def upload(session=SESSION, **kwargs):
        before = deepcopy(rows)
        result = await stalled.upload(audio_end_seconds=NOW.timestamp() - 7200, recording_session_id=session, **kwargs)
        assert rows == before and not stalled.bucket.rows
        assert not any(tx.sets for tx in stalled.client.transactions)
        return result

    return SimpleNamespace(upload=upload, rows=rows, job=rows[job_key], job_key=job_key, store=stalled.store)


def waits(result, branch=None):
    body = json.loads(result.body)
    assert (result.status_code, body['code']) == (503, 'record_capture_pending')
    assert result.headers[HEADER] == 'missing-jobs-v1' and body['retry_after_seconds'] >= 3600
    if branch:
        assert getattr(result, live.capture_receipt_telemetry.MARKER_ATTR)[:2] == ('record_jobs_missing', branch)


def refuses(result):
    assert result.status_code == 409 and HEADER not in result.headers


@pytest.mark.parametrize('pin', [None, EnginePin('go', 1), EnginePin('to_python', 1)])
@pytest.mark.parametrize('session', [SESSION, None])
@pytest.mark.parametrize('closed', [False, True])
async def test_a_finished_recording_waits_while_its_job_is_pending(finished, pin, session, closed):
    finished.rows[ROW_PATH]['record_audio_closed'] = closed
    for _ in range(2):
        waits(await finished.upload(session, replay_pin=pin), 'pending_closed' if closed else 'pending_open')


@pytest.mark.parametrize(
    'patch', [{'finalization_job_id': None}, {'server_batch_audio_closed': True}, {'server_batch_only': None}]
)
async def test_the_wait_needs_only_the_pending_job(finished, patch):
    finished.rows[ROW_PATH].update(patch)
    waits(await finished.upload())


@pytest.mark.parametrize('pin', [None, EnginePin('go', 1)])
async def test_only_the_gap_fill_could_take_a_closed_recordings_missing_audio(finished, monkeypatch, pin):
    # Production has it off, and it never runs for a Go account: until then a retry cannot finish this recording.
    fill = AsyncMock(return_value=('skipped_gate', False))
    monkeypatch.setattr(record_gap_fill, 'run_gap_fill', fill)
    finished.rows[ROW_PATH]['record_audio_closed'] = True
    waits(await finished.upload(replay_pin=pin), 'pending_closed')
    fill.assert_not_awaited()
    monkeypatch.setattr(live, 'gap_fill_enabled', lambda _: True)
    waits(await finished.upload(replay_pin=pin), 'pending_closed')
    assert fill.await_count == (1 if pin is None else 0)


async def test_the_wait_starts_no_partial_retry(finished, monkeypatch):
    attempt = AsyncMock()
    monkeypatch.setattr(retry_partial_upload, 'attempt', attempt)
    monkeypatch.setattr(live, 'retry_partial_selected', lambda _: True)
    waits(await finished.upload(before_coverage=AsyncMock()))
    attempt.assert_not_awaited()


@pytest.mark.parametrize('session', [SESSION, None])
@pytest.mark.parametrize(
    'patch',
    [
        {'state': 'dead'},
        {'state': 'partial_retired'},
        {'state': 'cancelled'},
        {'owner_id': 'another-owner'},
        {'conversation_id': 'another-recording'},
        {'record_content_id': 'another-content'},
    ],
)
async def test_a_job_that_is_not_this_recordings_pending_one_refuses(finished, session, patch):
    finished.job.update(patch)
    refuses(await finished.upload(session))


@pytest.mark.parametrize('session', [SESSION, None])
async def test_no_pending_job_refuses_even_beside_another_owners_job(finished, session):
    job = finished.rows.pop(finished.job_key)
    refuses(await finished.upload(session))
    # Another account's job for the same conversation id has another key.
    other = live.record_identity('another-owner', CID)
    finished.rows[(finished.job_key[0], other[1])] = {**job, 'owner_id': 'another-owner', 'record_content_id': other[0]}
    refuses(await finished.upload(session))


@pytest.mark.parametrize('session', [SESSION, None])
@pytest.mark.parametrize(
    'patch',
    [
        {'deleted': True},
        {'discarded': True},
        {'is_locked': True},
        {'deferred': True},
        {'uses_custom_stt': True},
        {'private_cloud_sync_enabled': False},
        {'private_cloud_sync_enabled': None},
        {'sync_merged_into': 'target'},
        {'sync_merged_from': ['donor']},
        {'smart_merge': {'id': 'x'}},
        {'merge_job_id': 'merge'},
        {'v3_claims_transferred_to': 'target'},
        {'status': 'merging'},
        {'v3_audio_purge_pending': True},
        {'record_audio_removal_pending': True},
        {'retained_without_transcription_at': NOW},
        {'record_wal_handoff_present': True},
        {'source': 'phone'},
        {'client_device_id': 'other'},
        {'created_at': NOW - timedelta(days=29)},
        {'created_at': None},
    ],
)
async def test_a_pending_job_lifts_no_other_refusal(finished, session, patch):
    waits(await finished.upload(session))
    finished.rows[ROW_PATH].update(patch)
    refuses(await finished.upload(session))


@pytest.mark.parametrize('session', [SESSION, None])
async def test_account_sync_off_and_own_key_still_refuse(finished, session):
    refuses(await finished.upload(session, byok_enabled=True))
    finished.rows[('users', UID)] = {**finished.rows.get(('users', UID), {}), 'private_cloud_sync_enabled': False}
    refuses(await finished.upload(session))


async def test_a_session_bound_to_another_recording_still_refuses(finished):
    finished.rows[('users', UID, 'recording_sessions', SESSION)]['conversation_id'] = 'another-recording'
    refuses(await finished.upload())


@pytest.mark.parametrize('session', [SESSION, None])
@pytest.mark.parametrize('error', [RuntimeError('read failed'), TimeoutError()])
async def test_a_failed_job_read_keeps_the_refusal(finished, monkeypatch, session, error):
    def failed(*_, **__):
        raise error

    monkeypatch.setattr(finished.store, 'run_read_only', failed)
    refuses(await finished.upload(session))


@pytest.mark.parametrize('platform', ['ios', 'android'])
@pytest.mark.parametrize('route', ['sync-local-files', 'capture-receipts/upload'])
@pytest.mark.parametrize(
    'veto',
    [
        None,
        'manifest',
        'deferred',
        'is_locked',
        'discarded',
        'record_audio_closed',
        'retained_without_transcription_at',
        'pending_open',
        'pending_closed',
        'pending_no_session',
    ],
)
def test_multipart_retries_keep_custody(poll_client, multipart_sync, monkeypatch, platform, route, veto):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'off')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true')
    monkeypatch.setenv('SYNC_CONTENT_ID_SECRET', 'fixture-secret')
    owner = ('users', 'owner')
    row = {
        'record_lane_owner': live.OWNER,
        'source': 'omi',
        'client_device_id': platform + '_abcdef01',
        'private_cloud_sync_enabled': True,
        'created_at': NOW - timedelta(hours=4),
        'status': 'in_progress',
        'server_batch_only': True,
        'server_batch_audio_received': False,
        'external_data': {'recording_session_id': SESSION},
    }
    db = StrictFirestore(
        {
            owner: {'private_cloud_sync_enabled': True},
            (*owner, 'recording_sessions', SESSION): {
                'conversation_id': CID,
                'uid': 'owner',
                'recording_session_id': SESSION,
            },
            (*owner, 'conversations', CID): row,
        }
    )
    store = FirestoreStore('batch_pipeline_dev', firestore_client=db)
    monkeypatch.setattr(record_custody_append, 'get_firestore_client', lambda: db)
    # The fake client has no snapshot RPC.
    monkeypatch.setattr(store, 'run_read_only', store.run)
    monkeypatch.setattr(live, 'FirestoreStore', lambda *_: store)
    monkeypatch.setattr(live, 'gap_fill_enabled', lambda _: False)
    monkeypatch.setattr(live.record_wal_sample, 'observe', AsyncMock())
    policy = SimpleNamespace(live_admission_enabled=True, live_record_enabled=True)
    monkeypatch.setattr(sync, 'resolve_batch_policy', lambda _: policy)
    headers = {'X-App-Platform': platform, 'X-Device-Id-Hash': 'abcdef01'}
    stamp = int(NOW.timestamp()) - 7200
    if route == 'capture-receipts/upload':
        monkeypatch.setitem(poll_client.app.dependency_overrides, sync.shared_receipt_http.expand_upload, lambda: None)
    endpoint = f'/v2/{route}?recording_session_id={SESSION}&audio_start_seconds={stamp}&audio_end_seconds={stamp+1}'
    files = [('files', (f'audio_omi_{stamp}.bin', b'\0\0\0\x01x'))]
    reads = []
    if veto:
        row.update(started_at=NOW - timedelta(hours=3), finished_at=NOW - timedelta(hours=1))
        if veto.startswith('pending'):
            row.update(status='completed', finalization_job_id='job', record_audio_closed=veto == 'pending_closed')
            content, segment = live.record_identity('owner', CID)
            db.rows[('batch_pipeline_dev_jobs', segment)] = {
                'state': 'record_pending',
                'owner_id': 'owner',
                'conversation_id': CID,
                'record_content_id': content,
            }
            if veto == 'pending_no_session':
                endpoint = endpoint.replace(f'recording_session_id={SESSION}&', '')
        elif veto != 'manifest':
            row[veto] = True
        db.rows[(*owner, 'conversations', CID)] = row

        def project(uid, cid, *, field_paths):
            assert (uid, cid) == ('owner', CID)
            reads.append(field_paths)
            return {k: row[k] for k in field_paths if k in row}

        monkeypatch.setattr(
            sync, '_capture_matches_server_conversation', provenance.capture_matches_server_conversation
        )
        monkeypatch.setattr(fsr_metadata, 'lever_enabled', lambda key, uid: key == 'backfill_task_reads')
        monkeypatch.setattr(provenance.conversations_db, 'get_conversation_raw_snapshot', project)
        endpoint += f'&conversation_id={CID}'
        name, audio = files[0][1]
        claims = [{'name': name, 'sha256': hashlib.sha256(audio).hexdigest()}]
        headers['X-Omi-Sync-Capture-Manifest'] = capture_manifest.issue_capture_manifest(
            'owner', row['client_device_id'], CID, claims
        )
    before = deepcopy(db.rows)
    for _ in range(2):
        reply = poll_client.post(endpoint, headers=headers, files=files)
        if veto:
            assert reads and reads[-1] == fsr_metadata.PROVENANCE_FIELDS
        if veto not in (None, 'manifest', 'pending_open', 'pending_closed', 'pending_no_session'):
            assert reply.status_code == 409 and HEADER not in reply.headers, reply.text
            continue
        assert reply.status_code == 503, reply.text
        assert reply.json()['code'] == 'record_capture_pending'
        assert reply.headers[HEADER] == 'missing-jobs-v1'
    # The retry is never taken in: no job, intake, receipt or conversation changes.
    assert db.rows == before
    assert not any(k[0].endswith(('_intakes', '_content')) for k in db.rows)
