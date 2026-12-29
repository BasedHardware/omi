"""Receipt authority comes from custody evidence, never an empty transcript."""

import json

import pytest

from models.sync_job_status import SyncJobStatusResponse, SyncLocalFilesResultResponse
from utils.batch_pipeline.intake_support import completed_disposition, status_receipt
from utils.capture.batch_coverage import covered_response


def test_receipt_preserves_released_upload_fields():
    body = json.loads(covered_response().body)
    assert SyncLocalFilesResultResponse.model_validate(body).audio_disposition == 'covered'
    assert body.pop('audio_disposition') == 'covered'
    assert body == dict(
        new_memories=[], updated_memories=[], failed_segments=0, total_segments=0, errors=[], outcome='success'
    )
    assert SyncLocalFilesResultResponse.model_validate(body).audio_disposition is None


@pytest.mark.parametrize('value', ['stored', 'covered', 'silence_proved', 'unproved'])
def test_job_wire_preserves_explicit_disposition(value):
    status = {'job_id': 'job', 'status': 'completed', 'audio_disposition': value}
    assert SyncJobStatusResponse.model_validate(status_receipt(status)).audio_disposition == value


def test_empty_completion_requires_positive_silence_for_every_unit():
    silent = {'state': 'committed', 'intake_vad_speech_seconds': 0.0, 'result': {'outcome': 'silence'}}
    empty = {'outcome': 'expected_silence'}
    assert completed_disposition(empty, [silent, silent]) == 'silence_proved'
    for sibling in [
        {},
        {**silent, 'state': 'leased'},
        {**silent, 'intake_vad_speech_seconds': 1},
        {**silent, 'result': {'outcome': 'no_recoverable_speech'}},
    ]:
        assert completed_disposition(empty, [silent, sibling]) == 'unproved'
    assert completed_disposition(empty, []) == 'unproved'
    assert completed_disposition({'speech_detected_no_text': True}, [silent]) == 'unproved'
    assert completed_disposition({'new_memories': ['c']}, [silent]) is None


def test_legacy_empty_status_is_unproved_without_mutating_the_ledger():
    status = {'job_id': 'job', 'status': 'completed', 'result': {}}
    assert status_receipt(status)['audio_disposition'] == 'unproved'
    assert 'audio_disposition' not in status
    for result in [{'updated_memories': ['c']}, {'audio_disposition': 'stored'}]:
        assert 'audio_disposition' not in status_receipt({**status, 'result': result})


def test_user_deletion_is_terminal_without_audio_proof():
    from utils.sync.deleted_conversation import deleted_conversation_result

    result = deleted_conversation_result(2)
    assert SyncLocalFilesResultResponse(**result).reason_code == 'conversation_deleted'
    assert completed_disposition(result, []) is None
    for status in [{'result': result}, {'reason_code': 'conversation_deleted', 'result': {}}]:
        assert 'audio_disposition' not in status_receipt({'status': 'completed', **status})
