"""Go-pinned Record WAL replay: mismatch causes, terminal privacy and completed-Python proof."""

import json
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.responses import JSONResponse

from config import go_batch
from config.policy import BatchUnitPolicy
from config.record_audio import record_identity
from config.record_wal_duplicate import MERGE_TARGET_FIELD
from database import batch_engine_pin as pins
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_store import FirestoreStore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import go_session, intake, live_upload
from utils.batch_pipeline.audio import audio_unit
from utils.sync import capture_receipt_telemetry
from utils.sync.upload_response_attribution import attribute

UID, CID = 'synthetic', 'target'
PIN = pins.EnginePin('go', 3)
UNIT = audio_unit(1700000000, bytes(32000))
CONTENT, SEGMENT = record_identity(UID, CID)
TARGET_KEY = ('users', UID, 'conversations', CID)
OWNER_KEY = ('batch_pipeline_dev_owners', privacy_owner_key(UID))
CANONICAL_KEY = ('users', UID, 'sync_content_ledger_dev', CONTENT)
WAL_KEY = ('users', UID, 'sync_content_ledger_dev', 'wal')
TARGET = dict(
    record_lane_owner='batch_live_v1',
    client_device_id='device',
    private_cloud_sync_enabled=True,
    source='omi',
    started_at=datetime.fromtimestamp(UNIT.capture_at, timezone.utc),
    language='en',
    record_audio_closed=True,
    record_upload_revision=2,
    status='completed',
)
OWNER = dict(batch_engine='go', batch_engine_epoch=3, go_batch_external=True)
# A Go native_record fence on the recording's content key routes a Go-pinned upload to the replay.
GO_FENCE = dict(engine='go', kind='native_record', status='go_session_receipt', engine_epoch=3)


class SyntheticStore(FirestoreStore):
    def run_read_only(self, body, *, deadline=None):
        return self.run(body)


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('GO_BATCH_RECORD_WAL_ROUTE', 'on')
    monkeypatch.setenv('GO_BATCH_EXTERNAL_RECORD_SETTLEMENT_ENABLED', 'true')
    monkeypatch.setattr(go_batch, 'production_session_cohort', lambda: True)
    monkeypatch.setattr(go_batch, 'runtime_percent', lambda *a, **kw: 100)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode.DARK)
    monkeypatch.setattr(go_session, 'status', lambda *a: pytest.fail('no Go status for these records'))


def _world(monkeypatch, *, target=None, python_completed=False, rows=None):
    data: dict[tuple[str, ...], dict[str, Any]] = {
        ('users', UID): {'private_cloud_sync_enabled': True},
        TARGET_KEY: dict(TARGET, **(target or {})),
        OWNER_KEY: dict(OWNER),
    }
    if not python_completed:
        data[CANONICAL_KEY] = dict(GO_FENCE)
    if python_completed:
        data[('batch_pipeline_dev_intakes', 'bp_' + CONTENT)] = dict(
            owner_id=UID,
            conversation_id=CID,
            content_id=CONTENT,
            segment_ids=[SEGMENT],
            total_files=1,
            lane='fresh',
        )
        data[CANONICAL_KEY] = dict(
            job_id='bp_' + CONTENT,
            dispatch_protocol='batch_v1',
            status='completed',
            result=dict(new_memories=[CID], updated_memories=[], total_segments=1, failed_segments=0, errors=[]),
        )
        data[('batch_pipeline_dev_jobs', SEGMENT)] = dict(
            owner_id=UID, conversation_id=CID, privacy_generation=0, record_content_id=CONTENT, state='committed'
        )
    data.update(rows or {})
    client = StrictFirestore(data)
    store = SyntheticStore('batch_pipeline_dev', firestore_client=client)
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda namespace: store)
    return client


async def _replay(client, **overrides) -> Any:
    args: dict[str, Any] = dict(
        uid=UID,
        conversation_id=CID,
        content_id='wal',
        paths=['one'],
        source='omi',
        client_device_id='device',
        loaded_conversation=client.rows[TARGET_KEY],
        replay_pin=PIN,
        policy=BatchUnitPolicy(batch_enabled=True),
    )
    args.update(overrides)
    return await live_upload.registered_record_response(**args)


