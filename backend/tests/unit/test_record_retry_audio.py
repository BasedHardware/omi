"""Exact-file retry proof. All input, storage and authority are synthetic."""

import base64
from datetime import datetime, timedelta, timezone
import struct
import time

import google_crc32c
from google.api_core.exceptions import NotFound, PreconditionFailed
import pytest

from database.audio_chunk_metadata import audio_chunk_entry
from utils import encryption
from utils.batch_pipeline import record_retry_audio as retry
from utils.other import storage
from utils.sync.content_id import compute_sync_content_id

UID, CID = 'synthetic-owner', 'synthetic-record'
START = 1770000000
AT = datetime.fromtimestamp(START, timezone.utc)
ROW = dict(
    id=CID,
    record_lane_owner='batch_live_v1',
    private_cloud_sync_enabled=True,
    data_protection_level='enhanced',
    started_at=AT,
    finished_at=AT + timedelta(seconds=1),
)


class Blob:
    def __init__(self, bucket, name):
        self.bucket, self.name = bucket, name
        self.metadata = {}

    def upload_from_string(self, payload, **kwargs):
        assert kwargs['if_generation_match'] == 0
        if self.name in self.bucket.objects:
            raise PreconditionFailed('exists')
        self.bucket.objects[self.name] = [bytes(payload), dict(self.metadata), len(self.bucket.objects) + 1]
        self.reload()

    def reload(self, **kwargs):
        if self.name not in self.bucket.objects:
            raise NotFound('missing')
        data, self.metadata, self.generation = self.bucket.objects[self.name]
        self.size = len(data)
        self.metageneration = 1
        self.crc32c = base64.b64encode(google_crc32c.value(data).to_bytes(4, 'big')).decode()
        if kwargs.get('if_generation_match', self.generation) != self.generation:
            raise PreconditionFailed('replaced')

    def download_as_bytes(self, **kwargs):
        assert kwargs['if_metageneration_match'] == 1
        assert kwargs['if_generation_match'] == self.generation
        return self.bucket.objects[self.name][0]


class Bucket:
    name = storage.private_cloud_sync_bucket

    def __init__(self):
        self.objects = {}
        self.after_list = None

    def blob(self, name):
        return Blob(self, name)

    def listing(self, uid, cid, **kwargs):
        assert (uid, cid) == (UID, CID)
        assert kwargs['strict_refresh'] and kwargs['include_raw'] and kwargs['strict_raw']
        inventory = []
        for path in self.objects:
            if path.startswith('chunks/'):
                blob = self.blob(path)
                blob.reload()
                inventory.append(audio_chunk_entry(blob, source_identity=True, primary_bucket=self.name))
        if self.after_list:
            self.after_list()
        return inventory

    def chunks(self):
        return {k: v for k, v in self.objects.items() if k.startswith('chunks/')}


@pytest.fixture
def bucket(monkeypatch):
    bucket = Bucket()
    monkeypatch.setattr(storage, 'get_private_cloud_sync_bucket', lambda: bucket)
    monkeypatch.setattr(storage, 'list_audio_chunks', bucket.listing)
    monkeypatch.setattr(storage.users_db, 'get_user_private_cloud_sync_enabled', lambda uid: True)
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: 'enhanced')
    return bucket


def wal(tmp_path, *, second='1770000000.125', codec='pcm16', packet=None, mic=False):
    prefix = 'omimobilebatchphonemic' if mic else 'omimobilebatch'
    size = 320 if codec == 'opus_fs320' else 160
    path = tmp_path / f'audio_{prefix}{"a"*32}_{codec}_16000_1_fs{size}_{second}.bin'
    if packet is None:
        packet = b'\x02\x00' * size
    path.write_bytes(struct.pack('<I', len(packet)) + packet)
    return str(path)


def retain(paths, **kwargs):
    return retry.retain_retry_audio(
        UID,
        CID,
        kwargs.pop('row', ROW),
        paths,
        content_id=kwargs.pop('content_id', compute_sync_content_id(UID, paths)),
        check_authority=kwargs.pop('check_authority', lambda: True),
        create_chunk=retry.gap.create_gap_fill_chunk,
        deadline=kwargs.pop('deadline', time.monotonic() + 45),
        **kwargs,
    )


