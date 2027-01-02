"""A merge deletes its sources, so stored audio it can't read must stop it unless another copy has it.

Every case runs the whole merge over the real listing. Only the bucket, the database and the
deletion itself are stand-ins.
"""

import hashlib
import json
import logging
import struct
import tracemalloc
from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from models.audio_file import AudioFile
from tests.unit.test_audio_custody_frames import frame
from tests.unit.test_audio_durable_outbox import host, remote  # noqa: F401 (fixture)
from tests.unit.test_raw_live_gapped_packs import native_opus  # noqa: F401
from utils.conversations import merge_conversations as merge
from utils.conversations.merge_skipped_audio import SkippedAudioNotCovered, require_skipped_audio_covered
from utils.other import audio_outbox, storage
from utils.other.audio_chunks import iter_audio_chunk_pcm
from utils.other.audio_framed_projection import upload_projection
from utils.other.live_audio_archive import LiveAudioArchive

UID, RATE, START = 'owner', 16000, 1000.0
PCM = struct.pack('<h', 7) * RATE  # one second


@pytest.fixture
def world(remote, monkeypatch, no_regional_merge_routes):  # noqa: F811
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: False)
    monkeypatch.setattr(merge, '_get_storage_client', lambda: storage._get_storage_client())
    monkeypatch.setattr(merge, 'private_cloud_sync_bucket', remote.name)
    monkeypatch.setattr(merge, 'owner_storage_write_gate', storage.owner_storage_write_gate)

    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    source = {
        'created_at': now,
        'started_at': now,
        'finished_at': now,
        'language': 'en',
        'source': 'omi',
    }
    remote.v3 = set()
    claim = dict(conversation_id='a', start=now, end=now + timedelta(seconds=10))
    monkeypatch.setattr(merge.media_disclosure, 'get_firestore_client', lambda: MagicMock())
    monkeypatch.setattr(
        merge.media_disclosure,
        '_load',
        lambda client, user, ids: {'rec': (dict(id='rec', recording=True, updated_at=now, claims=[claim]), False)},
    )
    monkeypatch.setattr(
        merge.conversations_db,
        'get_conversation',
        lambda uid, cid: {
            'id': cid,
            'transcript_segments': [dict(start=0, end=1, text='Synthetic', is_user=True)] if cid in remote.v3 else [],
            'v3_derived': cid in remote.v3,
            'v3_recording_ids': ['rec'] if cid in remote.v3 else [],
            **source,
            'finished_at': claim['end'] if remote.v3 else now,
        },
    )
    monkeypatch.setattr(
        merge.conversations_db,
        'create_audio_files_from_chunks',
        lambda uid, cid: [AudioFile(id='file', uid=uid, conversation_id=cid, chunk_timestamps=[START], duration=1.0)],
    )
    monkeypatch.setattr(merge, '_collect_all_photos', lambda *a, **kw: [])
    monkeypatch.setattr(merge.lifecycle_service, 'complete', lambda *a, **kw: None)
    monkeypatch.setattr(merge.lifecycle_service, 'create_processing_conversation', lambda *a, **kw: None)
    monkeypatch.setattr(merge.lifecycle_service.merge_jobs, 'checkpoint', lambda *a, **kw: None)
    remote.release = MagicMock()
    monkeypatch.setattr(merge.lifecycle_service.merge_jobs, 'reconcile', remote.release)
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


def assert_stopped(world, result, reason, *, objects=1):
    done, (line,) = result
    assert done is False
    world.delete_source.assert_not_called()
    world.release.assert_called_once_with('job', owner_epoch=1)
    assert not world.list_blobs(f'chunks/{UID}/merged/'), 'stopped before copying anything'
    assert f'outcome=stopped attempt=1 objects={objects} ' in line and line.endswith(f'reasons={reason}')
    assert UID not in line and 'raw-live' not in line


@pytest.mark.parametrize('reason', SKIPS)
def test_merge_stops_when_skipped_audio_has_no_other_copy(world, caplog, reason):
    SKIPS[reason](world)
    store_pack(world, 'b')
    assert_stopped(world, run_merge(world, caplog), reason)


