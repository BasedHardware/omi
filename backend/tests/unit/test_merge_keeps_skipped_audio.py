"""A merge deletes its sources, so stored audio it can't read must stop it unless another copy has it.

Every case runs the whole merge over the real listing. Only the bucket, the database and the
deletion itself are stand-ins.
"""

import io
import logging
import struct
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from models.audio_file import AudioFile
from tests.unit.test_audio_custody_frames import frame
from tests.unit.test_audio_durable_outbox import Blob, remote  # noqa: F401 (fixture)
from utils.conversations import merge_conversations as merge
from utils.other import audio_outbox, storage

UID, RATE, START = 'owner', 16000, 1000.0
PCM = struct.pack('<h', 7) * RATE  # one second


def open_for_write(blob, mode, *, if_generation_match, **kwargs):
    class Writer(io.BytesIO):
        def close(self):
            if not self.closed:
                blob.upload_from_string(self.getvalue(), if_generation_match=if_generation_match)
            super().close()

    return Writer()


@pytest.fixture
def world(remote, monkeypatch):  # noqa: F811
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: False)
    monkeypatch.setattr(merge, '_get_storage_client', lambda: storage._get_storage_client())
    monkeypatch.setattr(merge, 'private_cloud_sync_bucket', remote.name)
    monkeypatch.setattr(merge, 'owner_storage_write_gate', storage.owner_storage_write_gate)

    def copy_blob(source, bucket, name, *, if_generation_match, retry):
        copy = bucket.blob(name)
        copy.metadata = dict(source.stored_metadata)
        copy.upload_from_string(source.data, if_generation_match=0)

    monkeypatch.setattr(remote, 'copy_blob', copy_blob, raising=False)
    monkeypatch.setattr(Blob, 'exists', lambda blob: blob.data is not None, raising=False)
    monkeypatch.setattr(Blob, 'open', open_for_write, raising=False)
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    source = {'created_at': now, 'started_at': now, 'finished_at': now, 'language': 'en', 'source': 'omi'}
    monkeypatch.setattr(
        merge.conversations_db, 'get_conversation', lambda uid, cid: {'id': cid, 'transcript_segments': [], **source}
    )
    monkeypatch.setattr(
        merge.conversations_db,
        'create_audio_files_from_chunks',
        lambda uid, cid: [AudioFile(id='file', uid=uid, conversation_id=cid, chunk_timestamps=[START], duration=1.0)],
    )
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *a, **kw: [])
    monkeypatch.setattr(merge, 'is_audio_merge_dispatch_enabled', lambda: False)
    monkeypatch.setattr(merge.lifecycle_service, 'complete', lambda *a, **kw: None)
    monkeypatch.setattr(merge.lifecycle_service, 'create_processing_conversation', lambda *a, **kw: None)
    monkeypatch.setattr(merge.lifecycle_service.merge_jobs, 'checkpoint', lambda *a, **kw: None)
    from database import review_overlay_merge
    from utils import notification_dispatch

    monkeypatch.setattr(review_overlay_merge, 'transfer', lambda *a, **kw: False)
    monkeypatch.setattr(notification_dispatch, 'dispatch_merge_completed', lambda *a, **kw: None)
    remote.delete_source = MagicMock()
    monkeypatch.setattr(merge, '_delete_conversation_and_related_data', remote.delete_source)
    return remote


def store_pack(bucket, cid='a', *, framed=True, start=START):
    receipt = audio_outbox.commit_pcm_window(
        UID, PCM, cid, start, RATE, 'root', 0, [frame(PCM, start)], data_protection_level='standard', framed=framed
    )
    return bucket.blob(receipt.path), bucket.blob(receipt.manifest_path)


def store_chunk(bucket, start, seconds, cid='a', *, measured=True):
    """The encoded copy playback normally uses."""
    blob = bucket.blob(f'chunks/{UID}/{cid}/{start:.3f}.bin')
    if measured:
        blob.metadata = {'v2_start': repr(start), 'v2_samples': str(round(seconds * RATE)), 'v2_sample_rate': str(RATE)}
    blob.upload_from_string(b'\0' * round(seconds * RATE) * 2, if_generation_match=0)
    return blob


def set_metadata(blob, **values):
    blob.metadata = blob.stored_metadata = {**blob.stored_metadata, **values}


def damaged_manifest(bucket):
    store_pack(bucket)[1].data = b'not a manifest'


def missing_manifest(bucket):
    media, manifest = store_pack(bucket, framed=False)
    set_metadata(media, gap_count='1')
    manifest.data = None


def ambiguous_manifest(bucket):
    media, manifest = store_pack(bucket, framed=False)
    set_metadata(media, gap_count='1')
    second = bucket.blob(manifest.name + '.second')
    second.metadata = dict(manifest.stored_metadata)
    second.upload_from_string(manifest.data, if_generation_match=0)


def metadata_case(**values):
    return lambda bucket: set_metadata(store_pack(bucket)[0], **values)


SKIPS = {
    'invalid': damaged_manifest,
    'missing_manifest': missing_manifest,
    'ambiguous_manifest': ambiguous_manifest,
    'codec': metadata_case(codec='unknown'),
    'channels': metadata_case(channels='2'),
    'layout': metadata_case(source_layout='stereo'),
    'arrival_clock': metadata_case(clock_source='arrival_estimate'),
}