@pytest.mark.parametrize(
    'codec,packet,samples',
    [
        ('pcm16', b'\x02\x00' * 160, 160),
        ('pcm8', b'\x88' * 160, 160),
        ('opus', b'\xf0\xff\xfe', 160),
        ('opus_fs320', b'\xf8\xff\xfe', 320),
    ],
)
def test_real_archive_decode_and_exact_replay(tmp_path, bucket, codec, packet, samples):
    paths = [wal(tmp_path, codec=codec, packet=packet, mic=codec == 'pcm16')]
    assert retry.validate_retry_audio(UID, paths, content_id=compute_sync_content_id(UID, paths))
    storage.archive_mobile_batch_raw_files(UID, paths)
    result = retain(paths)
    assert result.end_frame - result.start_frame == samples
    assert result.audio_start == START + 0.125
    assert result.audio_end == START + 0.125 + samples / 16000
    assert len(result.proof_sha256) == 64
    assert retain(paths) == result
    assert len(bucket.objects) == 2
    assert len(result.chunks) == len(result.originals) == 1
    assert result.chunks[0].size == 2 * samples
    if codec == 'pcm16':
        raw = bucket.chunks()[result.chunks[0].path][0]
        assert encryption.decrypt_audio_chunk(raw, UID) == (packet, len(raw))


def test_retry_after_first_write_proves_both_files(tmp_path, bucket):
    paths = [wal(tmp_path, second='1770000000.135'), wal(tmp_path)]
    storage.archive_mobile_batch_raw_files(UID, paths, {'conversation_id': CID})
    with pytest.raises(ValueError, match='authority'):
        retain(paths, check_authority=lambda: not bucket.chunks())
    assert len(bucket.chunks()) == 1
    old = next(iter(bucket.chunks().values()))
    result = retain(paths)
    assert len(result.chunks) == 2
    assert result.chunks[0].generation == old[2]
    assert result.end_frame - result.start_frame == 320
    assert retain(paths[::-1]) == result


@pytest.mark.parametrize('second', ['1770000000.134999', '1770000000.131'])
def test_refuses_even_subsample_overlap(tmp_path, bucket, second):
    paths = [wal(tmp_path), wal(tmp_path, second=second)]
    storage.archive_mobile_batch_raw_files(UID, paths)
    assert not retry.validate_retry_audio(UID, paths, content_id=compute_sync_content_id(UID, paths))
    with pytest.raises(ValueError, match='overlapping'):
        retain(paths)
    assert not bucket.chunks()


@pytest.mark.parametrize(
    'patch',
    [
        dict(private_cloud_sync_enabled=False),
        dict(data_protection_level='e2ee'),
        dict(uses_custom_stt=True),
        dict(id='different'),
        dict(uid='other'),
        dict(deleted=True),
        dict(discarded=True),
        dict(sync_merged_into='other'),
        dict(record_lane_owner='other'),
        dict(record_audio_closed=True),
        dict(record_audio_partial={'version': 1}),
        dict(started_at=AT.replace(tzinfo=None)),
        dict(started_at=AT + timedelta(microseconds=125001)),
        dict(finished_at=AT + timedelta(microseconds=134999)),
    ],
)
def test_out_of_record_and_privacy_denied(tmp_path, bucket, patch):
    paths = [wal(tmp_path)]
    storage.archive_mobile_batch_raw_files(UID, paths)
    with pytest.raises(ValueError):
        retain(paths, row={**ROW, **patch})
    assert not bucket.chunks()


@pytest.mark.parametrize(
    'metadata',
    [{'conversation_id': 'other'}, {'conversation_ids': '["other"]'}, {'sha256': 'bad'}, {'encrypted': 'false'}],
)
def test_archive_binding(tmp_path, bucket, metadata):
    paths = [wal(tmp_path)]
    (path,) = storage.archive_mobile_batch_raw_files(UID, paths)
    bucket.objects[path][1].update(metadata)
    with pytest.raises(ValueError):
        retain(paths)
    assert not bucket.chunks()


def test_content_or_generation_change_never_proves(tmp_path, bucket):
    paths = [wal(tmp_path)]
    with pytest.raises(NotFound):
        retain(paths)
    (path,) = storage.archive_mobile_batch_raw_files(UID, paths)
    with pytest.raises(ValueError, match='upload changed'):
        retain(paths, content_id='wrong')
    assert not bucket.chunks()

    def replace():
        if bucket.chunks():
            bucket.objects[path][2] += 1

    bucket.after_list = replace
    with pytest.raises(PreconditionFailed):
        retain(paths)
    assert len(bucket.chunks()) == 1


