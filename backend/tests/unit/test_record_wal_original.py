"""Signed chunk-only uploads on both real multipart routes with synthetic stores."""

from copy import deepcopy
from types import SimpleNamespace
import hashlib

import pytest
from google.api_core.exceptions import PreconditionFailed
from tests.unit.test_record_wal_handoff import Blob

from database import record_wal_handoff as receipts
from database.batch_pipeline_privacy import privacy_owner_key
from tests.unit.test_record_wal_handoff import UID, CID, ROW_PATH, NS, world  # noqa: F401
from tests.unit.test_record_wal_rollover import UNIT, SEGMENT, ORIGIN, OWNER, rollover, outcomes, conflict  # noqa: F401
from tests.unit.test_record_wal_rollover_s1 import archived, selected_s1, claim, evidence  # noqa: F401
from tests.unit.test_record_wal_packet_diff import (
    _stage_record_job,
    _artifact_store,
    _MemoryBucket,
    _make_opus_pack_bytes,
)
from tests.unit.test_sync_capture_time_skew import client  # noqa: F401
from utils.batch_pipeline import artifact_reads, record_wal_original as original

KEY = 'RECORD_WAL_RETAIN_ORIGINAL_OWNER_KEY'


@pytest.fixture
def chunks(selected_s1, monkeypatch):
    from utils.batch_pipeline import live_upload

    monkeypatch.setattr(live_upload, 'cached_record_wait', lambda *_: None)

    def write(self, raw, **opts):
        existing = self.bucket.rows.get(self.name)
        if opts['if_generation_match'] != (existing or {}).get('generation', 0):
            raise PreconditionFailed('generation mismatch')
        if raw:
            assert existing and not existing['raw']
            self.bucket.attempts += 1
            if self.bucket.attempts == self.bucket.fail_at:
                raise OSError('write failed')
        self.bucket.rows[self.name] = dict(raw=raw, metadata=deepcopy(self.metadata), generation=2 if raw else 1)
        self.reload()
        if raw and self.bucket.after_upload:
            self.bucket.after_upload()

    monkeypatch.setattr(Blob, 'upload_from_string', write)
    case = selected_s1
    ref = dict(
        bucket=case.pack.bucket.name,
        path=f"chunks/{UID}/{CID}/original",
        generation=1,
        start_frame=0,
        offset_frame=0,
        frames=3200,
        sample_rate=16000,
        pcm_sha256='a' * 64,
    )
    case.chunk = ref
    case.artifacts = _artifact_store(_MemoryBucket('omi-staging-test'), generation=0)
    job = case.rows[UNIT]
    job.update(_stage_record_job(case.artifacts, UID, CID, SEGMENT, job['capture_at'], 0.2, [ref], generation=0))
    monkeypatch.setenv(KEY, privacy_owner_key(UID))
    monkeypatch.setenv('RECORD_WAL_HANDOFF_ENABLED', 'false')
    case.signed = evidence(claim(case.name))
    return case


@pytest.mark.parametrize('route', ['sync', 'receipt'])
def test_verified_original(chunks, world, route):
    before = deepcopy(chunks.rows)
    result = chunks.post(headers=chunks.signed, route=route)
    assert result.status_code == 202, result.text
    job = result.json()['job_id']
    assert job.startswith('bp_wh_') and result.json()['status'] == 'completed'
    assert len(world.bucket.rows) == 1
    row = chunks.rows[(NS + '_intakes', job)]
    assert row['receipt']['sha256'] == hashlib.sha256(_make_opus_pack_bytes(chunks.payloads[1:-1])).hexdigest()
    assert row['receipt']['generation'] == '2'
    assert row['receipt']['uri'].split('/')[3:6] == ['record-wal', UID, CID]
    assert receipts.read_status(world.client, NS, UID, job, poll=True)['reason_code'] == 'original_stored'
    assert not ({'outbox', 'obligation', 'quota_bytes'} & row.keys())
    for key, value in before.items():
        if key != ROW_PATH:
            assert chunks.rows[key] == value
    after = deepcopy(chunks.rows)
    assert chunks.post(headers=chunks.signed, route=route).json() == result.json()
    assert world.bucket.attempts == 1 and chunks.rows == after


