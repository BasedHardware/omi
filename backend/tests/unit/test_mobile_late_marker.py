"""The late-upload binding belongs to a single, drained, empty mobile preview."""

from datetime import timedelta
from unittest.mock import MagicMock
import zlib

import pytest

from config.record_audio import record_identity
from tests.unit.test_record_retry_audio import bucket as bucket
from database import (
    listen_batch_reconnect,
    mobile_late_marker,
    mobile_late_metrics,
    recording_sessions,
    server_batch_audio,
)
from database.batch_pipeline_privacy import privacy_owner_key
from database.go_conversation_purge import GO_SESSION_BINDING
from tests.unit.test_conversation_quiet_finalization import (
    NOW,
    ROW,
    SESSION,
    jobs,
    checks,
    lifecycle,
    quiet,
    store as store,
)

UID, CID, SID = ROW[1], ROW[-1], SESSION[-1]
START = NOW - timedelta(minutes=3)
USER = ('users', UID)
OWNER = ('batch_pipeline_dev_owners', privacy_owner_key(UID))
PRIVACY = ('batch_pipeline_privacy', privacy_owner_key(UID))
JOB = ('batch_pipeline_dev_jobs', record_identity(UID, CID)[1])


@pytest.fixture
def closed(store, monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('LISTEN_BATCH_RECONNECT_ENABLED', 'true')
    monkeypatch.setenv('MOBILE_LATE_UPLOAD_ENABLED', 'true')
    monkeypatch.setattr(lifecycle.conversations_db, 'delete_conversation_photos', MagicMock())
    monkeypatch.setattr(lifecycle, '_log_retained_empty_recording_audio', MagicMock())
    monkeypatch.setattr(quiet, '_empty_storage_proof', MagicMock(return_value=True))
    store.rows[USER] = {'private_cloud_sync_enabled': True, 'data_protection_level': 'enhanced'}
    store.rows[PRIVACY] = {'generation': 7}
    row = store.rows[ROW]
    row.update(
        recording=True,
        terminal_no_derived_effects=True,
        record_lane_owner='batch_live_v1',
        server_batch_only=True,
        record_audio_closed=True,
        server_batch_audio_received=False,
        private_cloud_sync_enabled=True,
        has_content=False,
        id=CID,
        client_platform='ios',
        client_device_id='ios_aaaaaaaa',
        data_protection_level='enhanced',
        language='en',
        started_at=START,
        created_at=START,
        finished_at=START,
        transcript_segments=zlib.compress(b'[]'),
        transcript_segments_compressed=True,
        listen_batch_producer=dict(
            version=1,
            token='producer',
            origin_id=CID,
            recording_session_id=SID,
            phase='active',
            drained=False,
            lease_expires_at=NOW + timedelta(minutes=2),
            boundary_at=NOW + timedelta(hours=1),
        ),
    )
    store.rows[SESSION].update(
        schema_version=1, lifecycle_version=1, lifecycle_sequence=2, listen_producer_token='producer'
    )
    assert (
        listen_batch_reconnect.disconnect(
            UID,
            CID,
            SID,
            'producer',
            disconnected_at=NOW,
            now=NOW,
            timeout=120,
            firestore_client=store,
        )
        == 'ended'
    )
    assert server_batch_audio.close_server_batch_audio(UID, CID, producer_token='producer', firestore_client=store)
    assert quiet.arm(UID, CID, 120, mobile_preview=True, firestore_client=store)
    for module in (checks, jobs, recording_sessions):
        monkeypatch.setattr(module, '_now', lambda: NOW + timedelta(seconds=3601))
    return store


def finish(db, pending):
    if pending:
        db.rows[SESSION]['capture_end'] = {'pending_wals': 1}
    return quiet.run(checks.quiet_check_id(UID, CID), 1, firestore_client=db)


@pytest.mark.parametrize('pending', [True, False])
def test_marker_matches_committed_close(closed, pending, monkeypatch):
    seen = []
    monkeypatch.setattr(mobile_late_metrics, 'observe', seen.append)
    assert finish(closed, pending) == ('done' if pending else 'empty_deleted')
    assert seen == ['empty_marked']
    session = closed.rows[SESSION]
    assert (ROW in closed.rows) is pending
    if pending:
        assert (
            closed.rows[jobs.FINALIZATION_JOBS_COLLECTION, checks.quiet_check_id(UID, CID)]['last_failure_code']
            == 'operator_review'
        )
    assert session['lifecycle_phase'] == ('in_progress' if pending else 'discarded')
    assert session['mobile_late_upload'] == dict(
        version=1,
        reason='pending_wals' if pending else 'empty_closed',
        file_count=1,
        conversation_id=CID,
        sequence=2 if pending else 3,
        privacy_generation=7,
        batch_engine_epoch=0,
        source='omi',
        language='en',
        client_platform='ios',
        client_device_id='ios_aaaaaaaa',
        started_at=START,
        finished_at=NOW,
        marked_at=NOW + timedelta(seconds=3601),
        producer_token='producer',
    )
    assert JOB not in closed.rows


@pytest.mark.parametrize('pending', [True, False])
def test_disabled_never_reads_authority_or_marks(closed, monkeypatch, pending):
    monkeypatch.delenv('MOBILE_LATE_UPLOAD_ENABLED')
    monkeypatch.setattr(mobile_late_marker, 'assert_batch_write_allowed', MagicMock(side_effect=AssertionError))
    assert finish(closed, pending) == ('done' if pending else 'empty_deleted')
    assert 'mobile_late_upload' not in closed.rows[SESSION]


@pytest.mark.parametrize('pending', [True, False])
@pytest.mark.parametrize(
    'path, patch',
    [
        (SESSION, {'listen_producer_token': 'changed'}),
        (SESSION, {'record_retry_window': {'start': START, 'end': NOW}}),
        (SESSION, {'mobile_late_claim': {'expires_at': START}}),
        (SESSION, {'schema_version': True}),
        (SESSION, {'lifecycle_version': 2}),
        (ROW, {'clock': 'estimated_device'}),
        (ROW, {'clock': 'device'}),
        (ROW, {'capture_time_trust': 'untrusted'}),
        (ROW, {'sync_recorded_end_at': NOW}),
        (ROW, {'recorded_start': START, 'recorded_end': NOW}),
        (ROW, {'created_at': START + timedelta(seconds=1)}),
        (ROW, {'started_at': START - timedelta(seconds=2)}),
        (ROW, {'finished_at': START + timedelta(seconds=1)}),
        (ROW, {'last_speech_at': NOW}),
        (ROW, {'audio_timeline': {'version': 1}}),
        (ROW, {'record_upload_revision': 1}),
        (ROW, {'record_retry_partial': {'version': 1}}),
        (SESSION, {'lease_expires_at': NOW - timedelta(seconds=1)}),
        (ROW, {'listen_batch_producer': {}}),
        (ROW, {'mobile_batch_wait_until': None}),
        (ROW, {'client_platform': 'windows'}),
        (ROW, {'client_device_id': 'android_aaaaaaaa'}),
        (ROW, {'transcript_segments': zlib.compress(b'[{}]')}),
        (ROW, {'uses_custom_stt': True}),
        (ROW, {GO_SESSION_BINDING: 'bound'}),
        (OWNER, {'batch_engine': 'to_go', 'batch_engine_epoch': 1}),
        (OWNER, {'batch_engine': 'to_python', 'batch_engine_epoch': 1}),
        (OWNER, {'batch_engine': 'go', 'batch_engine_epoch': 1}),
        (OWNER, {'batch_engine': 'python', 'batch_engine_epoch': 0}),
        (OWNER, {'batch_engine': 'python', 'batch_engine_epoch': True}),
        (OWNER, {'batch_engine': 'python', 'batch_engine_epoch': 4, 'go_batch_handback_cursor': 'pending'}),
        (OWNER, {'go_batch_external': True}),
        (OWNER, {'go_batch_handback_cursor': ''}),
        (USER, {'private_cloud_sync_enabled': False}),
        (PRIVACY, {'purging': True}),
        (('account_deletions', UID), {'wipe_status': 'pending'}),
        (('users', UID, 'deleted_conversations', CID), {}),
        (JOB, {}),
    ],
)
def test_unsafe_close_has_no_marker(closed, pending, path, patch):
    closed.rows.setdefault(path, {}).update(patch)
    finish(closed, pending)
    assert 'mobile_late_upload' not in closed.rows[SESSION]


@pytest.mark.parametrize(
    'change',
    [
        {'version': True},
        {'phase': 'disconnected'},
        {'retry_window_start': START},
        {'retry_window_end': NOW},
        {'lease_expires_at': NOW - timedelta(seconds=1)},
        {'lease_expires_at': NOW + timedelta(seconds=301)},
        {'lease_expires_at': NOW.replace(tzinfo=None)},
        {'drained': False},
        {'origin_id': 'other'},
        {'recording_session_id': 'other'},
        {'deadline_at': NOW + timedelta(seconds=1)},
        {'boundary_at': NOW - timedelta(seconds=1)},
    ],
)
def test_unproven_producer_boundary(closed, change):
    closed.rows[ROW]['listen_batch_producer'].update(change)
    finish(closed, True)
    assert 'mobile_late_upload' not in closed.rows[SESSION]


def test_archive_review_alone_is_not_pending(closed):
    closed.rows[ROW]['mobile_batch_archived'] = True
    assert finish(closed, False) == 'done'
    assert (
        closed.rows[jobs.FINALIZATION_JOBS_COLLECTION, checks.quiet_check_id(UID, CID)]['last_failure_code']
        == 'operator_review'
    )
    assert 'mobile_late_upload' not in closed.rows[SESSION]


@pytest.mark.parametrize('pending', [True, False])
def test_absent_user_cannot_authorize_closure(closed, pending):
    del closed.rows[USER]
    finish(closed, pending)
    assert 'mobile_late_upload' not in closed.rows[SESSION]


def test_operator_repair_cannot_authorize_recreation(closed):
    assert recording_sessions.tombstone_and_delete_empty_conversation(
        UID,
        CID,
        SID,
        recovery_cutoff=NOW,
        require_expired_recording_lease=True,
        allow_empty_server_batch=True,
        transaction_guard=MagicMock(),
        firestore_client=closed,
    )
    assert 'mobile_late_upload' not in closed.rows[SESSION]


@pytest.mark.parametrize('pending', [True, False])
def test_marker_pins_existing_python_epoch_and_accepts_live_clock(closed, pending):
    closed.rows[OWNER] = {'batch_engine': 'python', 'batch_engine_epoch': 4}
    closed.rows[ROW].update(
        clock='live_capture',
        created_at=START - timedelta(microseconds=3),
        finished_at=START + timedelta(microseconds=5),
        recorded_start=START,
        recorded_end=START,
    )
    if not pending:
        closed.rows[SESSION]['capture_end'] = {'pending_wals': 0}
    finish(closed, pending)
    assert closed.rows[SESSION]['mobile_late_upload']['batch_engine_epoch'] == 4


@pytest.mark.parametrize('count', [-1, True, False, '1', 1.0, None, 21, 10_001])
def test_malformed_or_excessive_pending_wals_never_mark(closed, count):
    closed.rows[SESSION]['capture_end'] = {'pending_wals': count}
    finish(closed, False)
    assert 'mobile_late_upload' not in closed.rows[SESSION]


@pytest.mark.parametrize('pending', [True, False])
def test_expired_capture_cannot_be_marked(closed, pending):
    stamp = NOW - timedelta(days=29)
    closed.rows[ROW].update(created_at=stamp, started_at=stamp, finished_at=stamp)
    finish(closed, pending)
    assert 'mobile_late_upload' not in closed.rows[SESSION]


@pytest.mark.asyncio
@pytest.mark.parametrize('hours', [2, 24])
@pytest.mark.parametrize('file_count', [0, 1, 2])
async def test_replay_from_real_close_to_one_job(closed, bucket, tmp_path, monkeypatch, hours, file_count):
    import datetime as dt
    from types import SimpleNamespace
    from database.batch_pipeline_store import FirestoreStore
    from tests.unit import test_record_retry_audio as fixture
    from utils.batch_pipeline import live_upload
    from utils.other import storage
    from utils.sync.content_id import compute_sync_content_id

    # Preserve the real interval between the quiet-check transaction and the
    # original arriving. The storage proof uses the actual lease clock.
    shift = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours) - NOW

    def advance(value):
        if isinstance(value, dt.datetime):
            return value + shift
        if isinstance(value, dict):
            return {k: advance(v) for k, v in value.items()}
        return value

    if file_count:
        closed.rows[SESSION]['capture_end'] = {'pending_wals': file_count}
    assert finish(closed, False) == ('done' if file_count else 'empty_deleted')
    for path in [SESSION, ROW]:
        if path in closed.rows:
            closed.rows[path] = advance(closed.rows[path])
    store = FirestoreStore('batch_pipeline_dev', firestore_client=closed)
    monkeypatch.setattr(fixture, 'UID', UID)
    monkeypatch.setattr(fixture, 'CID', CID)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    monkeypatch.setattr(live_upload, 'gap_fill_enabled', lambda _: False)
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'off')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    paths = [fixture.wal(tmp_path, second=f'{(START+shift).timestamp()+3:.6f}')]
    if file_count == 2:
        paths.append(fixture.wal(tmp_path, second=f'{(START+shift).timestamp()+3.01:.6f}'))
    content = compute_sync_content_id(UID, paths)

    async def archive(*, verified_cid=None, hint_cid=None):
        storage.archive_mobile_batch_raw_files(UID, paths, {'conversation_id': verified_cid})

    async def post():
        return await live_upload.registered_record_response(
            uid=UID,
            conversation_id=None,
            recording_session_id=SID,
            content_id=content,
            paths=paths,
            source='omi',
            client_device_id='ios_aaaaaaaa',
            loaded_conversation=None,
            audio_end_seconds=(NOW + shift).timestamp(),
            before_coverage=archive,
            late_funded=True,
            policy=SimpleNamespace(live_admission_enabled=True, live_record_enabled=True),
        )

    from starlette.responses import Response

    first = await post()
    assert isinstance(first, Response)
    assert JOB in closed.rows
    assert first.status_code == 503 and first.headers['X-Omi-Record-Retry'] == 'missing-jobs-v1'
    original = closed.rows[JOB].copy()
    expected_chunks = set(bucket.chunks())
    assert len(expected_chunks) == max(1, file_count)
    await post()
    assert closed.rows[JOB] == original and set(bucket.chunks()) == expected_chunks
    assert closed.rows[SESSION]['lifecycle_phase'] == 'completed'