def _cause_count(cause):
    return live_upload.REPLAY_MISMATCHES.labels(cause)._value.get()


def _no_writes(client):
    return not any(tx.sets for tx in client.transactions)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'cause, target, owner, overrides',
    [
        ('caller_owner', {}, {}, {'loaded_conversation': {'record_lane_owner': 'batch_sync_v1'}}),
        ('caller_target', {}, {}, {'conversation_id': None}),
        ('caller_byok', {}, {}, {'byok_enabled': True}),
        ('pin_not_external', {}, {'go_batch_external': False}, {}),
        ('pin_changed', {}, {'batch_engine_epoch': 4}, {}),
        ('lane_owner', {'record_lane_owner': 'batch_sync_v1'}, {}, {'loaded_conversation': TARGET}),
        ('source', {'source': 'friend'}, {}, {}),
        ('device', {'client_device_id': 'other'}, {}, {}),
    ],
)
async def test_owner_context_mismatch_names_its_cause(monkeypatch, enabled, cause, target, owner, overrides):
    client = _world(monkeypatch, target=target, rows={OWNER_KEY: dict(OWNER, **owner)})
    before = _cause_count(cause)
    response = await _replay(client, **overrides)
    assert response.status_code == 503
    assert json.loads(response.body)['code'] == 'record_capture_pending'
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR) == ('owner_context_mismatch', cause, '-')
    assert _cause_count(cause) == before + 1
    assert _no_writes(client)


@pytest.mark.asyncio
@pytest.mark.parametrize('stored', [None, {}, {'recording_session_id': 'rotated'}], ids=['unset', 'empty', 'rotated'])
async def test_client_session_never_gates_replay_like_the_python_path(monkeypatch, enabled, stored):
    # SCA-9435: most live rows never carry external_data.recording_session_id and a
    # continuation can rotate it; the replay must reach the byte-bound proof instead.
    client = _world(monkeypatch, target={} if stored is None else {'external_data': stored})
    before = {cause: _cause_count(cause.value) for cause in live_upload.ReplayMismatch}
    response = await _replay(client, recording_session_id='client-session')
    assert response.status_code == 503
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR)[:2] == ('audio_coverage_unproven', 'coverage')
    assert response.coverage_wait_conversation == CID
    assert {cause: _cause_count(cause.value) for cause in live_upload.ReplayMismatch} == before
    assert _no_writes(client)


@pytest.mark.asyncio
async def test_no_device_on_either_side_matches_like_the_python_path(monkeypatch, enabled):
    client = _world(monkeypatch, target={'client_device_id': None})
    response = await _replay(client, client_device_id=None)
    assert response.status_code == 503
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR)[:2] == ('audio_coverage_unproven', 'coverage')
    assert response.coverage_wait_conversation == CID
    assert _no_writes(client)


@pytest.mark.asyncio
@pytest.mark.parametrize('verified', [False, True])
async def test_retained_merge_donor_waits_on_coverage_like_python(monkeypatch, enabled, verified):
    client = _world(
        monkeypatch,
        target={'deleted': True, 'sync_merged_into': 'kept', MERGE_TARGET_FIELD: 'kept'},
        rows={('users', UID, 'conversations', 'kept'): dict(TARGET)},
    )
    monkeypatch.setattr(live_upload, 'verify_coverage_recovery_handle', lambda *a: verified)
    response = await _replay(client, coverage_recovery_handle='grant')
    assert response.status_code == 503
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR)[0] == 'audio_coverage_unproven'
    assert (response.headers.get(live_upload.RECOVERY_HEADER) == 'retain') is verified
    assert _no_writes(client)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'target, rows',
    [
        ({}, {('users', UID, 'deleted_conversations', CID): {'deleted': True}}),
        ({'private_cloud_sync_enabled': False}, {}),
        ({'private_cloud_sync_enabled': None}, {}),
        ({'uses_custom_stt': True}, {}),
        ({}, {('users', UID): {'private_cloud_sync_enabled': False}}),
    ],
    ids=['tombstone', 'record_sync_off', 'record_sync_unset', 'custom_stt', 'account_sync_off'],
)
async def test_privacy_refusal_is_paced_and_attributed(monkeypatch, enabled, target, rows):
    # Shipped Flutter clients retry 409 unpaced; keep paced 503 record_capture_pending
    # attributed to cause=privacy_blocked until clients handle 409 terminally (#28256).
    client = _world(monkeypatch, target=target, rows=rows)
    before = _cause_count('privacy_blocked')
    response = await _replay(client)
    assert response.status_code == 503
    assert json.loads(response.body)['code'] == 'record_capture_pending'
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR) == (
        'owner_context_mismatch',
        'privacy_blocked',
        '-',
    )
    assert _cause_count('privacy_blocked') == before + 1
    assert _no_writes(client)


