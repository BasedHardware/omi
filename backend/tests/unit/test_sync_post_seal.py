"""Session-only WAL uploads after a sealed live recording, through the multipart route."""

from time import monotonic, time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.responses import JSONResponse

from config.policy import BatchUnitPolicy
from config.record_audio import record_identity
from database.batch_engine_pin import EnginePin
from database.batch_pipeline_store import FirestoreTransaction
from routers import sync
from tests.unit.test_record_wal_handoff import CID, NS, ROW_PATH, UID, world  # noqa: F401
from tests.unit.test_sync_capture_time_skew import client  # noqa: F401
from utils.batch_pipeline import live_upload
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget
from utils.batch_pipeline.capture_decode import decode_units
from utils.sync import upload_response_attribution as attribution

SESSION = 'synthetic-sealed-session'
BINDING = ('users', UID, 'recording_sessions', SESSION)


@pytest.fixture
def upload(client, world, monkeypatch):
    client.app.dependency_overrides[sync.auth.get_current_user_uid] = lambda: UID
    client._transport.raise_server_exceptions = True
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('SYNC_RECORD_COVERAGE_WAIT_MEMO', 'false')
    monkeypatch.setattr(live_upload, 'decode_units', decode_units)
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: None)
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"sync_allowance_single_resolve": 100}')
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', lambda *a, **kw: SimpleNamespace(managed=True))
    policy = BatchUnitPolicy(batch_enabled=True, live_admission_enabled=True, live_record_enabled=True)
    monkeypatch.setattr(sync, 'resolve_batch_policy', lambda _: policy)
    monkeypatch.setattr(sync, 'ramp_admission_policy', lambda *a, **kw: policy)
    monkeypatch.setattr(sync.mobile_batch_guard, 'mark_archived', Mock())
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', 'false')
    monkeypatch.setattr(sync.upload_entitlement, 'classify', lambda _: 'unknown')
    archive = Mock(return_value=[])
    monkeypatch.setattr(sync, 'archive_mobile_batch_raw_files', archive)
    admit = AsyncMock(return_value=JSONResponse(status_code=202, content={'status': 'queued', 'job_id': 'new-job'}))
    monkeypatch.setattr(sync, 'accept_batch_upload', admit)

    def read_only(body):
        transaction = world.client.transaction()
        budget = ArtifactReadBudget(monotonic() + 2, 0, 0)
        result = body(FirestoreTransaction(world.client, NS, transaction, read_budget=budget))
        assert not transaction.has_written
        return result

    monkeypatch.setattr(world.store, 'run_read_only', read_only)
    start = int(time()) - 200
    seal = start - 1500
    rows = world.client.rows
    rows[BINDING] = dict(uid=UID, recording_session_id=SESSION, conversation_id=CID, lifecycle_phase='completed')
    rows[ROW_PATH].update(
        client_device_id='ios_12345678',
        record_sealed_at=seal,
        server_batch_audio_start=seal - 640,
        server_batch_audio_end=seal - 48,
    )
    record, segment = record_identity(UID, CID)
    rows[NS + '_intakes', 'bp_' + record] = dict(segment_ids=[segment])
    rows[NS + '_jobs', segment] = dict(
        segment_id=segment,
        owner_id=UID,
        capture_at=seal - 640,
        duration_seconds=592,
        audio_uri='gs://synthetic/record#1',
        priority=0,
        state='committed',
    )
    tx = FirestoreTransaction(world.client, NS, None)
    record_path = tx._ref('content', f'{UID}/{record}').path
    rows[record_path] = dict(dispatch_protocol='batch_v1', job_id='bp_' + record)
    raw = world.paths[0].read_bytes()

    def post(*stamps, **params):
        return client.post(
            '/v2/sync-local-files',
            params=dict(recording_session_id=SESSION, **params),
            headers={'X-App-Platform': 'ios', 'X-Device-Id-Hash': '12345678'},
            files=[
                ('files', (f'audio_omi_pcm16_16000_1_fs160_{stamp}.bin', raw, 'application/octet-stream'))
                for stamp in stamps or (start,)
            ],
        )

    return SimpleNamespace(
        post=post,
        start=start,
        seal=seal,
        rows=rows,
        row=rows[ROW_PATH],
        admit=admit,
        archive=archive,
        record=rows[record_path],
        prior=tx._ref('content', f'{UID}/content-1').path,
    )


@pytest.mark.parametrize('query', [False, True], ids=['locked-park-filename', 'dart-query'])
def test_post_seal_admission(upload, query):
    waits = attribution.RESPONSES.labels(
        route='/v2/sync-local-files', status='503', reason='audio_coverage_unproven', branch='coverage', memo='off'
    )
    before = waits._value.get()
    response = upload.post(**({'audio_start_seconds': upload.start} if query else {}))
    assert response.status_code == 202, (
        response.status_code,
        response.json().get('code'),
        'audio_coverage_unproven' if waits._value.get() > before else response.text,
    )
    assert response.json()['job_id'] == 'new-job'
    upload.admit.assert_awaited_once()
    args = upload.admit.await_args.kwargs
    assert args['conversation_id'] is None
    assert args['intake_context']['recording_session_id'] is None
    assert upload.archive.call_args.args[2]['_archive_hint'] is None


