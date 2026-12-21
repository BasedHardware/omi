"""A record refusal cannot grant custody just because time passed."""

import ast
import json
import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from tests.unit.test_record_wal_handoff import ROW_PATH, UID, world  # noqa: F401
from utils.batch_pipeline import live_upload as live
from utils.batch_pipeline.intake import durable_status

ROOT = Path(__file__).resolve().parents[2]


def test_no_bare_upload_503_constructors():
    for path in (
        'utils/batch_pipeline/live_upload.py',
        'utils/batch_pipeline/intake.py',
        'utils/batch_pipeline/intake_support.py',
        'utils/sync/record_token_lease.py',
        'routers/sync.py',
    ):
        tree = ast.parse((ROOT / path).read_text())
        for fn in tree.body:
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if path == 'routers/sync.py' and fn.name not in {
                'sync_local_files_v2',
                'check_sync_retry',
                '_renew_custody_lease',
                'record_sync_capture_end',
                'create_sync_capture_manifest',
            }:
                continue
            for call in ast.walk(fn):
                if not isinstance(call, ast.Call):
                    continue
                kwargs = {kw.arg: kw.value for kw in call.keywords}
                code = kwargs.get('status_code', call.args[0] if call.args else None)
                if isinstance(code, ast.Constant) and code.value == 503:
                    assert 'headers' in kwargs and 'Retry-After' in ast.unparse(kwargs['headers']), (path, call.lineno)


def test_new_wait_reasons_require_an_explicit_exit_policy():
    reason = live.RecordUploadWait
    discovery = {
        reason.TARGET_UNRESOLVED,
        reason.RESERVATION_PENDING,
        reason.OWNER_CLAIM_RACED,
        reason.RECORD_JOBS_MISSING,
    }
    assert set(reason) == discovery | live._WAIT_FAILURES | live._BOUNDED_WAITS


@pytest.mark.parametrize('reason', sorted(live._BOUNDED_WAITS))
async def test_every_stale_mismatch_exits_without_automatic_reownership(monkeypatch, reason):
    monkeypatch.setattr(live, '_registered_record_response', AsyncMock(return_value=live._pending(reason)))
    for end in (None, 0, float('nan'), time.time() + 100, time.time() - 3590):
        response = await live.registered_record_response(audio_end_seconds=end)
        assert response.status_code == 503 and response.headers['Retry-After'] == '30'
    response = await live.registered_record_response(audio_end_seconds=time.time() - 3600)
    assert response.status_code == 409 and json.loads(response.body)['retryable'] is False


async def test_expired_record_uses_one_durable_original_receipt_even_when_normal_handoff_is_off(world, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    end = time.time() - 3601
    response = await world.upload(audio_end_seconds=end)
    assert response.status_code == 202
    job = json.loads(response.body)['job_id']
    assert durable_status(world.store, UID, job)['status'] == 'processing'
    assert len(world.rows('wal_obligations')) == len(world.bucket.rows) == 2
    attempts = world.bucket.attempts
    assert json.loads((await world.upload(audio_end_seconds=end)).body)['job_id'] == job
    assert world.bucket.attempts == attempts
    assert not world.rows('jobs') and not world.rows('queues')


@pytest.mark.parametrize(
    'change',
    [
        {'deleted': True},
        {'sync_merged_into': 'another'},
        {'private_cloud_sync_enabled': False},
        {'client_device_id': 'other'},
        {'source': 'other'},
        {'uses_custom_stt': True},
    ],
)
async def test_expiry_cannot_override_owner_or_privacy(world, change):
    world.client.rows[ROW_PATH] = {**world.client.rows[ROW_PATH], **change}
    response = await world.upload(audio_end_seconds=time.time() - 3601)
    assert response.status_code == 409
    assert not world.bucket.rows and not world.rows('wal_handoffs')


async def test_interrupted_storage_never_becomes_a_receipt(world):
    world.bucket.fail_at = 2
    response = await world.upload(audio_end_seconds=time.time() - 3601)
    assert response.status_code == 503 and response.headers['retry-after'] == '30'
    assert not world.rows('wal_files') and not world.rows('wal_obligations')


@pytest.mark.parametrize('kwargs', [{'recording_session_id': 'wrong'}, {'coverage_recovery_handle': 'invalid'}])
async def test_age_cannot_authorize_a_mismatched_session_or_grant(world, kwargs):
    response = await world.upload(audio_end_seconds=time.time() - 3601, **kwargs)
    assert response.status_code == 409
    assert not world.bucket.rows and not world.rows('wal_handoffs')


async def test_expired_go_replay_cannot_open_python_custody(world, monkeypatch):
    replay = AsyncMock(return_value=live._pending(live.RecordUploadWait.AUDIO_COVERAGE_UNPROVEN))
    monkeypatch.setattr(live, '_external_replay', replay)
    response = await world.upload(audio_end_seconds=time.time() - 3601, replay_pin=object())
    assert response.status_code == 409
    replay.assert_awaited_once()
    assert not world.bucket.rows and not world.rows('wal_handoffs')
