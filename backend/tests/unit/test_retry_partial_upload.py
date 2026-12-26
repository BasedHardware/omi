"""A retry may request processing, never claim release of the local original."""

from unittest.mock import AsyncMock

import pytest

from config.record_audio import record_identity
from tests.unit.test_missing_record_job_retry import NOW, SESSION, HEADER, stalled  # noqa: F401
from tests.unit.test_record_wal_handoff import UID, CID, ROW_PATH, world  # noqa: F401
from utils.batch_pipeline import retry_partial_upload as repair

KEY = record_identity(UID, CID)[0]
FLAG = 'SYNC_RECORD_RETRY_PARTIAL_KEY'


@pytest.mark.parametrize('setting', ['', '*', KEY.upper(), KEY + ',' + KEY, ' ' + KEY, KEY[:-1], 'b' * 64])
async def test_unselected_keeps_the_existing_wait(stalled, monkeypatch, setting):
    monkeypatch.setenv(FLAG, setting)
    attempt = AsyncMock()
    monkeypatch.setattr(repair, 'attempt', attempt)
    response = await stalled.upload(
        recording_session_id=SESSION, audio_end_seconds=NOW.timestamp() - 7200, before_coverage=AsyncMock()
    )
    assert response.status_code == 503 and response.headers[HEADER] == 'missing-jobs-v1'
    attempt.assert_not_awaited()


@pytest.mark.parametrize('veto', [None, 'wrong_session', 'closed', 'absent_archive', 'recent', 'locked'])
async def test_only_matched_expired_upload_after_archival(stalled, monkeypatch, veto):
    monkeypatch.setenv(FLAG, KEY)
    order = []

    async def archive(*, verified_cid):
        assert verified_cid == CID
        order.append('archived')

    async def schedule(store, uid, cid, sid, source, device, content, paths, *, continuation):
        assert not continuation
        assert (uid, cid, sid, source, device) == (UID, CID, SESSION, 'omi', 'synthetic-device')
        order.append('attempt')

    monkeypatch.setattr(repair, 'attempt', schedule)
    row = stalled.client.rows[ROW_PATH]
    if veto == 'closed':
        row['server_batch_audio_closed'] = True
    if veto == 'locked':
        row['is_locked'] = True
    result = await stalled.upload(
        recording_session_id='not-bound' if veto == 'wrong_session' else SESSION,
        audio_end_seconds=NOW.timestamp() - (30 if veto == 'recent' else 7200),
        before_coverage=None if veto == 'absent_archive' else archive,
    )
    assert result.status_code in (409, 503)
    if veto:
        assert 'attempt' not in order
    else:
        assert order == ['archived', 'attempt']
        assert result.status_code == 503 and result.headers[HEADER] == 'missing-jobs-v1'


@pytest.mark.parametrize(
    'setting', ['RECORD_TOKEN_LEASE_MODE', 'RECORD_WAL_HANDOFF_ENABLED', 'RECORD_AUDIO_PARTIAL_ENABLED']
)
def test_conflicting_owners_or_disabled_processing_disable_trial(monkeypatch, setting):
    monkeypatch.setenv(FLAG, KEY)
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'off')
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    monkeypatch.setenv('RECORD_AUDIO_PARTIAL_ENABLED', 'true')
    assert repair._permitted(KEY)
    monkeypatch.setenv(
        setting,
        {
            'RECORD_TOKEN_LEASE_MODE': 'serve',
            'RECORD_AUDIO_PARTIAL_ENABLED': 'false',
            'RECORD_WAL_HANDOFF_ENABLED': 'true',
        }[setting],
    )
    assert not repair._permitted(KEY)


@pytest.mark.parametrize('enabled', [False, True])
async def test_recovered_record_keeps_phone_custody_and_only_routes_subsequent_audio_when_selected(
    stalled, monkeypatch, enabled
):
    monkeypatch.setenv(FLAG, KEY if enabled else '')
    row = stalled.client.rows[ROW_PATH]
    row.update(
        status='completed',
        record_upload_revision=1,
        finished_at=NOW,
        server_batch_audio_received=True,
        record_retry_partial={'version': 1, 'proof_sha256': 'c' * 64},
        record_audio_partial={
            'version': 1,
            'reason': 'tail_lost_or_unproven',
            'upload_revision': 1,
            'finished_at': NOW,
        },
    )
    attempt = AsyncMock()
    monkeypatch.setattr(repair, 'attempt', attempt)
    response = await stalled.upload(
        recording_session_id=SESSION, audio_end_seconds=NOW.timestamp() - 7200, before_coverage=AsyncMock()
    )
    assert response.status_code == 503 and response.headers[HEADER] == 'missing-jobs-v1'
    if enabled:
        attempt.assert_awaited_once()
        assert attempt.await_args.kwargs == {'continuation': True}
    else:
        attempt.assert_not_awaited()