def test_a_v3_sources_own_skipped_audio_stops_the_merge(world, caplog):
    """A v3 source's folder is erased too, so its skipped audio needs another copy as well (SCA-10656)."""
    world.v3.add('a')
    damaged_manifest(world)
    store_pack(world, 'b')
    assert_stopped(world, run_merge(world, caplog), 'invalid')


@pytest.mark.parametrize('reason', [reason for reason in SKIPS if reason != 'arrival_clock'])
def test_merge_goes_through_when_another_copy_covers_the_skipped_audio(world, caplog, reason):
    SKIPS[reason](world)
    store_chunk(world, START - 1, 3)
    done, (line,) = run_merge(world, caplog)
    assert done is True
    assert world.delete_source.call_count == 2
    assert 'outcome=covered attempt=1 objects=1 seconds=1.0 uncovered_seconds=0.0' in line


def test_time_alone_never_covers_a_pack_on_an_estimated_clock(world, caplog):
    metadata_case(clock_source='arrival_estimate')(world)
    store_chunk(world, START - 1, 3)  # Silence at the same time, not the pack's audio.
    assert_stopped(world, run_merge(world, caplog), 'arrival_clock')


def test_disabled_gapped_packs_stop_the_merge(world, monkeypatch, caplog):
    monkeypatch.setenv('RAW_LIVE_GAPPED_PACKS_ENABLED', 'false')
    set_metadata(store_pack(world, framed=False)[0], gap_count='1')
    assert_stopped(world, run_merge(world, caplog), 'disabled')


@pytest.mark.parametrize(
    'values',
    [
        {'capture_end': 'nan'},
        {'capture_end': '999.0'},
        {'capture_end': repr(START)},
        {'capture_start': 'inf', 'capture_end': 'inf'},
    ],
)
def test_a_pack_without_valid_times_stops_the_merge_even_beside_a_chunk(world, caplog, values):
    set_metadata(store_pack(world)[0], **values)
    store_chunk(world, START - 1, 3)
    assert_stopped(world, run_merge(world, caplog), 'bounds')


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


@pytest.mark.parametrize('framed', [True, False])
@pytest.mark.parametrize('held', [True, False])
def test_a_readable_pack_left_out_for_an_unmeasured_chunk_needs_the_same_audio_in_it(world, caplog, framed, held):
    store_pack(world, framed=framed)
    chunk = store_chunk(world, START, 1, measured=False)
    if held:
        chunk.data = PCM
        done, (line,) = run_merge(world, caplog)
        assert done is True and 'outcome=covered' in line and line.endswith('reasons=unmeasured_chunk')
    else:
        assert_stopped(world, run_merge(world, caplog), 'unmeasured_chunk')


@pytest.mark.parametrize('start', ['nan', 'inf', '-inf'])
@pytest.mark.parametrize('held', [True, False])
def test_a_chunk_whose_recorded_start_is_not_finite_counts_as_unmeasured(world, caplog, start, held):
    store_pack(world)
    chunk = store_chunk(world, START, 1)
    set_metadata(chunk, v2_start=start)
    if held:
        chunk.data = PCM
        done, (line,) = run_merge(world, caplog)
        assert done is True and 'outcome=covered' in line and line.endswith('reasons=unmeasured_chunk')
    else:
        assert_stopped(world, run_merge(world, caplog), 'unmeasured_chunk')


def tone(value, seconds=1.0):
    return struct.pack('<h', value) * round(RATE * seconds)


def gapped_capture(bucket, parts, cid='a', *, framed=True, start=START, level='standard'):
    frames = []
    offset = 0
    for i, part in enumerate(parts):
        frames.append(frame(part, start + 5 * i, i, offset, gap=i > 0))
        offset += len(part)
    receipt = audio_outbox.commit_pcm_window(
        UID,
        b''.join(parts),
        cid,
        start,
        RATE,
        f'root-{start}',
        0,
        frames,
        data_protection_level=level,
        framed=framed,
    )
    media = bucket.blob(receipt.path)
    if not framed:
        set_metadata(media, gap_count=str(len(parts) - 1))
    return media


