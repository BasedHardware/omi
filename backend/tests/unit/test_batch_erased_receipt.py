"""An upload receipt whose jobs were erased with their conversation (SCA-10632)."""

import asyncio
import hashlib
import json
from datetime import datetime, timezone

import pytest

from utils.batch_pipeline import erased_receipt, intake
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.upload_response_attribution import attribute

# cohort is requested by vad_intake.
from tests.unit.test_batch_pipeline_intake import cohort, one_unit, upload_arguments, vad_intake  # noqa: F401

UID = 'synthetic-owner'
LEDGER = ('content', f'{UID}/content')


def unit(index, content='content'):
    return hashlib.sha256(f'{content}:{index}'.encode()).hexdigest()


def marker(uid=UID):
    # Exactly what database.batch_pipeline_purge._write_erased_result retains.
    return {
        'owner_key': owner_key(uid),
        'capture_at': 990.0,
        'log_sequence': 1,
        'protocol_version': 1,
        'projection_state': 'erased',
        'previous_segment_id': None,
    }


def receipt(store, *, status='processing', units=1, **fields):
    store.rows[LEDGER] = {
        'status': status,
        'job_id': 'bp_first',
        'dispatch_protocol': 'batch_v1',
        'batch_pipeline': {'namespace': store.namespace, 'segment_ids': [unit(i) for i in range(units)]},
        **fields,
    }


COMPLETED = {
    'status': 'completed',
    'completed_at': datetime(2026, 12, 1, tzinfo=timezone.utc),
    'result': {
        'new_memories': ['live'],
        'updated_memories': [],
        'failed_segments': 0,
        'total_segments': 2,
        'errors': [],
        'outcome': 'success',
    },
}


def count(outcome):
    return erased_receipt.ORPHANED_RECEIPTS.labels(outcome)._value.get()


async def upload(**changes):
    response = await intake.accept_upload(**{**upload_arguments(), **changes}, decode=one_unit)
    return response, json.loads(bytes(response.body))


def assert_in_progress(response, body):
    assert response.status_code == 409
    assert body['code'] == 'sync_content_in_progress' and body['job_id'] == 'bp_first'


@pytest.mark.asyncio
@pytest.mark.parametrize('state', [{}, COMPLETED, {'status': 'partial'}])
async def test_erased_upload_is_refused_and_the_phone_keeps_its_file(vad_intake, state):
    store, _, classify, _ = vad_intake
    receipt(store, units=2, **state)
    store.rows['results', unit(1)] = marker()
    before, seen = dict(store.rows), count('erased')

    response, body = await upload()

    # Released apps park the file on this code and stop asking. A 200 or 202 could release their copy.
    assert response.status_code == 409 and body['code'] == 'sync_batch_privacy_blocked'
    assert 'job_id' not in body and 'x-omi-sync-disabled' not in response.headers
    assert attribute(response)[1:3] == ('sync_batch_privacy_blocked', 'conversation_deleted')
    assert store.rows == before and count('erased') == seen + 1
    classify.assert_not_called()


@pytest.mark.asyncio
async def test_same_audio_under_another_conversation_is_not_transcribed_after_a_deletion(vad_intake):
    store, _, classify, _ = vad_intake
    receipt(store)
    store.rows['results', unit(0)] = marker()
    store.rows['conversations', f'{UID}/other'] = {'id': 'other', 'status': 'completed'}
    before = dict(store.rows)

    response, body = await upload(conversation_id='other')

    assert response.status_code == 409 and body['code'] == 'sync_batch_privacy_blocked'
    assert store.rows == before
    classify.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('foreign', ['owner', 'content', 'state'])