@pytest.mark.parametrize(
    'change',
    [
        {'record_audio_closed': False},
        {'record_sealed_at': None, 'server_batch_audio_end': None},
        {'record_sealed_at': float('nan')},
        {'server_batch_audio_end': float('inf')},
        {'server_batch_audio_closed': False},
    ],
)
def test_unproven_seal_or_held_audio_keeps_coverage(upload, change):
    upload.row.update(change)
    assert upload.post().status_code == 503
    upload.admit.assert_not_awaited()


@pytest.mark.parametrize('case', ['before', 'overlap', 'boundary', 'mixed', 'earlier-query', 'bad-query', 'later-end'])
def test_entire_upload_must_follow_seal_and_skew(upload, case):
    stamp = upload.start
    params = {}
    if case == 'before':
        stamp = upload.seal - 700
    elif case == 'overlap':
        stamp = upload.seal - 100
    elif case == 'boundary':
        stamp = upload.seal + 600
    elif case == 'earlier-query':
        params['audio_start_seconds'] = upload.seal
    elif case == 'bad-query':
        params['audio_start_seconds'] = 'nan'
    elif case == 'later-end':
        upload.row['server_batch_audio_end'] = stamp - 600
    stamps = (stamp, upload.seal - 1) if case == 'mixed' else (stamp,)
    response = upload.post(*stamps, **params)
    assert response.status_code == 503, response.text
    assert response.json()['code'] == 'record_capture_pending'
    upload.admit.assert_not_awaited()


@pytest.mark.parametrize('blocked', ['privacy', 'deleted', 'account', 'tombstone'])
def test_privacy_fences_precede_unbinding(upload, blocked):
    if blocked == 'privacy':
        upload.row['private_cloud_sync_enabled'] = False
    elif blocked == 'deleted':
        upload.row['deleted'] = True
    elif blocked == 'account':
        upload.rows['users', UID]['private_cloud_sync_enabled'] = False
    else:
        upload.rows['users', UID, 'deleted_conversations', CID] = {'deleted': True}
    response = upload.post()
    assert response.status_code == 409, response.text
    assert response.json()['code'] == 'record_capture_privacy_blocked'
    upload.admit.assert_not_awaited()


def test_prior_receipt_keeps_existing_record_route(upload, monkeypatch):
    job = upload.record['job_id']
    monkeypatch.setattr(
        live_upload,
        'durable_status',
        lambda *_: dict(job_id=job, status='completed', lane='fresh', total_files=1, total_segments=1, poll_after_ms=0),
    )
    upload.rows[upload.prior] = dict(upload.record)
    response = upload.post()
    assert response.status_code == 202, response.text
    assert response.json()['job_id'] == job
    upload.admit.assert_not_awaited()


def test_kill_switch_restores_coverage_wait(upload, monkeypatch):
    monkeypatch.setenv('SYNC_POST_SEAL_UNBIND_ENABLED', 'off')
    response = upload.post()
    assert response.status_code == 503
    assert response.json()['code'] == 'record_capture_pending'
    upload.admit.assert_not_awaited()


def test_go_recording_keeps_new_upload_on_go_pin(upload, monkeypatch):
    counter = live_upload.post_seal_unbind_counter().labels('go')
    before = counter._value.get()
    pin = EnginePin('go', 1)
    upload.record.update(engine='go', engine_epoch=1)
    monkeypatch.setattr(sync.go_session_intake, 'admission_pin', AsyncMock(return_value=pin))
    monkeypatch.setattr(sync, 'session_log_configured', lambda: True)
    response = upload.post(audio_start_seconds=upload.start, audio_end_seconds=upload.start + 1)
    assert response.status_code == 202, response.text
    args = upload.admit.await_args.kwargs
    assert counter._value.get() == before + 1
    assert args['routing_pin'] == pin
    assert args['intake_context']['recording_session_id'] is None
    upload.archive.assert_not_called()


def test_unbound_archive_does_not_reopen_sealed_record(upload, world, monkeypatch):
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'serve')
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT', '100')
    monkeypatch.setattr(sync.custody_lease.record_custody_append, 'get_firestore_client', lambda: world.client)
    renew = Mock()
    monkeypatch.setattr(sync.custody_lease.record_audio, 'renew_record_token_lease', renew)
    upload.archive.return_value = ['gs://synthetic/standalone']
    response = upload.post()
    assert response.status_code == 202, response.text
    assert upload.rows[ROW_PATH]['record_upload_revision'] == 7
    assert not upload.rows[ROW_PATH].get('record_upload_sessions')
    sync.mobile_batch_guard.mark_archived.assert_not_called()
    renew.assert_not_called()


def test_explicit_conversation_is_not_a_session_hint(upload):
    assert upload.post(conversation_id=CID).status_code == 503
    upload.admit.assert_not_awaited()


def test_seal_only_and_just_outside_skew(upload):
    upload.row.pop('server_batch_audio_end')
    counter = live_upload.post_seal_unbind_counter().labels('python')
    before = counter._value.get()
    assert upload.post(upload.seal + 601).status_code == 202
    assert counter._value.get() == before + 1


def test_incomplete_binding_keeps_record_route(upload):
    upload.rows[BINDING]['lifecycle_phase'] = 'in_progress'
    assert upload.post().status_code == 503
    upload.admit.assert_not_awaited()


def test_stale_target_does_not_revive_expired_conflict(upload, monkeypatch):
    monkeypatch.setenv('SYNC_POST_SEAL_UNBIND_ENABLED', '0')
    assert upload.post(int(time()) - 7200).status_code == 409
    upload.admit.assert_not_awaited()