@pytest.mark.asyncio
@pytest.mark.parametrize('covered', [True, False])
async def test_completed_python_record_releases_a_proven_wal_read_only(monkeypatch, enabled, covered):
    # A rotated stored session (SCA-9435) does not gate the byte proof. Without a Go
    # fence this record settles on the Python path; force the replay's read-only proof.
    client = _world(monkeypatch, target={'external_data': {'recording_session_id': 'rotated'}}, python_completed=True)
    monkeypatch.setattr(live_upload, '_go_recording', lambda *a: True)
    calls = []
    memo = set()
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda store: 'artifacts')
    monkeypatch.setattr(live_upload, '_upload_identity', lambda paths: (1, 10))
    monkeypatch.setattr(live_upload, 'coverage_wait_memo_enabled', lambda: True)
    monkeypatch.setattr(live_upload, 'cached_coverage_wait', lambda key: key in memo)
    monkeypatch.setattr(live_upload, 'remember_coverage_wait', memo.add)

    def proof(paths, jobs, artifacts):
        calls.append([job['state'] for job in jobs])
        return covered

    monkeypatch.setattr(live_upload, '_covered', proof)
    response = await _replay(client, recording_session_id='client-session')
    assert calls == [['committed']]
    if covered:
        assert response.status_code == 202
        body = json.loads(response.body)
        assert body['job_id'] == 'bp_' + CONTENT and body['status'] == 'completed'
        assert not memo
    else:
        assert response.status_code == 503
        assert getattr(response, capture_receipt_telemetry.MARKER_ATTR)[:2] == ('audio_coverage_unproven', 'coverage')
        assert len(memo) == 1
        # The same bytes against the same units are not decoded again and report a coverage memo hit.
        memo_hits_before = live_upload.OMI_PIPELINE_RECORD_WAIT_MEMO_HITS_TOTAL.labels(memo='coverage')._value.get()
        second = await _replay(client)
        assert second.status_code == 503
        assert getattr(second, capture_receipt_telemetry.MARKER_ATTR) == ('audio_coverage_unproven', 'coverage', 'hit')
        assert json.loads(second.body)['retry_after_seconds'] == live_upload.coverage_wait_retry_after_seconds()
        assert (
            live_upload.OMI_PIPELINE_RECORD_WAIT_MEMO_HITS_TOTAL.labels(memo='coverage')._value.get()
            == memo_hits_before + 1
        )
        assert calls == [['committed']]
    # Read-only: no alias, intake, job or pin write.
    assert WAL_KEY not in client.rows
    assert _no_writes(client)


@pytest.mark.asyncio
@pytest.mark.parametrize('fault', ['incomplete', 'uncommitted', 'other_memory', 'raises'])
async def test_python_proof_needs_a_completed_canonical_record(monkeypatch, enabled, fault):
    client = _world(monkeypatch, python_completed=True)
    monkeypatch.setattr(live_upload, '_go_recording', lambda *a: True)
    if fault == 'incomplete':
        client.rows[CANONICAL_KEY]['status'] = 'processing'
    if fault == 'uncommitted':
        client.rows[('batch_pipeline_dev_jobs', SEGMENT)]['state'] = 'processing'
    if fault == 'other_memory':
        client.rows[CANONICAL_KEY]['result']['new_memories'] = ['elsewhere']
    monkeypatch.setattr(live_upload, 'artifacts_for', lambda store: 'artifacts')

    def proof(*args):
        if fault != 'raises':
            pytest.fail('no PCM proof without a completed canonical record')
        raise OSError('erased')

    monkeypatch.setattr(live_upload, '_covered', proof)
    response = await _replay(client)
    assert response.status_code == 503
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR)[:2] == ('audio_coverage_unproven', 'coverage')
    assert _no_writes(client)