@pytest.mark.parametrize('route', ['sync', 'receipt'])
@pytest.mark.parametrize('failure', ['checksum', 'length', 'upload', 'lost_commit', 'truncated'])
def test_phone_keeps_audio_until_durable_readback(chunks, world, monkeypatch, route, failure):
    bucket = world.bucket
    before = outcomes()
    with monkeypatch.context() as patch:
        if failure == 'checksum':
            patch.setattr(bucket, 'bad_checksum', True)
        elif failure == 'length':
            patch.setattr(bucket, 'size_delta', 1)
        elif failure == 'upload':
            patch.setattr(bucket, 'fail_at', 1)
        elif failure == 'truncated':
            patch.setattr(original, 'decode_capture', lambda *a: b'xx')
        else:
            invoke = original.Original.transaction

            def lost(self, store, receipt=None):
                row = invoke(self, store, receipt)
                if isinstance(receipt, dict):
                    raise TimeoutError()
                return row

            patch.setattr(original.Original, 'transaction', lost)
        assert chunks.post(headers=chunks.signed, route=route).status_code == 503
        assert not outcomes() - before
        assert len(world.rows('wal_files')) == int(failure == 'lost_commit')
        if failure in ('length', 'checksum', 'upload'):
            assert original.capacity.sample(world.client)['files'] == 1
    assert chunks.post(headers=chunks.signed, route=route).status_code == 202
    assert outcomes() - before == {(route, 's1_stored'): 1}
    assert len(bucket.rows) == len(world.rows('wal_files')) == 1
    assert original.capacity.sample(world.client) == dict(bytes=0, files=0)


@pytest.mark.parametrize('failure', ['replaced', 'missing', 'wrong_hash', 'wrong_size', 'marker_cleared'])
def test_never_recreate_or_ack_a_replaced_original(chunks, world, failure):
    assert chunks.post(headers=chunks.signed).status_code == 202
    blob = next(iter(world.bucket.rows.values()))
    if failure == 'replaced':
        blob['generation'] += 1
    elif failure == 'missing':
        world.bucket.rows.clear()
    elif failure == 'wrong_hash':
        blob['raw'] = bytes(len(blob['raw']))
    elif failure == 'wrong_size':
        blob['raw'] = blob['raw'][:-1]
    else:
        chunks.rows[ROW_PATH].pop(original.ORIGINAL_FIELD)
    assert chunks.post(headers=chunks.signed).status_code == 503
    assert world.bucket.attempts == 1


@pytest.mark.parametrize(
    'change', ['owner_off', 'other', 'zero', 'unsigned', 'headerless', 'disabled', 'privacy', 'purge', 'go', 'capacity']
)
def test_no_archive_outside_signed_trial(chunks, world, monkeypatch, change):
    headers = chunks.signed.copy()
    if change == 'owner_off':
        monkeypatch.delenv('RECORD_WAL_ROLLOVER_S1_OWNER_KEY')
    elif change == 'other':
        monkeypatch.setenv(KEY, privacy_owner_key('other'))
    elif change == 'disabled':
        monkeypatch.delenv(KEY)
    elif change == 'zero':
        monkeypatch.setenv('RECORD_WAL_PACKET_DIFF_PERCENT', '0')
    elif change == 'unsigned':
        headers['X-Omi-Sync-Capture-Manifest'] = ''
    elif change == 'headerless':
        headers = {}
    elif change == 'privacy':
        chunks.rows[('users', UID)]['private_cloud_sync_enabled'] = False
    elif change == 'purge':
        chunks.rows[ROW_PATH]['v3_audio_purge_pending'] = True
    elif change == 'go':
        chunks.rows[OWNER]['batch_engine'] = 'to_go'
    else:
        monkeypatch.setenv('RECORD_WAL_PENDING_OWNER_FILES', '0')
    before = deepcopy(chunks.rows)
    assert chunks.post(headers=headers).status_code in {409, 503}
    assert world.bucket.attempts == 0
    assert chunks.rows == before


@pytest.mark.parametrize('change', ['consent', 'delete', 'session', 'engine', 'uploader', 'revision', 'first'])
def test_race_during_upload_never_acknowledges(chunks, world, change):
    def mutate():
        if change == 'consent':
            chunks.rows[('users', UID)]['private_cloud_sync_enabled'] = False
        elif change in ('delete', 'first'):
            cid = CID if change == 'delete' else ORIGIN
            chunks.rows[('users', UID, 'deleted_conversations', cid)] = {'conversation_id': cid}
        elif change == 'engine':
            chunks.rows[OWNER]['batch_engine'] = 'go'
        elif change == 'uploader':
            chunks.rows[ROW_PATH]['client_device_id'] = 'another'
        elif change == 'revision':
            chunks.rows[ROW_PATH]['record_upload_revision'] += 1
        else:
            chunks.rows[ROW_PATH]['external_data']['recording_session_id'] = 'new'

    world.bucket.after_upload = mutate
    assert chunks.post(headers=chunks.signed).status_code in {409, 503}
    assert world.bucket.attempts == 1
    assert not world.rows('wal_files')
    assert not world.bucket.rows
    assert original.capacity.sample(world.client)['files'] == 0


