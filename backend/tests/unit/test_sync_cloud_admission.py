from unittest.mock import AsyncMock, Mock

import pytest

from fastapi.responses import JSONResponse
from routers import sync
from tests.unit.test_sync_capture_time_skew import client, _default_skew, _filename  # noqa: F401
from utils.transcription_allowance import TranscriptionAllowance


@pytest.mark.parametrize(
    'phone,reason,status',
    [
        ('1', 'plan_allowance_exhausted', 202),
        (None, 'plan_allowance_exhausted', 429),
        ('0', 'plan_allowance_exhausted', 429),
        ('', 'plan_allowance_exhausted', 429),
        (' 1 ', 'plan_allowance_exhausted', 202),
        (None, 'subscription_inactive', 429),
        ('1', 'allowance_unavailable', 503),
        ('1', 'usage_invalid', 503),
    ],
)
def test_refusal_precedes_staging_and_custody(client, monkeypatch, tmp_path, phone, reason, status):
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    resolve = Mock(return_value=TranscriptionAllowance('on_device', 0, reason))
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', resolve)
    begin, stage, archive = AsyncMock(), Mock(), Mock()
    monkeypatch.setattr(sync.custody_lease, 'begin_upload', begin)
    monkeypatch.setattr(sync, '_retrieve_file_paths_v2', stage)
    monkeypatch.setattr(sync, 'archive_mobile_batch_raw_files', archive)
    response = client.post(
        '/v2/sync-local-files',
        headers={} if phone is None else {'X-Omi-Phone-First': phone},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.status_code == status, response.text
    assert 'X-Omi-Rate-Limit-Reason' not in response.headers
    if status == 202:
        assert response.json() == {'status': 'kept_on_device', 'reason_code': 'keep_on_device'}
    elif status == 429:
        assert response.headers['Retry-After'] == '86400'
        assert response.json() == {
            'code': 'cloud_admission_refused',
            'detail': 'Transcription for this plan runs on the phone; local audio was not consumed',
        }
    else:
        assert int(response.headers['Retry-After']) > 0
        assert response.json() == {'code': 'allowance_unavailable'}
    resolve.assert_called_once()
    begin.assert_not_called()
    stage.assert_not_called()
    archive.assert_not_called()
    sync.create_sync_job.assert_not_called()
    assert not (tmp_path / 'syncing').exists()


@pytest.mark.parametrize(
    'gate,single,first,reason,lock',
    [
        (None, True, False, 'plan_allowance_exhausted', True),
        ('false', True, False, 'allowance_unavailable', False),
        ('false', False, False, 'usage_invalid', False),
        ('false', False, False, 'plan_allowance_exhausted', True),
        ('false', False, True, 'plan_allowance_exhausted', False),
        ('true', False, False, 'plan_within_allowance', False),
    ],
)
def test_batch_handoff_preserves_lock_and_lookup_policy(client, monkeypatch, gate, single, first, reason, lock):
    if gate is None:
        monkeypatch.delenv('CLOUD_ADMISSION_GATE_ENABLED', raising=False)
    else:
        monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', gate)
    wrapper = Mock(return_value=first)
    managed = reason == 'plan_within_allowance'
    resolve = Mock(
        return_value=TranscriptionAllowance('managed' if managed else 'on_device', 1 if managed else 0, reason)
    )
    accept = AsyncMock(return_value=JSONResponse(status_code=202, content={'job_id': 'batch'}))
    monkeypatch.setattr(sync, 'lever_enabled', lambda *args: single)
    monkeypatch.setattr(sync, 'has_transcription_credits', wrapper)
    monkeypatch.setattr(sync, 'resolve_transcription_allowance', resolve)
    monkeypatch.setattr(sync, 'registered_record_response', AsyncMock(return_value=sync.RecordUploadRoute.BATCH))
    monkeypatch.setattr(sync, 'accept_batch_upload', accept)
    response = client.post(
        '/v2/sync-local-files',
        headers={'X-Omi-Phone-First': '1'},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.status_code == 202 and response.json() == {'job_id': 'batch'}
    assert accept.await_args.kwargs['should_lock'] is lock
    assert wrapper.call_count == int(gate != 'true' and not single)
    assert resolve.call_count == int(gate == 'true' or single or not first)


def test_enrolled_free_user_with_failed_receipt_is_refused_not_replayed(client, monkeypatch):
    """The gate runs before the receipt lookup, so a FAILED earlier receipt never reaches an enrolled
    free user; the phone gets kept_on_device and stops looping on the old failure."""
    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    monkeypatch.setattr(
        sync,
        'resolve_transcription_allowance',
        Mock(return_value=TranscriptionAllowance('on_device', 0, 'plan_allowance_exhausted')),
    )
    ledger = Mock(return_value={'status': 'failed', 'engine': 'go'})
    monkeypatch.setattr(sync.legacy_dark, 'read_ledger_row', ledger)
    monkeypatch.setattr(sync, '_retrieve_file_paths_v2', Mock())
    response = client.post(
        '/v2/sync-local-files',
        headers={'X-Omi-Phone-First': '1'},
        files=[('files', (_filename(-10), bytes(32), 'application/octet-stream'))],
    )
    assert response.status_code == 202 and response.json()['status'] == 'kept_on_device'
    ledger.assert_not_called()
