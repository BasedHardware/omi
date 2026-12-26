"""A merge deletes its sources. Raw audio left out only because other audio has the same time must move along."""

import hashlib
import struct
import zlib
from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from tests.unit.test_audio_durable_outbox import Blob, remote  # noqa: F401 (fixture)
from tests.unit.test_merge_keeps_skipped_audio import (
    PCM,
    RATE,
    START,
    UID,
    gapped_capture,
    run_merge,
    set_metadata,
    store_damaged_projection,
    tone,
    world,  # noqa: F401 (fixture)
)
from tests.unit.test_audio_custody_frames import frame
from utils.batch_pipeline import record_orphan_repair
from utils.conversations import merge_carried_audio, merge_conversations as merge, merge_skipped_audio as skipped_audio
from utils.other import audio_outbox, storage

noise = [struct.pack(f'<{RATE}h', *((i * 7919 * (n + 3)) % 20011 - 10005 for i in range(RATE))) for n in range(6)]


@pytest.fixture(autouse=True)
def checksums(monkeypatch):
    """A repeated merge tells its own copies by the checksum that storage lists."""
    monkeypatch.setattr(Blob, 'crc32c', property(lambda blob: str(zlib.crc32(blob.data or b''))), raising=False)


def raw(bucket, start, pcm, cid='a', *, root='phone', level='standard', framed=True):
    receipt = audio_outbox.commit_pcm_window(
        UID, pcm, cid, start, RATE, root, 0, [frame(pcm, start)], data_protection_level=level, framed=framed
    )
    return bucket.blob(receipt.path)