def test_separate_original_defers_merge_and_is_erased_with_audio(chunks, world):
    from database import record_audio, record_wal_merge, conversations_v3

    row_before = deepcopy(chunks.rows[ROW_PATH])
    result = chunks.post(headers=chunks.signed)
    assert result.status_code == 202
    row = chunks.rows[ROW_PATH]
    assert row == {**row_before, original.ORIGINAL_FIELD: 1}
    with pytest.raises(record_wal_merge.RetainedMergeDeferred):
        record_wal_merge.plan_retention({CID: row})
    with pytest.raises(record_wal_merge.RetainedMergeDeferred):
        record_audio.fence_record_audio_removal(UID, CID, firestore_client=world.client)
    row.update(recording=True, v3_audio_purge_pending=True)
    result_claim = conversations_v3.claim_audio_purge(UID, CID, firestore_client=world.client)
    assert result_claim.custody_invalidated and result_claim.intakes == 'inline'
    # StrictFirestore preserves the sentinel. The emulator test verifies field removal.
    assert chunks.rows[ROW_PATH][original.ORIGINAL_FIELD] is original.firestore.DELETE_FIELD
    with pytest.raises(receipts.BatchPrivacyBlocked):
        receipts.read_status(world.client, NS, UID, result.json()['job_id'], poll=True)


@pytest.mark.parametrize(
    'bad',
    [
        {'offset_frame': -1},
        {'start_frame': 1},
        {'pcm_sha256': None},
        {'generation': None},
        {'frames': 0},
        {'bucket': 'foreign'},
        {'start_frame': -1},
        {'path': 'chunks/other/owner/a'},
    ],
)
def test_chunk_diagnostic_alone_cannot_authorize_storage(chunks, world, bad):
    chunks.artifacts = SimpleNamespace(
        load_record_source_table=lambda *a, **kw: (chunks.rows[UNIT]['capture_at'], [chunks.chunk | bad])
    )
    conflict(chunks.post(headers=chunks.signed))
    assert not world.bucket.rows


def test_missing_consent_default_then_explicit_optout_stops_poll_and_retry(chunks, world):
    account = chunks.rows[('users', UID)]
    del account['private_cloud_sync_enabled']
    result = chunks.post(headers=chunks.signed)
    assert result.status_code == 202
    job = result.json()['job_id']
    account['private_cloud_sync_enabled'] = False
    with pytest.raises((receipts.BatchPrivacyBlocked, receipts.HandoffConflict)):
        receipts.read_status(world.client, NS, UID, job, poll=True)
    assert chunks.post(headers=chunks.signed).status_code == 409
    assert len(world.bucket.rows) == 1


def test_already_proved_original_still_uses_replay(selected_s1, world, monkeypatch):
    monkeypatch.setenv(KEY, privacy_owner_key(UID))
    before = outcomes()
    case = selected_s1
    result = case.post(headers=evidence(claim(case.name)))
    assert result.status_code == 202
    assert outcomes() - before == {('sync', 's1_replayed'): 1}
    assert not world.bucket.rows


def test_original_poll_deadline_during_readback_cannot_ack(chunks, world, client, monkeypatch):
    job = chunks.post(headers=chunks.signed).json()['job_id']
    before = deepcopy(chunks.rows)
    download = Blob.download_as_bytes

    def expire(self, **options):
        data = download(self, **options)
        deadline = artifact_reads.status_read_budget.get().deadline
        monkeypatch.setattr(artifact_reads, 'time', SimpleNamespace(monotonic=lambda: deadline))
        return data

    monkeypatch.setattr(Blob, 'download_as_bytes', expire)
    response = client.get(f'/v2/sync-local-files/{job}')
    assert response.status_code == 200
    assert response.json()['status'] == 'processing' and response.json()['poll_after_ms'] == 3000
    assert 'result' not in response.json() and chunks.rows == before