async def test_a_marker_of_another_owner_or_upload_is_not_a_deletion(vad_intake, foreign):
    store, *_ = vad_intake
    receipt(store)
    key = unit(0)
    if foreign == 'content':
        # A grouped upload can list units derived from someone else's bytes.
        key = unit(0, 'other-content')
        store.rows[LEDGER]['batch_pipeline']['segment_ids'] = [key]
    store.rows['results', key] = marker('other-owner' if foreign == 'owner' else UID)
    if foreign == 'state':
        store.rows['results', key]['projection_state'] = 'ready'
    seen = count('no_jobs')

    assert_in_progress(*await upload())
    assert count('no_jobs') == seen + 1


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome', ['no_jobs', 'upload_record_missing', 'completed'])
async def test_without_a_marker_the_answer_is_unchanged_and_counted(vad_intake, outcome):
    store, *_ = vad_intake
    receipt(store, units=2, **(COMPLETED if outcome == 'completed' else {}))
    if outcome != 'no_jobs':
        store.rows['jobs', unit(1)] = {'segment_id': unit(1), 'state': 'committed'}
    before, seen = dict(store.rows), count(outcome)

    assert_in_progress(*await upload())
    assert store.rows == before and count(outcome) == seen + 1


@pytest.mark.asyncio
async def test_a_failed_read_is_neither_missing_nor_erased(vad_intake, monkeypatch):
    store, *_ = vad_intake
    receipt(store)
    store.rows['results', unit(0)] = marker()

    def unavailable(*_):
        raise TimeoutError('synthetic')

    monkeypatch.setattr(erased_receipt, '_classify', unavailable)
    seen = {name: count(name) for name in erased_receipt.OUTCOMES}

    assert_in_progress(*await upload())
    assert {name: count(name) - seen[name] for name in seen if count(name) != seen[name]} == {'read_failed': 1}


@pytest.mark.asyncio
async def test_a_failed_status_read_keeps_its_answer(vad_intake, monkeypatch):
    store, *_ = vad_intake
    receipt(store)
    store.rows['results', unit(0)] = marker()

    def unavailable(*_, **__):
        raise TimeoutError('synthetic')

    monkeypatch.setattr(intake, 'durable_status', unavailable)
    seen = {name: count(name) for name in erased_receipt.OUTCOMES}

    response, body = await upload()

    assert response.status_code == 503 and body['code'] == 'sync_batch_unavailable'
    assert {name: count(name) for name in seen} == seen


@pytest.mark.asyncio
async def test_an_upload_record_that_reappears_is_not_refused(vad_intake, monkeypatch):
    store, *_ = vad_intake
    receipt(store)
    store.rows['results', unit(0)] = marker()
    store.rows['intakes', 'bp_first'] = {'owner_id': UID}
    monkeypatch.setattr(intake, 'durable_status', lambda *_, **__: None)
    seen = count('changed')

    assert_in_progress(*await upload())
    assert count('changed') == seen + 1


@pytest.mark.asyncio
async def test_two_racing_uploads_of_erased_audio_are_both_refused(vad_intake):
    store, _, classify, _ = vad_intake
    receipt(store)
    store.rows['results', unit(0)] = marker()
    answers = await asyncio.gather(upload(), upload(job_id='second', conversation_id='other'))
    assert [body['code'] for _, body in answers] == ['sync_batch_privacy_blocked'] * 2
    assert not any(table in {'jobs', 'intakes'} for table, _ in store.rows)
    classify.assert_not_called()


@pytest.mark.asyncio
async def test_a_deletion_that_lands_during_admission_is_refused(vad_intake, monkeypatch):
    """The second place that used to answer with a dead job id: admission found a concurrent winner."""
    store, *_ = vad_intake
    admit = intake.admit

    def lose_to_erased_winner(*args, **kwargs):
        receipt(store)
        store.rows['results', unit(0)] = marker()
        return admit(*args, **kwargs)

    monkeypatch.setattr(intake, 'admit', lose_to_erased_winner)
    response, body = await upload()
    assert response.status_code == 409 and body['code'] == 'sync_batch_privacy_blocked'
    assert not any(table in {'jobs', 'intakes'} for table, _ in store.rows)


@pytest.mark.asyncio
async def test_a_live_job_keeps_its_answer(vad_intake):
    store, *_ = vad_intake
    first, body = await upload()
    assert first.status_code == 202
    again, repeated = await upload(job_id='second')
    assert again.status_code == 202 and repeated['job_id'] == body['job_id']
    assert sum(table == 'jobs' for table, _ in store.rows) == 1