@pytest.mark.parametrize('framed', [True, False])
@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_gapped_runs_can_cross_several_chunks_on_a_different_clock(world, caplog, framed, level):
    first, second = tone(1), tone(2)
    media = gapped_capture(world, [first, second], framed=framed)
    media.download_as_bytes = MagicMock(wraps=media.download_as_bytes)
    pieces = [tone(7) + first[:40], first[40:100], first[100:] + tone(8) + second[:100], second[100:]]
    for i, piece in enumerate(pieces):
        storage.upload_audio_chunks_batch(
            [{'data': piece, 'timestamp': START + 0.6 + i}], UID, 'a', level, sample_rate=RATE
        )
    # The ordinary playback inventory still returns the second run.
    assert any(c['path'] == media.name for c in storage.list_audio_chunks(UID, 'a'))
    done, (line,) = run_merge(world, caplog)
    assert done and 'outcome=covered' in line
    assert len(world.list_blobs(f'chunks/{UID}/merged/')) == len(pieces)
    media.download_as_bytes.assert_called_once()
    assert media.download_as_bytes.call_args.kwargs['if_generation_match'] == media.generation


@pytest.mark.parametrize(
    'parts, projected',
    [
        ([tone(1), tone(2)], tone(2) + tone(1)),
        ([tone(1), tone(1)], tone(1)),
        ([tone(1), tone(1)], tone(1, 1.5)),
        ([tone(1), tone(2)], tone(1) + tone(2)[:-2]),
        ([tone(1), tone(2)], b'x' + tone(1) + tone(2) + b'x'),
    ],
)
def test_capture_requires_distinct_ordered_sample_aligned_matches_in_its_own_source(world, caplog, parts, projected):
    gapped_capture(world, parts)
    store_chunk(world, START, 0, measured=False).data = projected
    store_chunk(world, START + 50, 0, cid='b', measured=False).data = b''.join(parts)
    assert_stopped(world, run_merge(world, caplog), 'unmeasured_chunk', objects=2)


def test_capture_match_cannot_bridge_an_unreadable_chunk(world, caplog):
    store_pack(world)
    store_chunk(world, START, 0, measured=False).data = PCM[:100]
    store_chunk(world, START + 1, 0, measured=False).data = b''
    store_chunk(world, START + 2, 0, measured=False).data = PCM[100:]
    assert_stopped(world, run_merge(world, caplog), 'unmeasured_chunk')


def test_capture_proof_respects_archive_read_switch(world, caplog, monkeypatch):
    store_pack(world)
    monkeypatch.setenv('AUDIO_ARCHIVE_READ_ENABLED', 'false')
    store_chunk(world, START, 0, measured=False).data = PCM
    assert_stopped(world, run_merge(world, caplog), 'unmeasured_chunk')


def test_one_match_cannot_cover_identical_runs_in_two_packs(world, caplog):
    for start in (START, START + 20):
        gapped_capture(world, [tone(1), tone(2)], start=start)
    store_chunk(world, START, 0, measured=False).data = tone(1) + tone(2)
    store_chunk(world, START + 20, 0, measured=False).data = tone(3) + tone(4)
    assert_stopped(world, run_merge(world, caplog), 'unmeasured_chunk', objects=4)


def test_short_capture_bounds_cannot_hide_a_final_sample(world, caplog):
    media, _ = store_pack(world, framed=False)
    set_metadata(media, capture_end=repr(START + 1 - 1 / RATE))
    store_chunk(world, START, 0, measured=False).data = PCM[:-2]
    assert_stopped(world, run_merge(world, caplog), 'unmeasured_chunk')


def test_same_bytes_at_a_different_sample_rate_do_not_cover(world, caplog):
    store_pack(world)
    chunk = store_chunk(world, START, 0, measured=False)
    chunk.data = PCM
    set_metadata(chunk, record_sample_rate='8000')
    assert_stopped(world, run_merge(world, caplog), 'unmeasured_chunk')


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


