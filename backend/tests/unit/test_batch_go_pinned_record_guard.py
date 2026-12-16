"""A Go-pinned owner's native record or WAL handoff upload never becomes ordinary Go chunks.

batch-go-wire.md: a native record or WAL handoff stays on Python, and the Go
edge answers an unsupported class under a Go pin with the existing retryable
refusal. The base wire has no record or WAL boundary, so admitting such an
upload as ordinary Go chunks would transcribe audio the record lane already
owns a second time. The device keeps its WAL until the owner hands back.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi.responses import JSONResponse

import pytest

from config import go_batch
from config.policy import BatchUnitPolicy
from database.batch_engine_pin import EnginePin, read_pin
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from tests.unit.test_sync_capture_time_skew import (  # noqa: F401  (pytest fixtures)
    _default_skew,  # pyright: ignore[reportPrivateUsage, reportUnusedImport]
    _filename,  # pyright: ignore[reportPrivateUsage]
    client,  # pyright: ignore[reportUnusedImport]
)
from routers import sync as router
from utils.batch_pipeline import go_session, go_session_intake, intake, live_upload
from utils.batch_pipeline.audio import audio_unit
from utils.sync.upload_response_attribution import RESPONSES, attribute

OWNER = 'synthetic'
POLICY = BatchUnitPolicy(batch_enabled=True)
RECORD_OWNERS = ('batch_live_v1', 'batch_sync_v1', 'legacy_final_pass_v1')


def _pinned_intake(monkeypatch, target, admitted, reads):
    store = MemoryStore()
    monkeypatch.setattr(intake, 'current_stage', lambda: 'test')
    monkeypatch.setattr(intake, 'FirestoreStore', lambda namespace: store)
    monkeypatch.setattr(intake, 'shadow_from_env', lambda store: store)
    monkeypatch.setattr(intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
    monkeypatch.setattr(intake, 'requires_python_byok', lambda user: False)
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda uid: True)
    monkeypatch.setattr(
        go_session_intake.go_session, '_call', lambda *a, **k: pytest.fail('record upload reached the Go wire')
    )
    original_get = MemoryTransaction.get

    def get(tx, table, key):
        reads.append((table, key))
        return original_get(tx, table, key)

    monkeypatch.setattr(MemoryTransaction, 'get', get)

    def authorize(store, seed, *, snapshots):
        # The privacy walk loads the target row; the guard reads nothing more.
        snapshots['user'] = {'private_cloud_sync_enabled': True}
        snapshots['conversations'] = {seed.conversation_id: target}
        return SimpleNamespace(generation=0)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    real_admit = go_session_intake.admit_session_upload

    async def admit(*args, unsupported, **kwargs):
        admitted.append(kwargs['record_owned'])
        if unsupported or kwargs['record_owned']:
            return await real_admit(*args, unsupported=unsupported, **kwargs)
        return JSONResponse(status_code=202, content={'job_id': 'bp_go_handle', 'status': 'queued'})

    monkeypatch.setattr(intake, 'admit_session_upload', admit)

    async def record_router(**kwargs):
        pytest.fail('a Go-pinned owner reached the Python record router')

    return asyncio.run(
        intake.accept_upload(
            uid=OWNER,
            job_id='original',
            content_id='content',
            paths=['synthetic.bin'],
            lane='fresh',
            recording_age_seconds=None,
            source='omi',
            should_lock=False,
            conversation_id='conversation',
            client_device_id='device',
            client_platform='ios',
            routing_pin=EnginePin('go', 1),
            record_router=record_router,
            decode=lambda _: pytest.fail('record upload reached decoding'),
            policy=POLICY,
        )
    )


@pytest.mark.parametrize('owner', RECORD_OWNERS)
def test_go_pinned_upload_to_a_record_owned_conversation_is_refused_retryably(monkeypatch, owner):
    admitted, reads = [], []
    response = _pinned_intake(monkeypatch, {'record_lane_owner': owner, 'language': 'en'}, admitted, reads)
    assert response is not None
    assert response.status_code == 503
    assert json.loads(bytes(response.body))['code'] == 'sync_batch_unavailable'
    assert attribute(response) == ('503', 'sync_batch_unavailable', 'go_record_target', '-')
    assert response.headers['Retry-After'] == '30'
    assert admitted == [True]


def test_go_pinned_ordinary_upload_still_admits_to_go_with_no_extra_reads(monkeypatch):
    admitted, reads = [], []
    response = _pinned_intake(monkeypatch, {'language': 'en'}, admitted, reads)
    assert response is not None
    assert response.status_code == 202
    assert admitted == [False]
    # The guard uses the target row privacy authorization already loaded.
    assert reads == [('content', f'{OWNER}/content')]


def _pinned_router(monkeypatch, policy, snapshot):
    calls = []
    monkeypatch.setattr(router, 'resolve_batch_policy', lambda _: policy)
    monkeypatch.setattr(router.go_session_intake, 'admission_pin', AsyncMock(return_value=EnginePin('go', 1)))
    monkeypatch.setattr(router, 'session_log_configured', lambda: True)
    monkeypatch.setattr(router, 'memoized_record_wait', AsyncMock(return_value=None))
    monkeypatch.setattr(
        router, 'observe_upload', AsyncMock(side_effect=AssertionError('pinned owner ran record router'))
    )
    monkeypatch.setattr(router, 'verify_capture_manifest', lambda *a, **k: {'claims': True})
    monkeypatch.setattr(router, 'nonempty_manifest_claims', lambda claims, _names: claims)
    monkeypatch.setattr(router, 'manifest_claims_match_paths', lambda claims, paths: True)

    def server_capture(*args, snapshot_out, **kwargs):
        snapshot_out.update(snapshot)
        return True

    monkeypatch.setattr(router, '_capture_matches_server_conversation', server_capture)

    async def accept(**kwargs):
        calls.append(kwargs)
        return router.JSONResponse(status_code=202, content={'job_id': 'bp_go_handle', 'status': 'queued'})

    monkeypatch.setattr(router, 'accept_batch_upload', accept)
    return calls


def _post(client, **params):
    return client.post(
        '/v2/sync-local-files',
        params=params,
        files=[('files', (_filename(-60), b'\x00' * 32, 'application/octet-stream'))],
    )


@pytest.mark.parametrize('owner', RECORD_OWNERS)
def test_go_pinned_wal_for_a_record_owned_conversation_is_refused_before_intake(client, monkeypatch, owner):
    calls = _pinned_router(monkeypatch, BatchUnitPolicy(batch_enabled=True), {'record_lane_owner': owner})
    counter = RESPONSES.labels('/v2/sync-local-files', '503', 'sync_batch_unavailable', 'go_record_snapshot', '-')
    before = counter._value.get()
    response = _post(client, conversation_id='conversation')
    assert counter._value.get() == before + 1
    assert response.headers['Retry-After'] == '30'
    assert response.status_code == 503, response.text
    assert response.json()['code'] == 'sync_batch_unavailable'
    assert calls == []


@pytest.mark.parametrize('params', [{'conversation_id': 'conversation'}, {'recording_session_id': 'session'}])
def test_go_pinned_upload_without_a_record_owner_is_not_refused_under_live_admission(client, monkeypatch, params):
    # Live admission is a global switch, not ownership: refusing on it alone would
    # retry forever, since only the skipped record router could claim an owner.
    policy = BatchUnitPolicy(batch_enabled=True, live_admission_enabled=True)
    calls = _pinned_router(monkeypatch, policy, {})
    response = _post(client, **params)
    assert response.status_code == 202, response.text
    assert len(calls) == 1


@pytest.mark.parametrize('params', [{}, {'conversation_id': 'conversation'}, {'recording_session_id': 'session'}])
def test_go_pinned_ordinary_upload_still_reaches_go_admission(client, monkeypatch, params):
    calls = _pinned_router(monkeypatch, BatchUnitPolicy(batch_enabled=True), {})
    response = _post(client, **params)
    assert response.status_code == 202, response.text
    assert len(calls) == 1 and calls[0]['routing_pin'] == EnginePin('go', 1)


@pytest.fixture(params=['snapshot', 'target'])
def external_record(request, client, monkeypatch):
    """Both HTTP discovery sites with synthetic audio, a fake seal and the real coverage comparison."""
    uid, cid = 'synthetic-uid', 'conversation'
    owner = 'owners', privacy_owner_key(uid)
    alias = 'content', f'{uid}/content-1'
    store = MemoryStore()
    store.rows[owner] = {'batch_engine': 'go', 'batch_engine_epoch': 7, 'go_batch_external': True}
    target = {'record_lane_owner': 'batch_live_v1', 'source': 'omi', 'client_device_id': None}
    store.rows['conversations', f'{uid}/{cid}'] = target
    content, segment = live_upload.record_identity(uid, cid)
    handle = 'bp_' + content
    store.rows['intakes', handle] = {'segment_ids': [segment]}
    store.rows['content', f'{uid}/{content}'] = {'dispatch_protocol': 'batch_v1', 'job_id': handle}
    store.rows['jobs', segment] = dict(
        owner_id=uid, segment_id=segment, capture_at=100, audio_uri='gs://synthetic/1#1', duration_seconds=1, priority=0
    )
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.delenv('GO_BATCH_SESSION_UID_ALLOWLIST', raising=False)
    monkeypatch.setattr(go_batch, 'production_session_cohort', lambda: True)
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda *a, **kw: 100)
    monkeypatch.setattr(go_session_intake, '_default_pin_store', lambda: store)
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda subject, supplied: read_pin(store.rows[owner]))
    monkeypatch.setattr(go_session, '_call', lambda *a, **k: pytest.fail('WAL reached workerd admission'))
    for module in (intake, router, go_session_intake):
        monkeypatch.setattr(module, 'session_log_configured', lambda: True)
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *_: store)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    monkeypatch.setattr(router, 'resolve_batch_policy', lambda _: POLICY)
    monkeypatch.setattr(router, 'ramp_admission_policy', lambda uid, policy, **kw: policy)
    monkeypatch.setattr(router, 'memoized_record_wait', AsyncMock(return_value=None))
    monkeypatch.setattr(router.legacy_dark, 'read_ledger_row', lambda *_: store.rows.get(alias))
    monkeypatch.setattr(router.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
    monkeypatch.setattr(router, 'verify_capture_manifest', lambda *a, **k: {'claims': True})
    monkeypatch.setattr(router, 'nonempty_manifest_claims', lambda claims, _names: claims)
    monkeypatch.setattr(router, 'manifest_claims_match_paths', lambda claims, paths: True)

    def server_capture(*args, snapshot_out, **kwargs):
        if request.param == 'snapshot':
            snapshot_out.update(target)
        return True

    def authorize(store, seed, *, snapshots):
        snapshots.update(user={'private_cloud_sync_enabled': True}, conversations={cid: target})
        return SimpleNamespace(generation=0)

    monkeypatch.setattr(router, '_capture_matches_server_conversation', server_capture)
    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    status = dict(job_id=handle, status='completed', total_files=1, total_segments=1, poll_after_ms=0, lane='fresh')
    for module in (intake, live_upload):
        monkeypatch.setattr(module, 'durable_status', lambda *_: status)
    pcm = bytes(32000)
    decode = Mock(side_effect=lambda paths: iter([audio_unit(100, pcm)]))
    artifacts = SimpleNamespace(fetch_audio=Mock(return_value=audio_unit(100, pcm).wav))
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda _: artifacts)
    monkeypatch.setattr(live_upload, 'decode_units', decode)
    monkeypatch.setattr(live_upload, 'coverage_wait_memo_enabled', lambda: False)

    def finish(store, subject, epoch):
        assert subject == uid and epoch == 7 and read_pin(store.rows[owner]) == EnginePin('to_python', 7)
        store.rows[owner] = {'batch_engine': 'python', 'batch_engine_epoch': 8}
        return read_pin(store.rows[owner])

    seal = Mock(side_effect=finish)
    monkeypatch.setattr(go_session_intake, 'finish_external_go_handback', seal)
    return SimpleNamespace(
        post=lambda: _post(client, conversation_id=cid),
        store=store,
        owner=owner,
        alias=alias,
        handle=handle,
        fetch=artifacts.fetch_audio,
        decode=decode,
        seal=seal,
        finish=finish,
        status=status,
    )


def test_external_record_returns_original_handle_once_after_full_proof(external_record):
    case = external_record
    for _ in range(2):
        response = case.post()
        assert response.status_code == 202, response.text
        assert response.json()['job_id'] == case.handle
    assert case.store.rows[case.alias]['job_id'] == case.handle
    assert sum(table == 'jobs' for table, _ in case.store.rows) == 1
    case.seal.assert_called_once()
    case.decode.assert_called_once()


def test_record_privacy_revoked_before_park_leaves_go_untouched(external_record, monkeypatch):
    case = external_record
    monkeypatch.setattr(MemoryTransaction, 'check_privacy', Mock(side_effect=BatchPrivacyBlocked('account_deleted')))
    response = case.post()
    assert response.status_code == 409, response.text
    assert read_pin(case.store.rows[case.owner]) == EnginePin('go', 7)
    case.seal.assert_not_called()
    case.decode.assert_not_called()


@pytest.mark.parametrize('outcome', ['partial', 'draining', 'repin'])
def test_external_record_keeps_wal_without_exclusive_proof(external_record, outcome):
    case = external_record
    if outcome == 'partial':
        case.fetch.return_value = audio_unit(100, bytes(16000)).wav
    elif outcome == 'draining':
        case.seal.side_effect = go_session.GoEpochDraining()
    else:

        def repin(item):
            case.store.rows[case.owner] = {'batch_engine': 'to_go', 'batch_engine_epoch': 9, 'go_batch_external': True}
            return audio_unit(100, bytes(32000)).wav

        case.fetch.side_effect = repin
    response = case.post()
    assert response.status_code == 503, response.text
    assert case.alias not in case.store.rows
    assert sum(table == 'jobs' for table, _ in case.store.rows) == 1
    if outcome == 'draining':
        case.decode.assert_not_called()
        assert response.headers['Retry-After'] == '30'
        assert read_pin(case.store.rows[case.owner]) == EnginePin('to_python', 7)
    else:
        case.fetch.assert_called_once()
        assert response.json()['code'] == 'record_capture_pending'
        assert 'Retry-After' not in response.headers


@pytest.mark.parametrize('cancelled', [True, False])
def test_external_record_seal_restores_go_receipt_before_coverage(external_record, monkeypatch, cancelled):
    case = external_record
    handle = 'bp_go_' + 'a' * 64

    def restore(*args):
        case.store.rows[case.alias] = dict(
            job_id=handle, engine='go', status='owner_cancelled' if cancelled else 'go_session_receipt'
        )
        return case.finish(*args)

    case.seal.side_effect = restore
    monkeypatch.setattr(go_session, 'status', lambda uid, job: {**case.status, 'job_id': job})
    for _ in range(2):
        response = case.post()
        assert response.status_code == 202, response.text
        assert response.json()['job_id'] == handle
        assert response.json()['status'] == ('failed' if cancelled else 'completed')
    case.decode.assert_not_called()
    case.seal.assert_called_once()