def run_merge(world, caplog):
    with caplog.at_level(logging.WARNING):
        done = merge.perform_merge_async(
            UID, ['a', 'b'], reprocess=False, merge_job_id='job', merge_lease_epoch=1, merge_target_id='merged'
        )
    lines = [r.getMessage() for r in caplog.records if 'event=conversation_merge_skipped_audio' in r.getMessage()]
    return done, lines


def assert_stopped(world, result, reason):
    done, (line,) = result
    assert done is False
    world.delete_source.assert_not_called()
    assert not world.list_blobs(f'chunks/{UID}/merged/'), 'stopped before copying anything'
    assert 'outcome=stopped attempt=1 objects=1' in line and line.endswith(f'reasons={reason}')
    assert UID not in line and 'raw-live' not in line


@pytest.mark.parametrize('reason', SKIPS)
def test_merge_stops_when_skipped_audio_has_no_other_copy(world, caplog, reason):
    SKIPS[reason](world)
    store_pack(world, 'b')
    assert_stopped(world, run_merge(world, caplog), reason)


@pytest.mark.parametrize('reason', SKIPS)
def test_merge_goes_through_when_another_copy_covers_the_skipped_audio(world, caplog, reason):
    SKIPS[reason](world)
    store_chunk(world, START - 1, 3)
    done, (line,) = run_merge(world, caplog)
    assert done is True
    assert world.delete_source.call_count == 2
    assert 'outcome=covered attempt=1 objects=1 seconds=1.0 uncovered_seconds=0.0' in line


def test_disabled_gapped_packs_stop_the_merge(world, monkeypatch, caplog):
    monkeypatch.setenv('RAW_LIVE_GAPPED_PACKS_ENABLED', 'false')
    set_metadata(store_pack(world, framed=False)[0], gap_count='1')
    assert_stopped(world, run_merge(world, caplog), 'disabled')


@pytest.mark.parametrize('values', [{'capture_end': 'nan'}, {'capture_end': '999.0'}])
def test_a_pack_without_valid_times_stops_the_merge_even_beside_a_chunk(world, caplog, values):
    set_metadata(store_pack(world)[0], **values)
    store_chunk(world, START - 1, 3)
    assert_stopped(world, run_merge(world, caplog), 'bounds')


def test_a_pack_that_holds_no_audio_does_not_stop_the_merge(world, caplog):
    set_metadata(store_pack(world)[0], capture_end=repr(START))
    assert run_merge(world, caplog) == (True, [])


@pytest.mark.parametrize('covered, stops', [(0.95, False), (0.5, True)])
def test_only_a_clock_edge_may_stay_uncovered(world, caplog, covered, stops):
    damaged_manifest(world)
    store_chunk(world, START, covered)
    done, _ = run_merge(world, caplog)
    assert done is not stops
    assert bool(world.delete_source.call_count) is not stops


def test_a_chunk_without_a_recorded_length_does_not_prove_coverage(world, caplog):
    damaged_manifest(world)
    store_chunk(world, START, 1, measured=False)
    assert_stopped(world, run_merge(world, caplog), 'invalid')


def test_a_readable_pack_covers_a_damaged_copy_of_the_same_second(world, caplog):
    damaged_manifest(world)
    receipt = audio_outbox.commit_pcm_window(
        UID, PCM, 'a', START, RATE, 'other', 0, [frame(PCM, START)], data_protection_level='standard', framed=True
    )
    assert world.blob(receipt.path).data
    done, (line,) = run_merge(world, caplog)
    assert done is True and 'outcome=covered' in line


def test_encoded_audio_the_listing_cannot_place_stops_the_merge(world, caplog):
    store_chunk(world, START, 1)
    odd = world.blob(f'chunks/{UID}/a/not-a-time.bin')
    odd.upload_from_string(PCM, if_generation_match=0)
    assert_stopped(world, run_merge(world, caplog), 'name')


def test_a_projection_with_a_damaged_receipt_stops_the_merge(world, caplog):
    chunk = store_chunk(world, START, 1)
    set_metadata(chunk, framed_receipt='damaged')
    assert_stopped(world, run_merge(world, caplog), 'projection')


def test_raw_audio_keeps_its_source_while_archive_reads_are_off(world, monkeypatch, caplog):
    monkeypatch.setattr(storage.audio_archive, 'admitted', lambda uid, phase: False)
    store_pack(world)
    done, _ = run_merge(world, caplog)
    assert done is False
    world.delete_source.assert_not_called()


def test_an_ordinary_merge_logs_nothing(world, caplog):
    store_pack(world)
    store_pack(world, 'b', start=START + 10)
    assert run_merge(world, caplog) == (True, [])
    assert len(world.list_blobs(f'chunks/{UID}/merged/')) == 2


def test_a_bridge_that_keeps_its_sources_still_copies_what_it_can_read(world):
    damaged_manifest(world)
    store_chunk(world, START + 5, 1)
    merge.copy_sync_bridge_audio(UID, 'a', 'merged')
    assert len(world.list_blobs(f'chunks/{UID}/merged/')) == 1
