"""A record refusal cannot grant custody just because time passed."""

import ast
import json
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from database.batch_engine_pin import EnginePin
from tests.unit.test_record_wal_handoff import ROW_PATH, UID, world  # noqa: F401
from utils.batch_pipeline import live_upload as live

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
    assert set(reason) - live._BOUNDED_WAITS == {
        reason.ARTIFACT_LOOKUP_FAILED,
        reason.COVERAGE_CHECK_FAILED,
        reason.ALIAS_WRITE_FAILED,
        reason.RECEIPT_STATUS_READ_FAILED,
    }


async def test_only_fresh_admission_without_recorded_policy_resolves_policy(monkeypatch):
    resolve = Mock(return_value=object())
    route = AsyncMock(return_value=None)
    monkeypatch.setattr(live, 'resolve_batch_policy', resolve)
    monkeypatch.setattr(live, '_registered_record_response', route)

    recorded = object()
    await live.registered_record_response(uid='owner', policy=recorded)
    assert route.await_args.kwargs['policy'] is recorded
    await live.registered_record_response(uid='owner', replay_pin=object())
    assert route.await_args.kwargs['policy'] is None
    resolve.assert_not_called()

    await live.registered_record_response(uid='owner')
    resolve.assert_called_once_with('owner')
    assert route.await_args.kwargs['policy'] is resolve.return_value


@pytest.mark.parametrize('reason', sorted(live._BOUNDED_WAITS))
async def test_every_stale_mismatch_exits_without_automatic_reownership(monkeypatch, reason):
    monkeypatch.setattr(live, '_registered_record_response', AsyncMock(return_value=live._pending(reason)))
    now = time.time()
    monkeypatch.setattr(live, 'time', lambda: now)
    for end in (None, 0, float('nan'), now + 100, now - 3599):
        response = await live.registered_record_response(uid='owner', policy=object(), audio_end_seconds=end)
        assert response.status_code == 503
        header = response.headers['Retry-After']
        assert not header.isdecimal()  # legacy account-wide cooldown parser
        assert 25 < parsedate_to_datetime(header).timestamp() - time.time() <= 30
    response = await live.registered_record_response(uid='owner', policy=object(), audio_end_seconds=now - 3600)
    assert response.status_code == 409 and json.loads(response.body)['retryable'] is False


@pytest.mark.parametrize('enabled, settle, closed', [(False, False, True), (True, False, True), (True, True, False)])
async def test_expired_record_never_overrides_pins_or_creates_unsettleable_custody(
    world, monkeypatch, enabled, settle, closed
):
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', str(enabled).lower())
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', str(settle).lower())
    monkeypatch.setattr(live, 'gap_fill_enabled', lambda _: False)
    monkeypatch.setattr(live, 'remember_record_wait', lambda *_: None)
    world.client.rows[ROW_PATH] = {**world.client.rows[ROW_PATH], 'record_audio_closed': closed}
    response = await world.upload(audio_end_seconds=time.time() - 3601)
    assert response.status_code == 409
    assert not world.bucket.rows and not world.rows('wal_handoffs')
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


async def test_interrupted_storage_never_becomes_a_receipt(world, monkeypatch):
    monkeypatch.setenv('RECORD_WAL_HANDOFF_SETTLE_ENABLED', 'true')
    world.bucket.fail_at = 2
    response = await world.upload(audio_end_seconds=time.time() - 3601)
    assert response.status_code == 503 and response.headers['retry-after'].endswith(' GMT')
    assert not world.rows('wal_files') and not world.rows('wal_obligations')


@pytest.mark.parametrize('kwargs', [{'recording_session_id': 'wrong'}, {'coverage_recovery_handle': 'invalid'}])
async def test_age_cannot_authorize_a_mismatched_session_or_grant(world, kwargs):
    response = await world.upload(audio_end_seconds=time.time() - 3601, **kwargs)
    assert response.status_code == 409
    assert not world.bucket.rows and not world.rows('wal_handoffs')


async def test_expired_go_replay_cannot_open_python_custody(world, monkeypatch):
    # A Go account pin alone no longer implies a Go-owned recording.
    monkeypatch.setattr(world.store, 'run_read_only', world.store.run)
    world.client.rows['users', UID, 'sync_content_ledger_dev', 'synthetic-upload'] = {'engine': 'go'}
    replay = AsyncMock(return_value=live._pending(live.RecordUploadWait.AUDIO_COVERAGE_UNPROVEN))
    monkeypatch.setattr(live, '_external_replay', replay)
    response = await world.upload(audio_end_seconds=time.time() - 3601, replay_pin=EnginePin('go', 1))
    assert response.status_code == 409
    replay.assert_awaited_once()
    assert not world.bucket.rows and not world.rows('wal_handoffs')
