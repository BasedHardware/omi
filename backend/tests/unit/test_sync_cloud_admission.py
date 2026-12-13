from unittest.mock import AsyncMock, Mock

import pytest

from routers import sync
from tests.unit.test_sync_capture_time_skew import client, _default_skew, _filename  # noqa: F401
from utils.transcription_allowance import TranscriptionAllowance


@pytest.mark.parametrize(
    'phone,enabled,reason,status',
    [
        ('1', None, 'plan_allowance_exhausted', 202),
        (None, None, 'plan_allowance_exhausted', 429),
        ('0', None, 'plan_allowance_exhausted', 429),
        ('', None, 'plan_allowance_exhausted', 429),
        ('1', 'off', 'plan_allowance_exhausted', 429),
        (None, 'off', 'subscription_inactive', 429),
        ('1', None, 'allowance_unavailable', 503),
        ('1', 'off', 'usage_invalid', 503),
    ],
)
def test_refusal_precedes_staging_and_custody(client, monkeypatch, tmp_path, phone, enabled, reason, status):
    switch = 'CLOUD_ADMISSION_REFUSE_UNENTITLED_ENABLED'
    if enabled is None:
        monkeypatch.delenv(switch, raising=False)
    else:
        monkeypatch.setenv(switch, enabled)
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
