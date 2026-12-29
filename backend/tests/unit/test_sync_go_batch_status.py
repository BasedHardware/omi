"""Go-pinned polling reads the authenticated owner's materialized ledger view."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from database import _client
from routers import sync
from utils.sync import go_batch_status

JOB = 'bp_go_upload'
UID = 'owner'
VIEW = {
    'status': 'completed',
    'lane': 'backfill',
    'total_files': 2,
    'total_segments': 2,
    'processed_segments': 2,
    'successful_segments': 2,
    'failed_segments': 0,
    'poll_after_ms': 0,
    'result': {'new_memories': ['new'], 'updated_memories': ['updated'], 'total_segments': 2},
}


@pytest.fixture
def ledger(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    row = {
        'job_id': JOB,
        'engine': 'go',
        'engine_epoch': 3,
        'status': 'completed',
        'batch_go': {'status': VIEW},
    }
    client = Mock()
    monkeypatch.setattr('google.cloud.firestore_v1.transactional', lambda fn: fn)
    monkeypatch.setattr(go_batch_status, '_go_poll_privacy_blocked', lambda *_: False)
    user = client.collection.return_value.document
    query = user.return_value.collection.return_value.where
    get = query.return_value.limit.return_value.get
    get.return_value = [SimpleNamespace(to_dict=lambda: row)]
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: client)

    def forbidden(*_args, **_kwargs):
        pytest.fail('Go handle fell through to a Python status store')

    monkeypatch.setattr(sync, 'get_durable_job_status', forbidden)
    monkeypatch.setattr(sync, 'get_sync_job', forbidden)
    return row, user, query, get


def test_go_poll_reads_the_authenticated_ledger_in_one_snapshot(ledger):
    _, user, query, get = ledger
    response = sync._read_sync_job_status(JOB, UID, None)

    assert response == {'job_id': JOB, **VIEW}
    user.assert_called_once_with(UID)
    field_filter = query.call_args.kwargs['filter']
    assert (field_filter.field_path, field_filter.op_string, field_filter.value) == ('job_id', '==', JOB)
    assert get.call_args.kwargs['timeout'] == 5.0
    assert 'transaction' in get.call_args.kwargs


def test_go_poll_missing_wrong_owner_or_unpinned_row_is_not_found(ledger):
    row, _, _, get = ledger
    row.pop('engine')
    with pytest.raises(HTTPException) as missing_pin:
        sync._read_sync_job_status(JOB, UID, None)
    assert missing_pin.value.status_code == 404

    get.return_value = []
    with pytest.raises(HTTPException) as wrong_owner:
        sync._read_sync_job_status(JOB, 'other owner', None)
    assert wrong_owner.value.status_code == 404


def test_go_poll_never_returns_a_cancelled_or_privacy_blocked_result(ledger):
    row, _, _, _ = ledger
    row['status'] = 'owner_cancelled'
    cancelled = sync._read_sync_job_status(JOB, UID, None)
    assert cancelled['status'] == 'failed'
    assert cancelled['reason_code'] == 'owner_cancelled'
    assert cancelled['result'] is None
    assert cancelled['failed_segments'] == 2

    row['status'] = 'completed'
    row['batch_go']['privacy_blocked'] = True
    blocked = sync._read_sync_job_status(JOB, UID, None)
    assert blocked.status_code == 409
    assert b'new_memories' not in blocked.body


def test_go_poll_keeps_legacy_artifact_retry_and_frame_experiment(ledger, monkeypatch):
    row, _, _, _ = ledger
    view = {
        **VIEW,
        'status': 'failed',
        'reason_code': 'batch_artifact_missing',
        'result': {**VIEW['result'], 'frame_outcomes_v1': []},
    }
    row['batch_go']['status'] = view
    monkeypatch.setattr(go_batch_status, 'experiment', lambda *_: False)
    legacy = sync._read_sync_job_status(JOB, UID, None)
    assert legacy['status'] == 'processing'
    assert legacy['poll_after_ms'] == 300000
    assert 'frame_outcomes_v1' not in legacy['result']

    monkeypatch.setattr(go_batch_status, 'experiment', lambda *_: True)
    capable = sync._read_sync_job_status(JOB, UID, '1')
    assert capable['status'] == 'failed'
    assert capable['result']['frame_outcomes_v1'] == []


def test_go_completed_verdict_survives_disabled_frame_outcomes(ledger, monkeypatch):
    row, _, _, _ = ledger
    row['batch_go']['status'] = {
        **VIEW,
        'result': {**VIEW['result'], 'frame_outcomes_v1': [], 'speech_detected_no_text': True},
    }
    monkeypatch.setattr(go_batch_status, 'experiment', lambda *_: False)

    result = sync._read_sync_job_status(JOB, UID, None)['result']

    assert result == {**VIEW['result'], 'speech_detected_no_text': True}


def test_python_handles_do_not_access_go_status(monkeypatch):
    read = Mock(side_effect=AssertionError('Go ledger lookup on Python handle'))
    legacy = Mock(return_value={'status': 'processing'})
    monkeypatch.setattr(go_batch_status, '_go_status_ledger_row', read)
    monkeypatch.setattr(sync, 'get_durable_job_status', legacy)

    assert sync._read_sync_job_status('bp_python_upload', UID, None) == {'status': 'processing'}
    legacy.assert_called_once_with('bp_python_upload', UID)
    read.assert_not_called()


def test_go_poll_redacts_when_current_authority_denies(ledger, monkeypatch):
    monkeypatch.setattr(go_batch_status, '_go_poll_privacy_blocked', lambda *_: True)
    blocked = sync._read_sync_job_status(JOB, UID, None)
    assert blocked.status_code == 409
    assert b'new_memories' not in blocked.body


@pytest.mark.parametrize('proof', ['stored', 'covered', 'silence_proved', 'unproved'])
def test_go_empty_completion_keeps_its_disposition(ledger, proof):
    row, *_ = ledger
    for fields in [{'audio_disposition': proof, 'result': {}}, {'result': {'audio_disposition': proof}}]:
        row['batch_go']['status'] = {**VIEW, **fields}
        assert sync.status_receipt(sync._read_sync_job_status(JOB, UID, None)) == {'job_id': JOB, **VIEW, **fields}


def test_session_poll_preserves_worker_proof_and_deletion(monkeypatch):
    from utils.batch_pipeline import go_session

    job = 'bp_go_' + 'a' * 64
    monkeypatch.setattr(sync, 'admit_sync_job_poll', lambda uid: True)
    for fields in [{'audio_disposition': 'silence_proved'}, {'reason_code': 'conversation_deleted'}]:
        answer = {'job_id': job, 'status': 'completed', 'result': {}, **fields}
        monkeypatch.setattr(go_session, 'status', Mock(return_value={**answer, 'reopenable': False}))
        assert sync.get_sync_job_status(job, uid=UID, x_omi_custody_repair_protocol=None) == answer