def test_mismatched_replay_never_overwrites(tmp_path, bucket):
    paths = [wal(tmp_path)]
    storage.archive_mobile_batch_raw_files(UID, paths)
    first = retain(paths)
    changed = encryption.encrypt_audio_chunk(b'z' * 320, UID)
    bucket.objects[first.chunks[0].path][0] = changed
    with pytest.raises(ValueError, match='payload mismatch'):
        retain(paths)
    assert bucket.objects[first.chunks[0].path][0] == changed


def test_bad_input_and_deadline(tmp_path, bucket):
    paths = [wal(tmp_path)]
    with pytest.raises(TimeoutError):
        retain(paths, deadline=time.monotonic() - 1)
    with pytest.raises(ValueError, match='authority'):
        retain(paths, check_authority=lambda: False)
    for bad in [paths * 2, paths * 21, [wal(tmp_path, codec='aac')], [wal(tmp_path, packet=b'!')]]:
        assert not retry.validate_retry_audio(UID, bad, content_id=compute_sync_content_id(UID, bad))
    assert not bucket.objects


def test_prior_frame_and_storage_overlap_refused_before_writes(tmp_path, bucket):
    paths = [wal(tmp_path)]
    storage.archive_mobile_batch_raw_files(UID, paths)
    first = round((START + 0.125) * 16000)
    for earlier in [[{'start': first - 1, 'end': first + 1}], [{'start': first + 159, 'end': first + 500}], [None]]:
        with pytest.raises(ValueError, match='record retry span'):
            retain(paths, row={**ROW, 'record_retry_coverage': earlier})
    assert not bucket.chunks()
    retry.gap.create_gap_fill_chunk(b'\x00\x00' * 160, UID, CID, START + 0.124, 'enhanced', {}, bucket=bucket)
    with pytest.raises(ValueError, match='overlapping retained'):
        retain(paths)
    assert len(bucket.chunks()) == 1


def test_replay_from_wrong_generation_and_corrupt_last_original(tmp_path, bucket):
    paths = [wal(tmp_path), wal(tmp_path, second='1770000000.135')]
    first, last = storage.archive_mobile_batch_raw_files(UID, paths)
    old = bucket.objects[last][0]
    bucket.objects[last][0] = encryption.encrypt_audio_chunk(b'?' * (len(old) - 32), UID)
    with pytest.raises(ValueError, match='payload mismatch'):
        retain(paths)
    assert not bucket.chunks()
    bucket.objects[last][0] = old
    retain(paths)
    bucket.objects[first][2] += 1
    with pytest.raises(ValueError, match='metadata mismatch'):
        retain(paths)
    assert len(bucket.chunks()) == 2


def test_over_budget_and_bad_tail_are_local_refusals(tmp_path, bucket, monkeypatch):
    paths = [wal(tmp_path)]
    monkeypatch.setattr(retry, 'MAX_FILE_BYTES', 64)
    assert not retry.validate_retry_audio(UID, paths, content_id=compute_sync_content_id(UID, paths))
    monkeypatch.setattr(retry, 'MAX_FILE_BYTES', 16384)
    with open(paths[0], 'ab') as stream:
        stream.write(b'\x01')
    assert not retry.validate_retry_audio(UID, paths, content_id=compute_sync_content_id(UID, paths))
    assert not bucket.objects


@pytest.fixture
def partial(tmp_path, bucket):
    paths = [wal(tmp_path), wal(tmp_path, second='1770000000.135')]
    storage.archive_mobile_batch_raw_files(UID, paths)
    previous = retain(paths)
    return {
        **ROW,
        'record_retry_current_start': AT,
        'record_retry_current_end': ROW['finished_at'],
        'privacy_generation': 2,
        'record_upload_revision': 3,
        'record_audio_partial': dict(
            version=1,
            reason='tail_lagging',
            upload_revision=3,
            finished_at=ROW['finished_at'],
            retry_proof_sha256=previous.proof_sha256,
        ),
        'record_retry_partial': dict(
            version=1,
            audio_start=previous.audio_start,
            audio_spans=previous.audio_spans,
            audio_end=previous.audio_end,
            content_id=compute_sync_content_id(UID, paths),
            privacy_generation=2,
            proof_sha256=previous.proof_sha256,
        ),
        'record_retry_coverage': [dict(start=previous.start_frame, end=previous.end_frame)],
    }