def played(start, pcm, cid='a', *, level='standard'):
    """The file a person hears, as Pusher writes it."""
    span = {'start': start, 'samples': len(pcm) // 2, 'sample_rate': RATE}
    storage.upload_audio_chunks_batch([{'timestamp': start, 'data': pcm, 'span': span}], UID, cid, level)


def heard(cid):
    """What the recording's playback list holds: times and exact sound."""
    return [
        (
            chunk['timestamp'],
            hashlib.sha256(
                storage.download_audio_chunks_and_merge(
                    UID, cid, [chunk['timestamp']], fill_gaps=False, sample_rate=RATE, listed_chunks=[chunk]
                )
            ).hexdigest(),
        )
        for chunk in storage.list_audio_chunks(UID, cid, require_archive=True)
    ]


def kept(bucket, cid='merged'):
    """The sound in the recording's raw audio."""
    return [
        storage.read_pack(bucket, blob.name, UID, sample_rate=RATE)
        for blob in bucket.list_blobs(f'raw-live/{UID}/{cid}/')
    ]


def set_aside(bucket, cid='merged'):
    """Audio nothing could read before the merge. No listing may meet it."""
    prefix = f'audio-outbox/{UID}/{cid}/{merge_carried_audio.SET_ASIDE}/'
    return [blob.data for blob in bucket.list_blobs(prefix)]


def really_delete(world, monkeypatch):
    """The sources' own folders go, as the last step of a merge does."""
    monkeypatch.setattr(storage, '_delete_owner_bucket_prefix', lambda bucket, prefix, **kw: wipe(bucket, prefix))
    monkeypatch.setattr(storage, 'delete_owner_bucket_prefix', lambda bucket, prefix, **kw: wipe(bucket, prefix))
    monkeypatch.setattr(storage.audio_purge, 'delete_linked_originals', lambda *a, **kw: None)
    world.delete_source.side_effect = lambda uid, cid, **kw: storage.delete_conversation_audio_files(uid, cid)


def wipe(bucket, prefix):
    for blob in bucket.list_blobs(prefix):
        blob.data = None
    return 0


@pytest.mark.parametrize('framed', [True, False])
@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_a_second_connection_with_other_sound_does_not_cost_the_first_its_end(
    world, monkeypatch, caplog, level, framed
):
    """The first connection's last second was never made into a file. The next one starts a second before its end."""
    really_delete(world, monkeypatch)
    first = noise[0] + noise[1]
    raw(world, START, first, level=level, framed=framed)
    played(START + 1, noise[2] + noise[3], level=level)
    before = heard('a')
    assert run_merge(world, caplog) == (True, [])
    assert not world.list_blobs(f'raw-live/{UID}/a/')
    assert kept(world) == [first]
    assert heard('merged') == before, 'nothing new is played'


def test_a_merge_of_a_merge_moves_it_on_before_the_old_copy_goes(world, monkeypatch, caplog):
    really_delete(world, monkeypatch)
    raw(world, START, noise[0] + noise[1])
    played(START + 1, noise[2] + noise[3])
    assert run_merge(world, caplog)[0] is True
    before = heard('merged')
    there = []
    erase = world.delete_source.side_effect

    def erase_after_a_look(uid, cid, **kwargs):
        there.append((cid, len(kept(world, 'merged')), len(kept(world, 'again'))))
        erase(uid, cid, **kwargs)

    world.delete_source.side_effect = erase_after_a_look
    assert merge.perform_merge_async(
        UID, ['merged', 'c'], reprocess=False, merge_job_id='job2', merge_lease_epoch=1, merge_target_id='again'
    )
    assert there[0] == ('merged', 1, 1), 'the new recording has it before the old one is erased'
    assert not world.list_blobs(f'raw-live/{UID}/merged/')
    assert kept(world, 'again') == [noise[0] + noise[1]]
    assert heard('again') == before


@pytest.mark.parametrize(
    'file, start',
    [
        (noise[0], START),  # The same bytes.
        (noise[0], START + 0.004),
        (noise[0][:-2] + b'\x01\x00', START),  # One sample differs.
        (noise[1], START),
        (noise[1] + noise[2], START - 0.5),  # The file reaches over both ends.
    ],
    ids=['equal', 'shifted', 'one sample', 'other sound', 'longer'],
)
def test_whatever_the_file_holds_the_raw_audio_moves_along(world, monkeypatch, caplog, file, start):
    really_delete(world, monkeypatch)
    raw(world, START, noise[0])
    played(start, file)
    before = heard('a')
    assert run_merge(world, caplog) == (True, [])
    assert kept(world) == [noise[0]]
    assert heard('merged') == before


def test_a_file_that_cannot_be_read_does_not_cost_the_raw_audio(world, monkeypatch, caplog):
    really_delete(world, monkeypatch)
    raw(world, START, PCM, level='enhanced')
    played(START, PCM, level='enhanced')
    (chunk,) = world.list_blobs(f'chunks/{UID}/a/')
    chunk.data = b'broken'
    assert run_merge(world, caplog) == (True, [])
    assert kept(world) == [PCM]


@pytest.mark.parametrize('framed', [True, False])
def test_a_pack_with_a_gap_keeps_its_times(world, monkeypatch, caplog, framed):
    really_delete(world, monkeypatch)
    gapped_capture(world, [noise[0], noise[1]], framed=framed)  # Five seconds apart.
    played(START, noise[2])
    before = heard('a')
    assert len(before) == 2
    assert run_merge(world, caplog) == (True, [])
    assert kept(world) == [noise[0] + noise[1]]
    assert heard('merged') == before
    wipe(world, f'chunks/{UID}/merged/')
    assert [chunk['timestamp'] for chunk in storage.list_audio_chunks(UID, 'merged')] == [START, START + 5]


def test_two_raw_copies_of_one_time_both_move_along(world, monkeypatch, caplog):
    """A reconnect can store other sound at the same time. Only the earlier copy is listed."""
    really_delete(world, monkeypatch)
    raw(world, START, noise[0] + noise[1], root='first')
    raw(world, START + 1, noise[2] + noise[3], root='second')
    before = heard('a')
    assert run_merge(world, caplog) == (True, [])
    sound = b''.join(kept(world)) + b''.join(b.data for b in world.list_blobs(f'chunks/{UID}/merged/'))
    assert all(part in sound for part in noise[:4])
    assert heard('merged') == before


@pytest.mark.parametrize('sound', [[1, 2], [2, 1]])
def test_a_measured_file_beside_an_unmeasured_one_is_no_proof_either(world, monkeypatch, caplog, sound):
    really_delete(world, monkeypatch)
    raw(world, START, tone(sound[0]))
    storage.upload_audio_chunks_batch([{'timestamp': START + 0.5, 'data': tone(sound[1])}], UID, 'a', 'standard')
    played(START, tone(9))
    done, _ = run_merge(world, caplog)
    assert done is True
    assert kept(world) == [tone(sound[0])]


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_damaged_raw_audio_moves_along_as_it_is(world, monkeypatch, caplog, level):
    """Such a merge finishes today, so it still does."""
    really_delete(world, monkeypatch)
    raw(world, START, noise[0], level=level).data = b'other bytes'
    played(START, noise[1], level=level)
    before = heard('a')
    assert run_merge(world, caplog) == (True, [])
    assert set_aside(world) == [b'other bytes'] and not kept(world)
    assert heard('merged') == before


def no_manifest(bucket, media):
    for blob in bucket.list_blobs(f'audio-outbox/{UID}/a/'):
        blob.data = None


@pytest.mark.parametrize(
    'framed, damage, reason',
    [
        (True, lambda bucket, media: set_metadata(media, codec='unknown'), 'codec'),
        (True, lambda bucket, media: set_metadata(media, source_layout='stereo'), 'layout'),
        (True, no_manifest, 'invalid'),
        (False, no_manifest, 'missing_manifest'),
    ],
)
def test_audio_the_listing_skips_moves_along_when_only_its_time_is_covered(
    world, monkeypatch, caplog, framed, damage, reason
):
    really_delete(world, monkeypatch)
    media = gapped_capture(world, [noise[0], noise[1]], framed=framed)
    damage(world, media)
    stored = media.data
    played(START, b''.join(noise))
    done, (line,) = run_merge(world, caplog)
    assert done is True and line.endswith(f'reasons={reason}')
    assert set_aside(world) == [stored]
    skipped = []
    assert len(storage.list_audio_chunks(UID, 'merged', require_archive=True, strict_raw=True, skipped=skipped)) == 1
    assert not skipped, 'the merged recording has nothing a strict reader would refuse'
    assert merge.perform_merge_async(
        UID, ['merged', 'c'], reprocess=False, merge_job_id='job2', merge_lease_epoch=1, merge_target_id='again'
    )
    assert set_aside(world, 'again') == [stored] and not set_aside(world)


def test_a_damaged_projection_moves_along_too(world, monkeypatch, caplog):
    really_delete(world, monkeypatch)
    store_damaged_projection(world)
    played(START, noise[1])
    done, (line,) = run_merge(world, caplog)
    assert done is True and line.endswith('reasons=projection')
    assert [blob.data for blob in world.list_blobs(f'chunks/{UID}/merged/')] == [noise[1]]
    assert set_aside(world) == [PCM]
    assert len(heard('merged')) == 1


def test_a_move_that_fails_keeps_every_original(world, monkeypatch, caplog):
    raw(world, START, noise[0])
    played(START, noise[1])
    monkeypatch.setattr(merge_carried_audio, 'commit_capture', MagicMock(side_effect=ConnectionError('unavailable')))
    assert run_merge(world, caplog) == (False, [])
    world.delete_source.assert_not_called()
    assert {blob.name.split('/')[2] for blob in world.list_blobs(f'raw-live/{UID}/')} == {'a'}


def test_a_merge_that_stops_halfway_starts_again_without_a_second_copy(world, monkeypatch, caplog):
    really_delete(world, monkeypatch)
    raw(world, START, noise[0] + noise[1], root='one')
    raw(world, START, noise[2], root='two')
    gapped_capture(world, [noise[3], noise[4]])
    played(START + 1, noise[5])
    create = merge.conversations_db.create_audio_files_from_chunks
    monkeypatch.setattr(merge.conversations_db, 'create_audio_files_from_chunks', MagicMock(side_effect=TimeoutError))
    assert run_merge(world, caplog) == (False, [])
    world.delete_source.assert_not_called()
    halfway = {blob.name: blob.data for blob in world.list_blobs('') if '/merged/' in blob.name}
    before = heard('a')
    monkeypatch.setattr(merge.conversations_db, 'create_audio_files_from_chunks', create)
    assert run_merge(world, caplog)[0] is True
    assert {blob.name: blob.data for blob in world.list_blobs('') if '/merged/' in blob.name} == halfway
    assert len(kept(world)) == 3 and heard('merged') == before


def test_no_repair_job_takes_up_a_merged_recording(world, monkeypatch, caplog):
    """The jobs that read hidden raw audio, to transcribe it again, only take a recording that is still being made
    by the batch lane. A merged one never is, even when a source was."""
    source = merge.conversations_db.get_conversation
    monkeypatch.setattr(
        merge.conversations_db,
        'get_conversation',
        lambda uid, cid: {**source(uid, cid), 'record_lane_owner': 'batch_live_v1', 'record_revision': 3},
    )
    created = MagicMock()
    monkeypatch.setattr(merge.lifecycle_service, 'create_processing_conversation', created)
    raw(world, START, noise[0])
    played(START, noise[1])
    assert run_merge(world, caplog)[0] is True
    row = created.call_args.args[1]
    assert not [key for key in row if key.startswith('record_') and row[key]]
    later = row['created_at'] + timedelta(days=1)
    assert record_orphan_repair.candidate_refusal(row, later) == 'not_candidate'
    assert record_orphan_repair.candidate_refusal({**row, 'status': 'in_progress'}, later) == 'not_candidate'


def counted():
    return {
        outcome.value: (
            skipped_audio.AUDIO_OBJECTS.labels(outcome=outcome.value)._value.get(),
            round(skipped_audio.AUDIO_SECONDS.labels(outcome=outcome.value)._value.get(), 3),
        )
        for outcome in skipped_audio.MergeAudioOutcome
    }


def test_the_counter_tells_what_was_hidden_and_what_became_of_it(world, monkeypatch, caplog):
    raw(world, START, noise[0] + noise[1])
    played(START + 1, noise[2])
    before = counted()
    assert run_merge(world, caplog)[0] is True
    changed = {
        k: (a - before[k][0], round(s - before[k][1], 3)) for k, (a, s) in counted().items() if (a, s) != before[k]
    }
    assert changed == {'hidden': (1, 1.0), 'carried': (1, 1.0)}


def test_files_of_the_same_start_never_replace_each_other(world, monkeypatch, caplog):
    really_delete(world, monkeypatch)
    raw(world, START, noise[0], root='one')
    raw(world, START, noise[1], root='two')
    played(START, noise[2])
    raw(world, START, noise[3], 'b', root='one')
    played(START, noise[2], 'b')
    before = heard('a')
    assert run_merge(world, caplog)[0] is True
    assert sorted(kept(world)) == sorted([noise[0], noise[1], noise[3]])
    assert heard('merged') == before


def test_a_read_that_times_out_is_tried_again_later(world, caplog):
    pack = raw(world, START, noise[0])
    played(START, noise[1])
    pack.download_as_bytes = MagicMock(side_effect=TimeoutError('read timed out'))
    assert run_merge(world, caplog) == (False, [])
    world.delete_source.assert_not_called()
    world.release.assert_not_called()
    del pack.download_as_bytes
    assert run_merge(world, caplog)[0] is True
    assert kept(world) == [noise[0]]


@pytest.mark.parametrize(
    'erase',
    [
        lambda: storage.delete_conversation_audio_files(UID, 'merged'),
        lambda: storage.delete_all_user_storage_objects(UID, before_page=lambda: None),
    ],
)
def test_deleting_the_merged_recording_or_the_account_removes_the_moved_audio_too(world, monkeypatch, caplog, erase):
    really_delete(world, monkeypatch)
    raw(world, START, noise[0])
    played(START, noise[1])
    assert run_merge(world, caplog)[0] is True
    assert world.list_blobs(f'raw-live/{UID}/') and world.list_blobs(f'audio-outbox/{UID}/')
    erase()
    assert not [blob.name for blob in world.blobs.values() if blob.data is not None and UID in blob.name]


def test_moved_audio_keeps_its_origin_apart_from_the_recording(world, monkeypatch, caplog):
    really_delete(world, monkeypatch)
    before = dict(raw(world, START, noise[0], level='enhanced').stored_metadata)
    played(START, noise[1], level='enhanced')
    assert run_merge(world, caplog)[0] is True
    (after,) = (dict(blob.stored_metadata) for blob in world.list_blobs(f'raw-live/{UID}/merged/'))
    changed = {key for key in {*before, *after} if before.get(key) != after.get(key)}
    assert changed == {'conversation_id', 'custody_manifest_path'} and after['conversation_id'] == 'merged'
    assert after['encrypted'] == 'true'