def store_framed_projection(bucket, cid, start, level, first, second):
    pcm = first + second
    frames = [frame(first, start), frame(second, start + 5, 1, len(first), gap=True)]
    receipt = audio_outbox.commit_pcm_window(
        UID, pcm, cid, start, RATE, 'root', 0, frames, data_protection_level=level, framed=True
    )
    chunk = {'data': pcm, 'custody_receipt': receipt.to_dict()}
    upload_projection(bucket, bucket, UID, cid, [chunk], level, RATE, storage.owner_storage_write_gate)
    return receipt


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_framed_playback_survives_two_merges_and_source_deletion(world, level, monkeypatch):
    monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '0')

    def delete_source(uid, cid, **kwargs):
        for prefix in ('chunks', 'raw-live', 'audio-outbox'):
            for blob in world.list_blobs(f'{prefix}/{uid}/{cid}/'):
                blob.delete(if_generation_match=blob.generation)

    world.delete_source.side_effect = delete_source
    expected = []
    windows = {}
    for i, cid in enumerate(('a', 'b', 'c')):
        start = START + 10 * i
        first, second = tone(2 * i + 1), tone(2 * i + 2, 0.5)
        store_framed_projection(world, cid, start, level, first, second)
        windows[start] = first + second
        expected.extend([(start, first), (start + 5, second)])

    for i, (source, cid, target) in enumerate((('a', 'b', 'merged'), ('merged', 'c', 'again')), start=2):
        assert merge.perform_merge_async(
            UID, [source, cid], reprocess=False, merge_job_id=f'job-{i}', merge_lease_epoch=1, merge_target_id=target
        )
        for old in (source, cid):
            for prefix in ('chunks', 'raw-live', 'audio-outbox'):
                assert not world.list_blobs(f'{prefix}/{UID}/{old}/')
        assert list(iter_audio_chunk_pcm(UID, target, lambda *args: True)) == expected[: 2 * i]
        projections = world.list_blobs(f'chunks/{UID}/{target}/')
        assert len(projections) == i
        assert len(world.list_blobs(f'raw-live/{UID}/{target}/')) == i
        assert len(world.list_blobs(f'audio-outbox/{UID}/{target}/')) == i
        assert not world.list_blobs(f'audio-outbox/{UID}/{target}/set-aside/')
        for blob in projections:
            receipt = audio_outbox.AudioReceipt(**json.loads(blob.metadata['framed_receipt']))
            assert receipt.conversation_id == target
            assert receipt.path.startswith(f'raw-live/{UID}/{target}/')
            assert receipt.manifest_path.startswith(f'audio-outbox/{UID}/{target}/')
            assert all(
                path.endswith('.enc') == (level == 'enhanced')
                for path in (blob.name, receipt.path, receipt.manifest_path)
            )
            assert audio_outbox.read_pcm(UID, receipt) == windows[receipt.start]


def test_framed_merge_keeps_sources_when_raw_bytes_fail_verification(world, caplog):
    receipt = store_framed_projection(world, 'a', START, 'standard', tone(1), tone(2))
    world.blob(receipt.path).data = b'corrupt'
    assert run_merge(world, caplog)[0] is False
    world.delete_source.assert_not_called()
    assert not world.list_blobs(f'chunks/{UID}/merged/')


def store_damaged_projection(bucket):
    """A projection exactly as Pusher writes it, whose receipt metadata is then damaged."""
    receipt = audio_outbox.commit_pcm_window(
        UID, PCM, 'a', START, RATE, 'root', 0, [frame(PCM, START)], data_protection_level='standard', framed=True
    )
    chunk = {'data': PCM, 'custody_receipt': asdict(receipt)}
    (path,) = upload_projection(bucket, bucket, UID, 'a', [chunk], 'standard', RATE, lambda *a: nullcontext())
    set_metadata(bucket.blob(path), framed_receipt='damaged')
    return receipt