@pytest.mark.parametrize('aged', [False, True])
def test_next_batch_replays_only_uncommitted_audio(tmp_path, bucket, partial, aged):
    if aged:
        del partial['record_audio_partial']['retry_proof_sha256']
    paths = [wal(tmp_path, second='1770000000.145'), wal(tmp_path, second='1770000000.155')]
    storage.archive_mobile_batch_raw_files(UID, paths)
    with pytest.raises(ValueError, match='authority'):
        retain(paths, row=partial, check_authority=lambda: len(bucket.chunks()) < 3)
    assert len(bucket.chunks()) == 3
    second = retain(paths, row=partial)
    assert second.start_frame == partial['record_retry_coverage'][0]['end']
    assert retain(paths[::-1], row=partial) == second
    assert len(bucket.chunks()) == 4
    with pytest.raises(ValueError, match='overlapping'):
        retain([wal(tmp_path), wal(tmp_path, second='1770000000.135')], row=partial)
    assert len(bucket.chunks()) == 4


@pytest.mark.parametrize(
    'key,value',
    [
        ('record_audio_partial', None),
        ('record_audio_partial.reason', 'other'),
        ('record_audio_partial.retry_proof_sha256', 'd' * 64),
        ('record_upload_revision', 4),
        ('record_retry_partial', None),
        ('record_retry_partial.proof_sha256', 'invalid'),
        ('record_retry_partial.content_id', 'invalid'),
        ('record_retry_partial.privacy_generation', 3),
        ('record_retry_partial.audio_start', START - 1),
        ('record_retry_partial.audio_end', START + 0.15),
        ('record_retry_partial.audio_end', float('nan')),
        ('privacy_generation', 1),
        ('record_retry_coverage', []),
        ('record_retry_coverage', [{'start': START * 16000 + 2001, 'end': START * 16000 + 2320}]),
        ('record_retry_coverage', [{'start': START * 16000 + 1999, 'end': START * 16000 + 2320}]),
    ],
)
def test_invalid_previous_partial_refuses_before_writing(tmp_path, bucket, partial, key, value):
    target, _, field = key.partition('.')
    if field:
        partial[target][field] = value
    else:
        partial[target] = value
    paths = [wal(tmp_path, second='1770000000.25')]
    storage.archive_mobile_batch_raw_files(UID, paths)
    with pytest.raises(ValueError):
        retain(paths, row=partial)
    assert len(bucket.chunks()) == 2


@pytest.mark.parametrize('second', ['1770000000.12499', '1770000000.14499'])
def test_partial_overlaps_prior_batch(tmp_path, bucket, partial, second):
    paths = [wal(tmp_path, second=second)]
    storage.archive_mobile_batch_raw_files(UID, paths)
    with pytest.raises(ValueError):
        retain(paths, row=partial)
    assert len(bucket.chunks()) == 2


def test_committed_chunk_missing_blocks_next_batch(tmp_path, bucket, partial):
    del bucket.objects[next(iter(bucket.chunks()))]
    paths = [wal(tmp_path, second='1770000000.25')]
    storage.archive_mobile_batch_raw_files(UID, paths)
    with pytest.raises(ValueError):
        retain(paths, row=partial)
    assert len(bucket.chunks()) == 1


def test_bound_tail_uses_current_barrier_and_never_moves_start(tmp_path, bucket, partial):
    partial['record_retry_current_start'] = AT + timedelta(microseconds=125000)
    current_end = AT + timedelta(microseconds=145000)
    partial['record_retry_current_end'] = current_end
    partial['record_audio_partial']['finished_at'] = current_end
    for second in ('1770000000.01', '1770000000.990001'):
        paths = [wal(tmp_path, second=second)]
        storage.archive_mobile_batch_raw_files(UID, paths)
        with pytest.raises(ValueError):
            retain(paths, row=partial)
    assert len(bucket.chunks()) == 2
    paths = [wal(tmp_path, second='1770000000.99')]
    storage.archive_mobile_batch_raw_files(UID, paths)
    assert retain(paths, row=partial).audio_end == START + 1


def test_prior_generation_changes_while_retaining_later_batch(tmp_path, bucket, partial):
    prior = next(iter(bucket.chunks().values()))
    paths = [wal(tmp_path, second='1770000000.25')]
    storage.archive_mobile_batch_raw_files(UID, paths)

    def replace():
        prior[2] += 1

    bucket.after_list = replace
    with pytest.raises(ValueError, match='incomplete retained proof'):
        retain(paths, row=partial)