@pytest.mark.asyncio
@pytest.mark.parametrize('fence', [None, CANONICAL_KEY, WAL_KEY], ids=['python_owned', 'go_record', 'go_wal'])
async def test_go_pin_routes_by_the_recordings_own_go_fence(monkeypatch, enabled, fence):
    rows: dict[tuple[str, ...], dict] = {CANONICAL_KEY: {}}
    if fence is not None:
        rows[fence] = dict(GO_FENCE)
    client = _world(monkeypatch, rows=rows)
    replay = AsyncMock(return_value=live_upload._pending(live_upload.RecordUploadWait.RECEIPT_STATUS_MISSING))
    python = AsyncMock(return_value=JSONResponse(status_code=202, content={}))
    monkeypatch.setattr(live_upload, '_external_replay', replay)
    monkeypatch.setattr(live_upload, '_answer_registered_upload', python)
    response = await _replay(client)
    if fence is None:
        replay.assert_not_awaited()
        assert response.status_code == 202
        # Gap fill would admit new record custody for a Go-pinned owner.
        assert python.await_args.kwargs['gap_fill'] is False
    else:
        python.assert_not_awaited()
        replay.assert_awaited_once()
        assert response.status_code == 503


@pytest.mark.asyncio
async def test_gap_fill_stays_off_for_a_go_pinned_python_record(monkeypatch, enabled):
    from utils.batch_pipeline import record_gap_fill, record_lease_append

    client = _world(monkeypatch, rows={CANONICAL_KEY: {}})
    monkeypatch.setattr(live_upload, 'gap_fill_enabled', lambda uid: True)
    monkeypatch.setattr(record_gap_fill, 'run_gap_fill', AsyncMock(side_effect=AssertionError('gap fill')))
    retain = AsyncMock(side_effect=AssertionError('retain_upload admits Python custody'))
    monkeypatch.setattr(record_lease_append, 'retain_upload', retain)
    rearm = AsyncMock(side_effect=AssertionError('rearm_partial wakes Python partial jobs'))
    monkeypatch.setattr(record_lease_append, 'rearm_partial', rearm)
    monkeypatch.setattr(live_upload.record_wal_handoff, 'handoff_enabled', lambda: False)
    monkeypatch.setattr(live_upload, '_external_replay', AsyncMock(side_effect=AssertionError('Go replay')))
    response = await _replay(client)
    assert response.status_code == 503
    assert getattr(response, capture_receipt_telemetry.MARKER_ATTR)[0] == 'record_jobs_missing'
    # A pinned upload already has an owner, even without a fresh admission
    # policy. Expiry ends this wait without opening gap fill or a new writer.
    expired = await _replay(client, policy=None, audio_end_seconds=1700000060)
    assert expired.status_code == 409
    assert json.loads(expired.body)['code'] == 'record_capture_conflict'
    assert attribute(expired) == ('409', 'record_capture_conflict', 'record_jobs_missing', '-')
    retain.assert_not_awaited()
    rearm.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', list(live_upload.RecordUploadWait))
async def test_expired_record_wait_keeps_its_bounded_cause_off_the_wire(monkeypatch, reason):
    pending = live_upload._pending(reason)
    monkeypatch.setattr(live_upload, '_registered_record_response', AsyncMock(return_value=pending))
    response = await live_upload.registered_record_response(uid=UID, replay_pin=PIN, audio_end_seconds=1)
    if reason in live_upload._WAIT_FAILURES:
        assert response is pending
        assert response.status_code == 503
        return
    assert attribute(response) == ('409', 'record_capture_conflict', reason.value, '-')
    assert json.loads(response.body) == {
        'code': 'record_capture_conflict',
        'detail': 'Retain local audio',
        'retryable': False,
    }
    assert 'retry-after' not in response.headers