def test_a_damaged_projection_stops_the_merge_when_its_pack_is_gone(world, caplog):
    receipt = store_damaged_projection(world)
    world.blob(receipt.path).data = world.blob(receipt.manifest_path).data = None
    assert_stopped(world, run_merge(world, caplog), 'projection')


def test_a_damaged_projection_is_covered_by_its_readable_pack(world, caplog):
    store_damaged_projection(world)
    done, (line,) = run_merge(world, caplog)
    assert done is True
    assert 'outcome=covered attempt=1 objects=1 seconds=1.0 uncovered_seconds=0.0' in line


@pytest.mark.parametrize('seconds', [0.05, 1 / 48000])
@pytest.mark.parametrize('covered', [True, False])
def test_a_tiny_pack_still_needs_another_copy(world, caplog, seconds, covered):
    set_metadata(store_pack(world)[0], codec='unknown', capture_end=repr(START + seconds))
    if covered:
        store_chunk(world, START, 1)
        assert run_merge(world, caplog)[0] is True
    else:
        assert_stopped(world, run_merge(world, caplog), 'codec')


def test_a_hole_inside_a_skipped_pack_stops_the_merge(world, caplog):
    damaged_manifest(world)
    store_chunk(world, START, 0.5)
    store_chunk(world, START + 0.55, 0.45)
    assert_stopped(world, run_merge(world, caplog), 'invalid')


def test_the_other_source_does_not_count_as_cover(world, caplog):
    damaged_manifest(world)
    store_chunk(world, START - 1, 3, 'b')
    assert_stopped(world, run_merge(world, caplog), 'invalid')


@pytest.mark.parametrize('covered', [False, True])
def test_raw_audio_keeps_its_source_while_archive_reads_are_off(world, monkeypatch, caplog, covered):
    """The switch still stops every raw read: only chunks are copied, and raw audio without one stays."""
    monkeypatch.setenv('AUDIO_ARCHIVE_READ_ENABLED', 'false')
    monkeypatch.setattr(storage, 'read_pack', MagicMock(side_effect=AssertionError('raw audio was read')))
    store_pack(world)
    if covered:
        store_chunk(world, START, 1)
    done, _ = run_merge(world, caplog)
    assert done is covered
    assert bool(world.delete_source.call_count) is covered
    storage.read_pack.assert_not_called()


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


def store_old_pusher_windows(bucket, windows, projected, *, level='standard'):
    """A session without a capture clock: one pack per window on an arrival clock, one joined chunk."""
    at = START
    for index, pcm in enumerate(windows):
        audio_outbox.commit_pcm_window(
            UID,
            pcm,
            'a',
            at,
            RATE,
            'root',
            index,
            [frame(pcm, at, index)],
            data_protection_level=level,
            clock_source='arrival_estimate',
        )
        at += len(pcm) / 2 / RATE + 0.02  # Network jitter moves the next estimate.
    if projected:
        storage.upload_audio_chunks_batch(
            [{'data': b''.join(projected), 'timestamp': START}], UID, 'a', level, sample_rate=RATE
        )


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize('windows', [[tone(1)], [tone(1), tone(2, 0.5), tone(3)]])
def test_a_projection_with_the_same_audio_covers_its_estimated_clock_packs(world, caplog, windows, level):
    store_old_pusher_windows(world, windows, windows, level=level)
    done, (line,) = run_merge(world, caplog)
    assert done is True
    assert f'outcome=covered attempt=1 objects={len(windows)}' in line and 'uncovered_seconds=0.0' in line
    assert len(world.list_blobs(f'chunks/{UID}/merged/')) == 1


@pytest.mark.parametrize(
    'projected',
    [
        None,
        [tone(9), tone(9)],  # Unrelated audio at the same time and of the same length.
        [tone(1), tone(2, 0.5)],  # The second window was only partly projected.
        [tone(2), tone(1)],  # Same bytes in another order: only the later match is proven.
    ],
)
def test_a_projection_without_the_same_audio_does_not_cover(world, caplog, projected):
    store_old_pusher_windows(world, [tone(1), tone(2)], projected)
    done, (line,) = run_merge(world, caplog)
    assert done is False and 'outcome=stopped attempt=1 objects=2' in line
    world.delete_source.assert_not_called()