def test_prior_marker_with_odd_sample_count_rounds_to_firestore_clock(tmp_path, bucket, partial):
    paths = [wal(tmp_path, second='1770000000.25'), wal(tmp_path, second='1770000000.26', packet=b'\x01\x00' * 3)]
    storage.archive_mobile_batch_raw_files(UID, paths)
    marker = retain(paths, row=partial)
    rounded = datetime.fromtimestamp(marker.audio_end, timezone.utc)
    assert rounded.timestamp() < marker.audio_end
    partial['record_retry_partial'].update(
        audio_start=marker.audio_start,
        audio_spans=marker.audio_spans,
        audio_end=marker.audio_end,
        proof_sha256=marker.proof_sha256,
        content_id=compute_sync_content_id(UID, paths),
    )
    partial['record_retry_current_end'] = rounded
    partial['record_audio_partial'].update(finished_at=rounded, retry_proof_sha256=marker.proof_sha256)
    partial['record_retry_coverage'].append(dict(start=marker.start_frame, end=marker.end_frame))
    new = [wal(tmp_path, second='1770000000.3')]
    storage.archive_mobile_batch_raw_files(UID, new)
    assert retain(new, row=partial).audio_start == START + 0.3


@pytest.mark.parametrize('continuation', [False, True])
def test_other_packet_cannot_inherit_partial_storage_before_commit(tmp_path, bucket, request, continuation):
    row = request.getfixturevalue('partial') if continuation else ROW
    count = len(bucket.chunks())
    first = [wal(tmp_path, second='1770000000.25'), wal(tmp_path, second='1770000000.26')]
    later = [wal(tmp_path, second='1770000000.5')]
    storage.archive_mobile_batch_raw_files(UID, first + later)
    with pytest.raises(ValueError, match='authority'):
        retain(first, row=row, check_authority=lambda: len(bucket.chunks()) == count)
    interrupted = bucket.chunks()
    assert len(interrupted) == count + 1
    with pytest.raises(ValueError, match='committed retry'):
        retain(later, row=row)
    assert bucket.chunks() == interrupted
    assert len(retain(first, row=row).chunks) == 2
    assert len(bucket.chunks()) == count + 2


@pytest.mark.parametrize('delay_us', [1, 1000, 30000, 2000000])
def test_separate_files_keep_wall_clock_gaps(tmp_path, bucket, delay_us):
    # The phone timestamps each new file independently when packets resume.
    second = START + 0.135 + delay_us / 1e6
    paths = [wal(tmp_path), wal(tmp_path, second=f'{second:.6f}')]
    storage.archive_mobile_batch_raw_files(UID, paths)
    result = retain(paths, row={**ROW, 'finished_at': AT + timedelta(seconds=3)})
    assert len(result.chunks) == 2
    assert [r.size for r in result.chunks] == [320, 320]
    assert result.audio_end == float(f'{second:.6f}') + 0.01
    assert [s['samples'] for s in result.audio_spans] == [160, 160]
    assert result.audio_spans[1]['capture'] == float(f'{second:.6f}')
    assert retain(paths[::-1], row={**ROW, 'finished_at': AT + timedelta(seconds=3)}) == result


def test_gap_can_be_filled_without_retranscribing_surrounding_files(tmp_path, bucket, partial):
    paths = [wal(tmp_path, second='1770000000.240017'), wal(tmp_path, second='1770000000.471039')]
    storage.archive_mobile_batch_raw_files(UID, paths)
    packet = retain(paths, row=partial)
    origin = partial['record_retry_partial']['audio_start']
    for source in packet.audio_spans:
        left = round(origin * 16000) + round((source['capture'] - origin) * 16000)
        partial['record_retry_coverage'].append(dict(start=left, end=left + source['samples']))
    hole = [wal(tmp_path, second='1770000000.300001')]
    storage.archive_mobile_batch_raw_files(UID, hole)
    result = retain(hole, row=partial)
    assert len(result.chunks) == 1 and result.chunks[0].size == 320
    assert len(bucket.chunks()) == 5


def test_cross_packet_negative_microsecond_does_not_round_away(tmp_path, bucket, partial):
    paths = [wal(tmp_path, second='1770000000.144999')]
    storage.archive_mobile_batch_raw_files(UID, paths)
    with pytest.raises(ValueError, match='overlapping'):
        retain(paths, row=partial)
    assert len(bucket.chunks()) == 2
