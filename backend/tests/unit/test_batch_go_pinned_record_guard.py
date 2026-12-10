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
from unittest.mock import AsyncMock

from fastapi.responses import JSONResponse

import pytest

from config.policy import BatchUnitPolicy
from database.batch_engine_pin import EnginePin
from tests.unit.test_batch_pipeline_scheduler import MemoryStore, MemoryTransaction
from tests.unit.test_sync_capture_time_skew import (  # noqa: F401  (pytest fixtures)
    _default_skew,  # pyright: ignore[reportPrivateUsage, reportUnusedImport]
    _filename,  # pyright: ignore[reportPrivateUsage]
    client,  # pyright: ignore[reportUnusedImport]
)
from routers import sync as router
from utils.batch_pipeline import go_session_intake, intake
from utils.batch_pipeline.live_upload import record_route_possible, registered_record_response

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
        admitted.append(unsupported)
        if unsupported:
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
    assert admitted == [True]


def test_go_pinned_ordinary_upload_still_admits_to_go_with_no_extra_reads(monkeypatch):
    admitted, reads = [], []
    response = _pinned_intake(monkeypatch, {'language': 'en'}, admitted, reads)
    assert response is not None
    assert response.status_code == 202
    assert admitted == [False]
    # The guard uses the target row privacy authorization already loaded.
    assert reads == [('content', f'{OWNER}/content')]


@pytest.mark.parametrize(
    'conversation_id,recording_session_id,loaded,live_admission,possible',
    [
        (None, None, {'record_lane_owner': 'batch_live_v1'}, True, False),
        ('conversation', None, None, False, False),
        (None, 'session', {}, False, False),
        ('conversation', None, {'record_lane_owner': 'batch_live_v1'}, False, True),
        (None, 'session', None, True, True),
        ('conversation', None, {}, True, True),
    ],
)
def test_record_route_possible_matches_the_record_router_zero_read_gate(
    monkeypatch, conversation_id, recording_session_id, loaded, live_admission, possible
):
    policy = BatchUnitPolicy(batch_enabled=True, live_admission_enabled=live_admission)
    assert record_route_possible(conversation_id, recording_session_id, loaded, policy) is possible
    if possible:
        return
    # Whenever the predicate is false the record router returns before any store read.
    monkeypatch.setattr(
        'utils.batch_pipeline.live_upload.FirestoreStore', lambda *_: pytest.fail('record router read Firestore')
    )
    routed = asyncio.run(
        registered_record_response(
            uid=OWNER,
            conversation_id=conversation_id,
            content_id='content',
            paths=[],
            source='omi',
            client_device_id='device',
            recording_session_id=recording_session_id,
            loaded_conversation=loaded,
            policy=policy,
        )
    )
    assert routed is None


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
    response = _post(client, conversation_id='conversation')
    assert response.status_code == 503, response.text
    assert response.json()['code'] == 'sync_batch_unavailable'
    assert calls == []


def test_go_pinned_recording_session_wal_is_refused_while_the_record_router_would_resolve_it(client, monkeypatch):
    policy = BatchUnitPolicy(batch_enabled=True, live_admission_enabled=True)
    calls = _pinned_router(monkeypatch, policy, {})
    response = _post(client, recording_session_id='session')
    assert response.status_code == 503, response.text
    assert response.json()['code'] == 'sync_batch_unavailable'
    assert calls == []


@pytest.mark.parametrize('params', [{}, {'conversation_id': 'conversation'}, {'recording_session_id': 'session'}])
def test_go_pinned_ordinary_upload_still_reaches_go_admission(client, monkeypatch, params):
    calls = _pinned_router(monkeypatch, BatchUnitPolicy(batch_enabled=True), {})
    response = _post(client, **params)
    assert response.status_code == 202, response.text
    assert len(calls) == 1 and calls[0]['routing_pin'] == EnginePin('go', 1)
