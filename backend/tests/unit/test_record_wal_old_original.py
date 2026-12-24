"""Expired unsigned originals go through the actual sync and playback routes with synthetic data."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import hashlib
from unittest.mock import AsyncMock, Mock

import pytest

from database import record_wal_handoff as receipts
from database.batch_engine_pin import EnginePin, EXTERNAL_PIN
from routers import sync as router
from tests.unit.test_record_wal_handoff import NS, world  # noqa: F401
from tests.unit.test_record_wal_original import KEY, chunks, original_audio, selected_s1  # noqa: F401
from tests.unit.test_record_wal_unsigned import (
    CID,
    FLAG,
    OWNER,
    QA_KEY,
    ROW_PATH,
    SIGNED_KEY,
    UID,
    archived,
    client,
    old,
    old_clock,
    rollover,
    sealed,
    selected,
    cases,
)  # noqa: F401
from tests.unit.test_record_wal_rollover_s1 import claim, evidence
from utils.batch_pipeline import record_wal_original, record_wal_unsigned
from utils.other.raw_audio import WAL_FORMAT, decode_capture

OLD_KEY = 'RECORD_WAL_RETAIN_UNSIGNED_ORIGINAL_OWNER_KEY'


@pytest.fixture
def phone(selected, chunks, monkeypatch):
    assert selected is chunks
    monkeypatch.delenv(FLAG)
    monkeypatch.setenv(OLD_KEY, QA_KEY)
    return chunks


MOVED_KEY = 'RECORD_WAL_RETAIN_PYTHON_RECORD_OWNER_KEY'


def move_owner(phone, monkeypatch, engine):
    monkeypatch.setenv(MOVED_KEY, QA_KEY)
    pin = EnginePin(engine, 3)
    phone.rows[OWNER].update(batch_engine=engine, batch_engine_epoch=pin.epoch, go_batch_external=True)
    policy = replace(router.resolve_batch_policy(UID), live_admission_enabled=True)
    monkeypatch.setattr(router, 'resolve_batch_policy', lambda *_: policy)
    monkeypatch.setattr(router, 'session_log_configured', lambda: True)
    monkeypatch.setattr(cases.intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(cases.live, 'coverage_wait_memo_enabled', lambda: False)
    monkeypatch.setattr(router.go_session_intake, 'external_record_enabled', lambda *a, **kw: True)
    monkeypatch.setattr(router.go_session_intake, 'admission_pin', AsyncMock(return_value=pin))
    monkeypatch.setattr(router.go_session_intake, 'record_wal_enabled', lambda *a, **kw: True)


@pytest.mark.parametrize('route', ['python', 'to_go', 'go'])
def test_old_phone_keeps_separate_playable_original_and_reuses_receipt(
    phone, world, client, monkeypatch, original_audio, route
):
    if route != "python":
        move_owner(phone, monkeypatch, route)
    before = deepcopy(phone.rows)
    counts = cases.outcomes()
    result = phone.unsigned(s1=True)
    assert result.status_code == 202, result.text
    assert result.json()['status'] == 'completed'
    job = result.json()['job_id']
    assert job.startswith('bp_wh_')
    assert cases.outcomes() - counts == {('sync', 'unsigned_stored'): 1}
    assert receipts.read_status(world.client, NS, UID, job, poll=True)['reason_code'] == 'original_stored'
    row = phone.rows[(NS + '_intakes', job)]
    assert row['receipt']['sha256'] == hashlib.sha256(phone.raw).hexdigest()
    assert not {'outbox', 'obligation', 'quota_bytes'} & row.keys()
    for key, value in before.items():
        if key != ROW_PATH:
            assert phone.rows[key] == value
    assert phone.rows[ROW_PATH] == {
        **before[ROW_PATH],
        'record_wal_original_v1': 1,
        'record_wal_original_ids_v1': [job],
    }
    after = deepcopy(phone.rows)
    assert phone.unsigned(s1=True).json() == result.json()
    assert world.bucket.attempts == 1 and phone.rows == after
    monkeypatch.delenv(OLD_KEY)
    assert client.get(f'/v1/sync/audio/{CID}/urls').json()['original_file_ids'] == [job]
    audio = client.get(original_audio(job) + '?format=pcm')
    assert audio.status_code == 200
    assert audio.content == decode_capture(
        phone.raw, dict(format=WAL_FORMAT, sample_rate='16000', channels='1', codec='opus')
    )


@pytest.mark.parametrize(
    'problem',
    [
        'off',
        'other',
        'signed_off',
        'original_off',
        'zero',
        'unsigned_proof',
        'retry',
        'manifest',
        'empty_manifest',
        'position',
        'sparse',
        'no_claim',
        'recovered',
        'consent',
        'null',
        'to_go',
        'deleted',
        'wrong_device',
        'partial',
        'recent',
        'invalid',
        'wrong_duration',
    ],
)
def test_old_original_refuses_without_writes(phone, world, monkeypatch, problem):
    headers = {}
    if problem == 'off':
        monkeypatch.delenv(OLD_KEY)
    elif problem == 'other':
        monkeypatch.setenv(OLD_KEY, 'a' * 64)
    elif problem == 'unsigned_proof':
        monkeypatch.setenv(FLAG, QA_KEY)
    elif problem == 'signed_off':
        monkeypatch.delenv(SIGNED_KEY)
    elif problem == 'original_off':
        monkeypatch.delenv(KEY)
    elif problem == 'zero':
        monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '0')
    elif problem == 'retry':
        headers['X-Omi-Wal-Retry'] = '1'
    elif problem in ('manifest', 'empty_manifest'):
        headers['X-Omi-Sync-Capture-Manifest'] = '' if problem == 'empty_manifest' else 'invalid'
    elif problem in ('position', 'wrong_duration'):
        fields = {'position': {}} if problem == 'position' else {'frame_count': 9}
        headers = evidence(claim(phone.name, **fields))
    elif problem == 'recovered':
        headers['X-Omi-Upload-Journal-Recovery'] = 'recovered'
    elif problem in ('consent', 'null'):
        phone.rows[('users', UID)]['private_cloud_sync_enabled'] = False if problem == 'consent' else None
    elif problem == 'to_go':
        phone.rows[OWNER]['batch_engine'] = 'to_go'
    elif problem == 'deleted':
        phone.rows[ROW_PATH]['deleted'] = True
    elif problem == 'wrong_device':
        phone.rows[ROW_PATH]['client_device_id'] = 'other'
    elif problem == 'partial':
        phone.rows[ROW_PATH]['v3_audio_purge_pending'] = True
    elif problem == 'recent':
        monkeypatch.setattr(record_wal_unsigned, 'time', lambda: phone.rows[ROW_PATH]['finished_at'].timestamp() + 1)
    before = deepcopy(phone.rows)
    result = phone.unsigned(
        s1=problem != 'no_claim',
        headers=headers,
        receipt=problem == 'sparse',
        data=phone.raw[:-1] if problem == 'invalid' else phone.raw,
    )
    assert 400 <= result.status_code < 500, (problem, result.text)
    assert world.bucket.attempts == 0 and phone.rows == before


def test_failed_readback_preserves_pending_original(phone, world, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(world.bucket, 'bad_checksum', True)
        assert phone.unsigned(s1=True).status_code == 503
        assert not world.rows('wal_files')
    result = phone.unsigned(s1=True)
    assert result.status_code == 202
    assert len(world.rows('wal_files')) == 1


def test_new_key_cannot_authorize_any_replay_of_raw_packets(selected, world, monkeypatch):
    monkeypatch.delenv(FLAG)
    for key in (SIGNED_KEY, KEY, OLD_KEY):
        monkeypatch.setenv(key, QA_KEY)
    before = deepcopy(selected.rows)
    assert selected.unsigned(s1=True).status_code == 409
    assert not world.bucket.attempts and selected.rows == before


@pytest.mark.parametrize('change', ['disabled', 'opt_out', 'deleted'])
def test_recheck_before_publish(phone, world, monkeypatch, change):
    def revoke():
        if change == 'disabled':
            monkeypatch.delenv(OLD_KEY)
        elif change == 'opt_out':
            phone.rows[('users', UID)]['private_cloud_sync_enabled'] = False
        else:
            phone.rows[('users', UID, 'deleted_conversations', CID)] = {'conversation_id': CID}

    world.bucket.after_upload = revoke
    assert phone.unsigned(s1=True).status_code in {409, 503}
    assert world.bucket.attempts == 1
    assert not world.rows('wal_files') and not world.bucket.rows
    assert not phone.rows[ROW_PATH].get('record_wal_original_ids_v1')


def test_multiple_originals_never_partially_accepted(phone, world):
    prefix, stamp = phone.name[:-4].rsplit('_', 1)
    name = f'{prefix}_{int(stamp)+1}.bin'
    extra = [('files', (name, phone.raw, 'application/octet-stream'))]
    before = deepcopy(phone.rows)
    result = phone.unsigned(headers=evidence(claim(phone.name), claim(name)), extra=extra)
    assert result.status_code == 409
    assert not world.bucket.attempts and phone.rows == before


def test_unsigned_cannot_replay_even_a_match(phone, world, monkeypatch):
    before = deepcopy(phone.rows)
    verdict = Mock(return_value=cases.packets.PacketDiff('matched', matched_seconds=0.2))
    monkeypatch.setattr(cases.packets, 'verdict', verdict)
    assert phone.unsigned(s1=True).status_code == 409
    verdict.assert_called_once()
    assert not world.bucket.attempts and phone.rows == before


@pytest.mark.parametrize('edge', ['before', 'after', 'trailing', 'overlap', 'boundary'])
def test_unsigned_original_does_not_cross_recordings(phone, world, edge):
    first, target = phone.rows[cases.FIRST], phone.rows[ROW_PATH]
    if edge == 'before':
        target['started_at'] = phone.capture + timedelta(milliseconds=1)
    elif edge == 'after':
        target['finished_at'] = phone.capture + timedelta(milliseconds=199)
    elif edge == 'overlap':
        first['finished_at'] = target['started_at'] + timedelta(milliseconds=1)
    else:
        first['finished_at'] = phone.capture - timedelta(seconds=60 if edge == 'boundary' else 59)
        target['started_at'] = phone.capture - timedelta(seconds=30)
    before = deepcopy(phone.rows)
    assert phone.unsigned(s1=True).status_code == 409
    assert not world.bucket.attempts and phone.rows == before


@pytest.mark.parametrize('shift', [-120, 120])
def test_file_outside_recording_window_is_refused(phone, world, shift):
    row = phone.rows[ROW_PATH]
    for key in ('started_at', 'finished_at'):
        row[key] += timedelta(seconds=shift)
    before = deepcopy(phone.rows)
    assert phone.unsigned(s1=True).status_code == 409
    assert not world.bucket.attempts and phone.rows == before


def test_lost_publish_response_then_disable_preserves_accepted_copy(phone, world, monkeypatch):
    transaction = record_wal_original.Original.transaction
    published = []

    def lose_response(self, store, receipt=None):
        row = transaction(self, store, receipt)
        if isinstance(receipt, dict):
            published.append(row['job_id'])
            monkeypatch.delenv(OLD_KEY)
            raise TimeoutError()
        return row

    with monkeypatch.context() as patch:
        patch.setattr(record_wal_original.Original, 'transaction', lose_response)
        assert phone.unsigned(s1=True).status_code == 503
    (job,) = published
    assert len(world.bucket.rows) == 1
    assert receipts.read_status(world.client, NS, UID, job, poll=True)['reason_code'] == 'original_stored'
    assert phone.unsigned(s1=True).status_code == 409
    monkeypatch.setenv(OLD_KEY, QA_KEY)
    assert phone.unsigned(s1=True).json()['job_id'] == job
    assert world.bucket.attempts == 1


@pytest.mark.parametrize('shift', [0, 120])
def test_unsigned_receipt_clocks_must_agree(phone, world, shift):
    start = int(phone.capture.timestamp())
    phone.name = f"audio_omi_opus_16000_1_fs320_{start}.547125_wr{'b' * 32}_{start + shift}.547125.bin"
    before = deepcopy(phone.rows)
    response = phone.unsigned(s1=True)
    if shift:
        assert response.status_code == 409 and world.bucket.attempts == 0 and phone.rows == before
    else:
        assert response.status_code == 202 and world.bucket.attempts == 1


@pytest.mark.parametrize(
    'change',
    [
        'go_record',
        'go_first',
        'go_unit',
        'foreign',
        'foreign_intake',
        'deleted',
        'deleted_first',
        'disabled',
        'changed_key',
        'cursor',
        'wrong_epoch',
        'wrong_route',
        'missing_marker',
        'processing_refused',
        'consent',
        'incomplete',
        'missing_ledger',
        'damaged',
        'discovery_off',
    ],
)
def test_moved_owner_does_not_authorize_a_recording(phone, world, monkeypatch, change):
    move_owner(phone, monkeypatch, 'to_go')
    rows = phone.rows
    if change == 'go_record':
        rows[phone.ledger]['engine'] = 'go'
    elif change == 'go_first':
        first_record, _ = cases.record_identity(UID, cases.ORIGIN)
        rows[(*phone.ledger[:-1], first_record)] = {'engine': 'go'}
    elif change == 'go_unit':
        rows[cases.UNIT]['engine'] = 'go'
    elif change == 'foreign':
        rows[ROW_PATH]['owner_id'] = 'other'
    elif change == 'foreign_intake':
        rows[cases.INTAKE]['owner_id'] = 'other'
    elif change in ('deleted', 'deleted_first'):
        cid = CID if change == 'deleted' else cases.ORIGIN
        rows[('users', UID, 'deleted_conversations', cid)] = dict(conversation_id=cid)
    elif change == 'disabled':
        monkeypatch.delenv(MOVED_KEY)
    elif change == 'changed_key':
        monkeypatch.setenv(MOVED_KEY, '1' * 64)
    elif change == 'cursor':
        rows[OWNER]['go_batch_handback_cursor'] = {}
    elif change == 'wrong_epoch':
        rows[OWNER]['batch_engine_epoch'] += 1
    elif change == 'wrong_route':
        rows[OWNER]['batch_engine'] = 'to_python'
    elif change == 'missing_marker':
        del rows[OWNER][EXTERNAL_PIN]
    elif change == 'processing_refused':
        rows.setdefault(('batch_pipeline_privacy', OWNER[1]), {})['go_user_refused'] = True
    elif change == 'consent':
        rows[('users', UID)]['private_cloud_sync_enabled'] = False
    elif change == 'incomplete':
        rows[phone.ledger]['status'] = 'processing'
    elif change == 'missing_ledger':
        del rows[phone.ledger]
    elif change == 'discovery_off':
        policy = replace(router.resolve_batch_policy(UID), live_admission_enabled=False)
        monkeypatch.setattr(router, 'resolve_batch_policy', lambda *_: policy)
    before = deepcopy(rows)
    result = phone.unsigned(s1=True, data=phone.raw[:-1] if change == 'damaged' else phone.raw)
    assert result.status_code in {400, 409, 503}, result.text
    assert world.bucket.attempts == 0 and rows == before


@pytest.mark.parametrize('change', ['consent', 'deletion', 'epoch', 'refusal', 'disabled', 'checksum'])
def test_moved_owner_rechecks_before_ack(phone, world, monkeypatch, change):
    move_owner(phone, monkeypatch, 'go')

    def revoke():
        if change == 'consent':
            phone.rows[('users', UID)]['private_cloud_sync_enabled'] = False
        elif change == 'deletion':
            phone.rows[('users', UID, 'deleted_conversations', CID)] = dict(conversation_id=CID)
        elif change == 'refusal':
            phone.rows.setdefault(('batch_pipeline_privacy', OWNER[1]), {})['go_deleting'] = True
        elif change == 'epoch':
            phone.rows[OWNER]['batch_engine_epoch'] += 1
        elif change == 'disabled':
            monkeypatch.delenv(MOVED_KEY)

    world.bucket.after_upload = revoke
    if change == 'checksum':
        monkeypatch.setattr(world.bucket, 'bad_checksum', True)
    assert phone.unsigned(s1=True).status_code in {409, 503}
    assert world.bucket.attempts == 1
    assert not world.rows('wal_files')
    assert not phone.rows[ROW_PATH].get('record_wal_original_ids_v1')


@pytest.mark.parametrize('session', [cases.LATEST, 'unbound'])
@pytest.mark.parametrize('variant', ['ordinary', 'recovered', 'lease', 'end', 'journal', 'coverage'])
def test_route_change_leaves_non_rollover_batch_dispatch_intact(phone, world, monkeypatch, session, variant):
    move_owner(phone, monkeypatch, 'to_go')
    dispatched = AsyncMock(return_value=router.JSONResponse(status_code=202, content={'ordinary': True}))
    monkeypatch.setattr(router, 'accept_batch_upload', dispatched)
    params = dict(conversation_id=CID, recording_session_id=session)
    headers = {}
    if variant == 'lease':
        monkeypatch.setattr(router.custody_lease, 'upload_session', lambda *_: 'in-use')
    elif variant == 'end':
        params['end_id'] = 'checkpoint'
    elif variant == 'recovered':
        headers['X-Omi-Upload-Recovered'] = '1'
    elif variant == 'journal':
        headers['X-Omi-Upload-Journal-Recovery'] = 'recovered'
    elif variant == 'coverage':
        headers['X-Omi-Wal-Coverage-Recovery'] = 'opaque'
    before = deepcopy(phone.rows)
    for key in ('', QA_KEY):
        monkeypatch.setenv(MOVED_KEY, key)
        result = phone.unsigned(s1=True, params=params, headers=headers)
        assert result.status_code == 202 and result.json() == {'ordinary': True}, result.text
        dispatched.assert_awaited_once()
        dispatched.reset_mock()
    assert world.bucket.attempts == 0 and phone.rows == before