def test_an_unreadable_projection_does_not_cover(world, caplog):
    store_old_pusher_windows(world, [tone(1)], [tone(1)], level='enhanced')
    (chunk,) = world.list_blobs(f'chunks/{UID}/a/')
    chunk.data = chunk.data[:-3]
    done, _ = run_merge(world, caplog)
    assert done is False
    world.delete_source.assert_not_called()


def test_a_projection_read_that_times_out_is_retryable_and_not_missing_audio(world, caplog):
    store_old_pusher_windows(world, [tone(1)], [tone(1)])
    (chunk,) = world.list_blobs(f'chunks/{UID}/a/')
    chunk.download_as_bytes = MagicMock(side_effect=TimeoutError('read timed out'))
    assert run_merge(world, caplog) == (False, [])
    world.delete_source.assert_not_called()
    world.release.assert_not_called()
    chunk.download_as_bytes.assert_called_once()


def test_a_projection_replaced_after_the_check_is_not_copied(world, caplog):
    store_old_pusher_windows(world, [tone(1), tone(2)], [tone(1), tone(2)])
    (chunk,) = world.list_blobs(f'chunks/{UID}/a/')
    read = chunk.download_as_bytes

    def replaced_after_read(**kwargs):
        data = read(**kwargs)
        chunk.data, chunk.generation = tone(1), chunk.generation + 1
        return data

    chunk.download_as_bytes = replaced_after_read
    done, _ = run_merge(world, caplog)
    assert done is False and 'exception_type=PreconditionFailed' in caplog.text
    world.delete_source.assert_not_called()
    world.release.assert_not_called()


def test_a_failed_release_leaves_the_job_to_the_sweeper(world, caplog):
    damaged_manifest(world)
    world.release.side_effect = ConnectionError('unavailable')
    done, _ = run_merge(world, caplog)
    assert done is False and 'outcome=release_failed exception_type=ConnectionError' in caplog.text


