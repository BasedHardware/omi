"""Signed chunk-only uploads on both real multipart routes with synthetic stores."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import hashlib

import pytest
from google.api_core.exceptions import PreconditionFailed
from tests.unit.test_record_wal_handoff import Blob

from database import record_wal_handoff as receipts
from database.batch_pipeline_privacy import privacy_owner_key
from tests.unit.test_record_wal_handoff import UID, CID, ROW_PATH, NS, world  # noqa: F401
from tests.unit.test_record_wal_rollover import (
    UNIT,
    SEGMENT,
    ORIGIN,
    OWNER,
    FIRST,
    rollover,
    outcomes,
    conflict,
)  # noqa: F401
from tests.unit.test_record_wal_rollover_s1 import archived, selected_s1, claim, evidence  # noqa: F401
from tests.unit.test_record_wal_packet_diff import (
    _stage_record_job,
    _artifact_store,
    _MemoryBucket,
    _make_opus_pack_bytes,
)
from tests.unit.test_sync_capture_time_skew import client  # noqa: F401
from utils.batch_pipeline import record_wal_original as original
from utils.sync import provenance
from utils.sync.lanes import parse_sync_filename_timestamp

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
    case.capture = datetime.fromtimestamp(parse_sync_filename_timestamp(case.name), timezone.utc)
    case.rows[FIRST].update(
        started_at=case.capture - timedelta(hours=1), finished_at=case.capture - timedelta(minutes=3)
    )
    case.rows[ROW_PATH].update(
        started_at=case.capture - timedelta(minutes=1), finished_at=case.capture + timedelta(minutes=1)
    )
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
@pytest.mark.parametrize('case', ['first_only', 'first_tail', 'spanning_start', 'spanning_end', 'missing', 'naive'])
def test_ambiguous_original_never_reserves(chunks, world, route, case, monkeypatch):
    from routers import sync

    # Exercise the real manifest time check. Its 30-minute allowance cannot assign custody.
    monkeypatch.setattr(sync, '_capture_matches_server_conversation', provenance.capture_matches_server_conversation)
    monkeypatch.setattr(
        provenance, 'read_metadata', lambda db, uid, cid, **kw: chunks.rows['users', uid, 'conversations', cid]
    )
    first, target = chunks.rows[FIRST], chunks.rows[ROW_PATH]
    if case == 'first_only':
        first['finished_at'] = chunks.capture + timedelta(minutes=1)
        target.update(
            started_at=chunks.capture + timedelta(minutes=10), finished_at=chunks.capture + timedelta(minutes=11)
        )
    elif case == 'first_tail':
        first['finished_at'] = chunks.capture - timedelta(seconds=40)
        target['started_at'] = chunks.capture - timedelta(seconds=20)
    elif case == 'spanning_start':
        target['started_at'] = chunks.capture + timedelta(milliseconds=100)
    elif case == 'spanning_end':
        target['finished_at'] = chunks.capture + timedelta(milliseconds=199)
    elif case == 'missing':
        del first['started_at']
    else:
        first['started_at'] = first['started_at'].replace(tzinfo=None)
    before = deepcopy(chunks.rows)
    counts = outcomes()
    conflict(chunks.post(headers=chunks.signed, route=route))
    assert outcomes() - counts == {(route, 's1_authority_refused'): 1}
    assert chunks.rows == before and not world.bucket.rows and world.bucket.attempts == 0


@pytest.mark.parametrize('route', ['sync', 'receipt'])
def test_exact_file_bounds_and_retry_after_timing_change(chunks, world, route):
    chunks.rows[ROW_PATH].update(started_at=chunks.capture, finished_at=chunks.capture + timedelta(milliseconds=200))
    response = chunks.post(headers=chunks.signed, route=route)
    assert response.status_code == 202
    job = response.json()['job_id']
    assert receipts.read_status(world.client, NS, UID, job, poll=True)['reason_code'] == 'original_stored'
    chunks.rows[FIRST]['finished_at'] = chunks.capture - timedelta(seconds=20)
    conflict(chunks.post(headers=chunks.signed, route=route))
    with pytest.raises(receipts.HandoffConflict, match='interval'):
        receipts.read_status(world.client, NS, UID, job, poll=True)
    assert receipts.read_original_audio(world.client, NS, UID, CID, job)
    assert world.bucket.attempts == 1


def test_interval_rechecked_after_poll_download(chunks, world, monkeypatch):
    job = chunks.post(headers=chunks.signed).json()['job_id']
    read = Blob.download_as_bytes

    def shorten(self, **opts):
        chunks.rows[ROW_PATH]['finished_at'] = chunks.capture + timedelta(milliseconds=100)
        return read(self, **opts)

    monkeypatch.setattr(Blob, 'download_as_bytes', shorten)
    with pytest.raises(receipts.HandoffConflict, match='interval'):
        receipts.read_status(world.client, NS, UID, job, poll=True)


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


@pytest.mark.parametrize(
    'change', ['consent', 'delete', 'session', 'engine', 'uploader', 'revision', 'first', 'interval']
)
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
        elif change == 'interval':
            chunks.rows[FIRST]['finished_at'] = chunks.capture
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
    assert row == {**row_before, original.ORIGINAL_FIELD: 1, original.ORIGINAL_IDS_FIELD: [result.json()['job_id']]}
    with pytest.raises(record_wal_merge.RetainedMergeDeferred):
        record_wal_merge.plan_retention({CID: row})
    with pytest.raises(record_wal_merge.RetainedMergeDeferred):
        record_audio.fence_record_audio_removal(UID, CID, firestore_client=world.client)
    row.update(recording=True, v3_audio_purge_pending=True)
    result_claim = conversations_v3.claim_audio_purge(UID, CID, firestore_client=world.client)
    assert result_claim.custody_invalidated and result_claim.intakes == 'inline'
    # StrictFirestore preserves the sentinel. The emulator test verifies field removal.
    assert chunks.rows[ROW_PATH][original.ORIGINAL_FIELD] is original.firestore.DELETE_FIELD
    assert chunks.rows[ROW_PATH][original.ORIGINAL_IDS_FIELD] is original.firestore.DELETE_FIELD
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
        'locked',
        'quarantined',
        'unlisted',
        'duplicate_id',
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
    elif change == 'locked':
        chunks.rows[ROW_PATH]['is_locked'] = True
    elif change == 'quarantined':
        chunks.rows[ROW_PATH]['pre_pairing_quarantined'] = True
    elif change in ('unlisted', 'duplicate_id'):
        chunks.rows[ROW_PATH]['record_wal_original_ids_v1'] = [] if change == 'unlisted' else [job, job]
        assert chunks.post(headers=chunks.signed).status_code == 503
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


@pytest.fixture
def original_audio(chunks, world, monkeypatch):
    from routers import sync

    monkeypatch.setattr(sync, 'FirestoreStore', lambda _: world.store)
    monkeypatch.setattr(
        sync.conversations_db,
        'get_conversation',
        lambda uid, key, **kw: deepcopy(chunks.rows.get(('users', uid, 'conversations', key))),
    )
    monkeypatch.setattr(sync.sync_playback, 'close_fast_path_enabled', lambda: False)
    return lambda job: f'/v1/sync/audio/{CID}/{job}'


@pytest.mark.parametrize('route', ['sync', 'receipt'])
def test_play_original_separately_from_live_audio(chunks, world, client, monkeypatch, original_audio, route):
    import io
    import wave

    from utils.other.raw_audio import WAL_FORMAT, decode_capture

    job = chunks.post(headers=chunks.signed, route=route).json()['job_id']
    monkeypatch.delenv(KEY)
    listing = client.get(f'/v1/sync/audio/{CID}/urls').json()
    assert listing['audio_files'] == [] and listing['original_file_ids'] == [job]
    url = original_audio(listing['original_file_ids'][0])
    chunks.rows[ROW_PATH]['audio_files'] = [{'id': 'existing-live'}]
    expected = decode_capture(
        _make_opus_pack_bytes(chunks.payloads[1:-1]),
        dict(format=WAL_FORMAT, sample_rate='16000', channels='1', codec='opus'),
    )
    before = deepcopy(chunks.rows)
    wav = client.get(url)
    assert wav.status_code == 200, wav.content[:100]
    assert wav.headers['cache-control'] == 'private, no-store'
    assert wav.headers['content-type'] == 'audio/wav'
    with wave.open(io.BytesIO(wav.content)) as decoded:
        assert decoded.getframerate() == 16000 and decoded.getnchannels() == 1
        assert decoded.readframes(decoded.getnframes()) == expected
    partial = client.get(url + '?format=pcm', headers={'Range': 'bytes=10-39'})
    assert partial.status_code == 206 and partial.content == expected[10:40]
    assert partial.headers['content-range'] == f'bytes 10-39/{len(expected)}'
    assert partial.headers['cache-control'] == 'private, no-store'
    assert client.get(url, headers={'Range': 'bytes=999999999-'}).status_code == 416
    assert chunks.rows == before and world.bucket.attempts == 1
    chunks.rows[ROW_PATH]['audio_files'] = []
    assert client.get(url + '?format=pcm').content == expected


@pytest.mark.parametrize(
    'change',
    [
        'owner',
        'conversation',
        'locked',
        'quarantined',
        'removed',
        'purge',
        'corrupt',
        'uncommitted',
        'wrong_kind',
        'first_locked',
        'during_get',
        'during_delete',
        'during_quarantine',
    ],
)
def test_original_playback_refusals(chunks, world, client, monkeypatch, original_audio, change):
    from routers import sync

    job = chunks.post(headers=chunks.signed).json()['job_id']
    url = original_audio(job)
    doc = chunks.rows[ROW_PATH]
    receipt = chunks.rows[(NS + '_intakes', job)]
    expected = 404
    if change == 'owner':
        client.app.dependency_overrides[sync.auth.get_current_user_uid] = lambda: 'different-owner'
    elif change == 'conversation':
        url = url.replace(CID, 'wrong-conversation')
    elif change == 'locked':
        doc['is_locked'] = True
        expected = 402
    elif change == 'quarantined':
        doc['pre_pairing_quarantined'] = True
    elif change == 'removed':
        doc.pop('record_wal_original_v1')
    elif change == 'purge':
        doc['record_audio_removal_pending'] = True
    elif change == 'corrupt':
        blob = next(iter(world.bucket.rows.values()))
        blob['raw'] = bytes(len(blob['raw']))
    elif change == 'uncommitted':
        receipt['state'] = 'preparing'
    elif change == 'wrong_kind':
        receipt['schema'] = receipts.SCHEMA
    elif change == 'first_locked':
        chunks.rows[FIRST]['is_locked'] = True
    download = Blob.download_as_bytes
    reads = []

    def observe(self, **opts):
        reads.append(True)
        if change == 'during_get':
            chunks.rows[('users', UID)]['private_cloud_sync_enabled'] = False
        elif change == 'during_delete':
            doc['deleted'] = True
        elif change == 'during_quarantine':
            doc['pre_pairing_quarantined'] = True
        return download(self, **opts)

    monkeypatch.setattr(Blob, 'download_as_bytes', observe)
    response = client.get(url)
    assert response.status_code == expected
    assert len(reads) == int(change in ('corrupt', 'during_get', 'during_delete', 'during_quarantine'))
    assert world.bucket.attempts == 1


@pytest.mark.parametrize('side', ['first', 'target'])
@pytest.mark.parametrize('field', ['deleted_spans', 'pre_pairing_quarantined'])
def test_partial_deletion_or_quarantine_blocks_acceptance_and_readback(
    chunks, world, original_audio, client, monkeypatch, field, side
):
    row = chunks.rows[FIRST if side == 'first' else ROW_PATH]
    value = [{'start': 1, 'end': 2}] if field == 'deleted_spans' else True
    row[field] = value
    assert chunks.post(headers=chunks.signed).status_code == 409
    assert world.bucket.attempts == 0
    row.pop(field)
    job = chunks.post(headers=chunks.signed).json()['job_id']
    download = Blob.download_as_bytes

    def revoke(self, **opts):
        row[field] = value
        return download(self, **opts)

    monkeypatch.setattr(Blob, 'download_as_bytes', revoke)
    assert client.get(original_audio(job)).status_code == 404
    row.pop(field)
    with pytest.raises(receipts.HandoffConflict):
        receipts.read_status(world.client, NS, UID, job, poll=True)
    assert chunks.post(headers=chunks.signed).status_code == 409
    assert world.bucket.attempts == 1


@pytest.fixture
def visible_card(chunks, world, original_audio, monkeypatch):
    from routers import sync

    cid = 'visible-card'
    chunks.rows[ROW_PATH].update(recording=True, claims=[dict(conversation_id=cid)])
    card = dict(
        id=cid, v3_derived=True, status='completed', v3_recording_ids=[CID], recording_pieces=[dict(recording_id=CID)]
    )
    chunks.rows[('users', UID, 'conversations', cid)] = card
    monkeypatch.setattr(sync.sync_playback, 'get_conversation_playback_unavailable_fingerprint', lambda *_: None)
    monkeypatch.setattr(sync.sync_playback, 'enqueue_conversation_artifact_build', lambda *a, **kw: None)
    return card


@pytest.mark.parametrize(
    'change', ['no_claim', 'split', 'hidden', 'quarantine', 'deleted', 'partial', 'different', 'piece', 'purge']
)
def test_original_requires_a_visible_reciprocal_claim(chunks, world, visible_card, change):
    card = visible_card
    if change == 'no_claim':
        chunks.rows[ROW_PATH].pop('claims')
    elif change == 'split':
        chunks.rows[ROW_PATH]['claims'].append(dict(conversation_id='other-card'))
    elif change == 'different':
        card['v3_recording_ids'] = ['other']
    elif change == 'piece':
        card['recording_pieces'] = []
    else:
        card[
            dict(
                hidden='home_hidden',
                quarantine='pre_pairing_quarantined',
                deleted='deleted',
                partial='deleted_spans',
                purge='v3_audio_purge_pending',
            )[change]
        ] = True
    assert chunks.post(headers=chunks.signed).status_code in (409, 503)
    assert world.bucket.attempts == 0


def test_merge_with_projected_original_is_deferred(chunks, visible_card):
    from database import record_wal_merge

    assert record_wal_merge.plan_retention({'visible-card': visible_card}) == {}
    assert chunks.post(headers=chunks.signed).status_code == 202
    with pytest.raises(record_wal_merge.RetainedMergeDeferred):
        record_wal_merge.plan_retention({'visible-card': visible_card})


def test_rule_discard_before_acceptance(chunks, world, visible_card):
    visible_card.update(
        discarded=False, relevance_decision=dict(decided_by='rule', verdict='discard', reason='mic_check')
    )
    assert chunks.post(headers=chunks.signed).status_code == 409
    assert world.bucket.attempts == 0


@pytest.mark.parametrize('hidden_by_rule', [False, True])
def test_separate_playback_uses_visible_card_and_rechecks_claim(
    hidden_by_rule, chunks, world, client, visible_card, original_audio, monkeypatch
):
    card = visible_card
    result = chunks.post(headers=chunks.signed)
    assert result.status_code == 202, result.text
    job = result.json()['job_id']
    assert receipts.read_status(world.client, NS, UID, job, poll=True)['status'] == 'completed'
    prefix = f"/v1/sync/audio/{card['id']}/"
    assert client.get(prefix + 'urls').json()['original_file_ids'] == [job]
    assert client.get(original_audio(job)).status_code == 404
    assert client.get(prefix + job).content.startswith(b'RIFF')
    assert chunks.post(headers=chunks.signed).json() == result.json()
    download = Blob.download_as_bytes

    def disappear(self, **opts):
        if hidden_by_rule:
            card.update(
                discarded=False, relevance_decision=dict(decided_by='rule', verdict='discard', reason='mic_check')
            )
        else:
            card['home_hidden'] = True
        return download(self, **opts)

    monkeypatch.setattr(Blob, 'download_as_bytes', disappear)
    assert client.get(prefix + job).status_code == 404
    assert not client.get(prefix + 'urls').json()['original_file_ids']
    with pytest.raises(receipts.HandoffConflict):
        receipts.read_status(world.client, NS, UID, job, poll=True)


def test_concurrent_publish_preserves_real_authority_snapshot(chunks, world, monkeypatch):
    archive = original.Original.archive
    won = []

    def interleave(self, store, row, raw):
        if not won:
            won.append(archive(self, store, row, raw))
        return archive(self, store, row, raw)

    monkeypatch.setattr(original.Original, 'archive', interleave)
    result = chunks.post(headers=chunks.signed)
    assert result.status_code == 202, result.text
    assert result.json()['job_id'] == won[0]['job_id']
    assert world.bucket.attempts == 1