@pytest.mark.parametrize(
    'change',
    [
        'missing',
        'corrupt',
        'generation',
        'receipt',
        'purge',
        'changed_during_read',
        'changed_during_get',
        'metadata',
        'binding',
    ],
)
def test_status_rechecks_storage_and_authority(chunks, world, monkeypatch, change):
    from utils.batch_pipeline import intake
    from routers.sync import _read_sync_job_status
    from fastapi import HTTPException

    job = chunks.post(headers=chunks.signed).json()['job_id']
    monkeypatch.setattr(intake, 'FirestoreStore', lambda *_: world.store)
    blob = next(iter(world.bucket.rows.values()))
    assert _read_sync_job_status(job, UID, None)['status'] == 'completed'
    if change == 'missing':
        world.bucket.rows.clear()
    elif change == 'corrupt':
        blob['raw'] = bytes(len(blob['raw']))
    elif change == 'generation':
        blob['generation'] += 1
    elif change == 'receipt':
        chunks.rows[(NS + '_intakes', job)].pop('receipt')
    elif change == 'metadata':
        blob['metadata']['channels'] = 'unknown'
    elif change == 'binding':
        chunks.rows[ROW_PATH]['external_data']['recording_session_id'] = 'new'
    elif change == 'changed_during_get':
        download = Blob.download_as_bytes

        def swap(self, **opts):
            blob['generation'] += 1
            return download(self, **opts)

        monkeypatch.setattr(Blob, 'download_as_bytes', swap)
    elif change == 'changed_during_read':
        download = Blob.download_as_bytes

        def revoke(self, **opts):
            chunks.rows[('users', UID)]['private_cloud_sync_enabled'] = False
            return download(self, **opts)

        monkeypatch.setattr(Blob, 'download_as_bytes', revoke)
    else:
        chunks.rows[ROW_PATH]['v3_audio_purge_pending'] = True
    try:
        denied = _read_sync_job_status(job, UID, None)
    except HTTPException as error:
        assert error.status_code == 503
    else:
        assert denied.status_code == 409
    assert world.bucket.attempts == 1


@pytest.mark.parametrize('change', ['consent', 'protection', 'slot_deleted'])
def test_reservation_cannot_authorize_a_late_payload(chunks, world, monkeypatch, change):
    write = Blob.upload_from_string

    def intercept(self, raw, **options):
        if raw and change == 'slot_deleted':
            self.bucket.rows.clear()
        write(self, raw, **options)
        if not raw and change != 'slot_deleted':
            account = chunks.rows[('users', UID)]
            if change == 'consent':
                account['private_cloud_sync_enabled'] = False
            else:
                account['data_protection_level'] = (
                    'enhanced' if account.get('data_protection_level', 'enhanced') == 'standard' else 'standard'
                )

    monkeypatch.setattr(Blob, 'upload_from_string', intercept)
    assert chunks.post(headers=chunks.signed).status_code in {409, 503}
    assert not world.bucket.rows and not world.bucket.attempts
    if change != 'slot_deleted':
        assert original.capacity.sample(world.client)['files'] == 0


def test_opted_out_retry_cannot_prevent_independent_cleanup(chunks, world, monkeypatch):
    from utils.batch_pipeline.record_wal_cleanup import discard

    world.bucket.after_upload = lambda: chunks.rows[('users', UID)].update(private_cloud_sync_enabled=False)
    with monkeypatch.context() as patch:

        def timeout(*args, **kwargs):
            raise TimeoutError()

        patch.setattr(Blob, 'delete', timeout)
        assert chunks.post(headers=chunks.signed).status_code in {409, 503}
    assert chunks.post(headers=chunks.signed).status_code == 409
    assert world.bucket.attempts == 1 and len(world.bucket.rows) == 1
    (retiring,) = [r for r in chunks.rows.values() if r.get('state') == 'retiring']
    discard(world.store, retiring)
    discard(world.store, retiring)
    assert not world.bucket.rows
    assert original.capacity.sample(world.client) == {'bytes': 0, 'files': 0}


def test_cleanup_cannot_erase_a_concurrent_accepted_original(chunks, world, monkeypatch):
    from utils.batch_pipeline.record_wal_cleanup import discard

    reservations = []

    def observe():
        reservations.extend(deepcopy(r) for r in chunks.rows.values() if r.get('purpose') == original.PURPOSE)

    world.bucket.after_upload = observe
    result = chunks.post(headers=chunks.signed)
    assert result.status_code == 202
    (row,) = reservations
    discard(world.store, row)
    job = result.json()['job_id']
    assert 'original_cleanup_at' not in chunks.rows[(NS + '_intakes', job)]
    assert receipts.read_status(world.client, NS, UID, job, poll=True)['status'] == 'completed'
    assert len(world.bucket.rows) == 1