@pytest.mark.parametrize('same', [True, False])
def test_a_three_hour_recording_is_checked_one_chunk_at_a_time(same):
    """180 windows of a minute in 18 chunks: 346 MB of audio, of which only one chunk is held."""
    minute, per_chunk = 60 * RATE * 2, 10

    def pcm(index):
        return struct.pack('<h', index + 1) * (minute // 2)

    skipped = [
        {
            'reason': 'arrival_clock',
            'start': START + index * 60.02,
            'end': START + index * 60.02 + 60,
            'sample_rate': RATE,
            'pcm_sha256': hashlib.sha256(pcm(index)).hexdigest(),
        }
        for index in range(180)
    ]
    chunks = [{'timestamp': round(skipped[i]['start'], 3), 'first': i} for i in range(0, 180, per_chunk)]
    reads = []

    def read_chunk(chunk):
        reads.append(chunk['first'])
        return b''.join(pcm(i if same else 500) for i in range(chunk['first'], chunk['first'] + per_chunk))

    tracemalloc.start()
    try:
        if same:
            require_skipped_audio_covered([(chunks, skipped)], attempt=1, read_chunk=read_chunk)
        else:
            with pytest.raises(SkippedAudioNotCovered):
                require_skipped_audio_covered([(chunks, skipped)], attempt=1, read_chunk=read_chunk)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert reads == [chunk['first'] for chunk in chunks], 'each chunk is read once'
    assert peak < 4 * per_chunk * minute


async def store_phone_hour(cid, start, shift, mismatch):
    """Listen archives gapped minutes. Pusher joins pairs of 45 s arrival windows into 90 s chunks."""
    phone = host()
    phone.request.source = 'phone'
    archive = LiveAudioArchive(phone)

    def samples(at, seconds):
        return b''.join(tone(i + 1) for i in range(at, at + seconds))

    for at in range(0, 3600, 60):
        timestamp = start + at + (at // 60) * 0.125
        await archive.append(samples(at, 20), cid, timestamp, RATE * 20)
        tail = samples(at + 20, 40)
        if mismatch and at == 3540:
            tail = tail[:-2] + b'\x00\x00'
        await archive.append(tail, cid, timestamp + 20.125, RATE * 40)
        # The synthetic clock skips the minute in which Listen would commit this pack.
        await archive.ensure_durable()
    await archive.close()
    assert len(phone.events) == 60

    batch = []
    for index, at in enumerate(range(0, 3600, 45)):
        pcm = samples(at, 45)
        arrival = start + shift + at + index * 0.02
        audio_outbox.commit_pcm_window(
            UID,
            pcm,
            cid,
            arrival,
            RATE,
            'pusher',
            index,
            [frame(pcm, arrival, index)],
            data_protection_level='standard',
            clock_source='arrival_estimate',
        )
        batch.append({'data': pcm, 'timestamp': arrival})
        if len(batch) == 2:
            storage.upload_audio_chunks_batch(batch, UID, cid, 'standard', sample_rate=RATE)
            batch = []


@pytest.mark.slow
@pytest.mark.parametrize('mismatch', [False, True])
async def test_two_hour_long_phone_recordings_merge_only_with_exact_copies(world, caplog, monkeypatch, mismatch):
    monkeypatch.setenv('AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED', 'false')
    monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '100')
    await store_phone_hour('a', 3600, 53, False)
    await store_phone_hour('b', 10800, -30, mismatch)
    originals = world.list_blobs(f'chunks/{UID}/')
    assert len(originals) == 80
    result = run_merge(world, caplog)
    if mismatch:
        assert_stopped(world, result, 'arrival_clock,unmeasured_chunk', objects=400)
        assert world.list_blobs(f'chunks/{UID}/') == originals
        assert len(world.list_blobs(f'raw-live/{UID}/')) == 280
    else:
        done, (line,) = result
        assert done and 'outcome=covered attempt=1 objects=400' in line
        assert world.delete_source.call_count == 2
        merged = world.list_blobs(f'chunks/{UID}/merged/')
        assert len(merged) == len(originals)
        for original in originals:
            assert world.blob(f"chunks/{UID}/merged/{original.name.split('/')[-1]}").data == original.data


@pytest.mark.parametrize('projection', ['streaming', 'changed', 'fresh'])
async def test_live_opus_requires_streaming_samples_across_chunks(
    world, caplog, monkeypatch, native_opus, projection  # noqa: F811
):
    monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', '100')
    phone = host()
    phone.request.codec = 'opus'
    archive = LiveAudioArchive(phone)
    encoder = native_opus.Encoder(RATE, 1, native_opus.APPLICATION_VOIP)
    decoder = native_opus.Decoder(RATE, 1)
    fresh = native_opus.Decoder(RATE, 1)
    # The socket decoder already has history when a new archive pack starts.
    packets = [encoder.encode(struct.pack('<h', value) * 320, 320) for value in (12000, -6000, 3000)]
    decoder.decode(packets[0], 1920)
    streamed = replay = b''
    for i, packet in enumerate(packets[1:]):
        decoded = decoder.decode(packet, 1920)
        streamed += decoded
        replay += fresh.decode(packet, 1920)
        await archive.append(packet, 'a', START + i * 0.2, 320, decoded=decoded)
    await archive.close()
    assert len(phone.events) == 1
    assert streamed != replay
    pcm = replay if projection == 'fresh' else streamed
    if projection == 'changed':
        pcm = pcm[:-1] + bytes([pcm[-1] ^ 1])
    for i, piece in enumerate((pcm[:800], pcm[800:])):
        storage.upload_audio_chunks_batch(
            [{'data': piece, 'timestamp': START + 0.01 + i}], UID, 'a', 'standard', sample_rate=RATE
        )
    result = run_merge(world, caplog)
    if projection == 'streaming':
        assert result[0] and world.delete_source.call_count == 2
        assert len(world.list_blobs(f'chunks/{UID}/merged/')) == 2
    else:
        assert_stopped(world, result, 'unmeasured_chunk', objects=2)
