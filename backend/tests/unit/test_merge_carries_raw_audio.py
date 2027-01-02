"""A merge deletes its sources. Raw audio left out only because other audio has the same time must move along."""

import hashlib
import json
import struct
import zlib
from contextlib import nullcontext
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import ServiceUnavailable, TooManyRequests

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
    store_framed_projection,
    tone,
    world,  # noqa: F401 (fixture)
)
from tests.unit.fixtures.listen_merge_routes import world as routes  # noqa: F401 (fixture)
from tests.unit.test_audio_custody_frames import frame
from database import raw_live_route_writes
from database.legal_holds import DestructiveOperationInProgress
from utils import encryption
from utils.batch_pipeline import record_orphan_repair
from utils.conversations import merge_carried_audio, merge_conversations as merge, merge_skipped_audio as skipped_audio
from utils.other import audio_outbox, storage
from utils.other.raw_audio import CapturePack, decode_capture
from utils.support import dsar_export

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


def moved(bucket, cid='merged'):
    """The merged recording's own copies of audio its playback list leaves out. No playback reader may meet them."""
    assert not bucket.list_blobs(f'raw-live/{UID}/{cid}/')
    prefix = f'audio-outbox/{UID}/{cid}/'
    stored = bucket.list_blobs(prefix)
    assert all(blob.name.startswith(f'{prefix}{merge_carried_audio.SET_ASIDE}/') for blob in stored)
    return [blob for blob in stored if blob.stored_metadata.get('format') != 'audio-custody-manifest-v1']


def kept(bucket, cid='merged'):
    """The sound in the recording's raw audio, wherever it is stored."""
    blobs = bucket.list_blobs(f'raw-live/{UID}/{cid}/') if cid in ('a', 'b') else moved(bucket, cid)
    return [sound(blob) for blob in blobs]


def sound(blob):
    encrypted = blob.stored_metadata['encrypted'] == 'true'
    stored = encryption.decrypt_audio_file(blob.data, UID) if encrypted else blob.data
    return decode_capture(stored, blob.stored_metadata, RATE)


def set_aside(bucket, cid='merged'):
    return [blob.data for blob in moved(bucket, cid)]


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


def diagnostic_pack(bucket, rows):
    """An unframed Listen pack. Undecodable packets keep their bytes and have no PCM digest."""
    pack = CapturePack('opus', RATE)
    frames = []
    for sequence, (at, samples) in enumerate(rows):
        start = START + at
        payload = bytes([sequence + 1])
        offset = len(pack.data)
        gap = pack.end is not None and abs(start - pack.end) > 0.002
        pack.append(payload, 'a', start, samples)
        frames.append(
            dict(frame(payload, start, sequence, offset, gap), samples=samples, bytes=len(pack.data) - offset)
        )
    raw, metadata = pack.encoded()
    receipt = audio_outbox.commit_capture(UID, raw, 'a/0/0/phone/0', metadata, frames, data_protection_level='standard')
    return bucket.blob(receipt.path), bucket.blob(receipt.manifest_path)


MIXED = [(0, RATE), (0.5, 0), (5, RATE)]


@pytest.mark.parametrize('rows', [MIXED, [(2, 0)]], ids=['empty-overlap', 'only-empty'])
def test_merge_keeps_diagnostic_pack_and_manifest_before_either_source_goes(world, monkeypatch, caplog, rows):
    originals = diagnostic_pack(world, rows)
    played(START, noise[0])
    played(START + 5, noise[1])
    before = heard('a')
    really_delete(world, monkeypatch)
    delete = world.delete_source.side_effect
    prefix = f'audio-outbox/{UID}/merged/set-aside/{world.name}/'
    expected = {prefix + blob.name.replace(f'/{UID}/', '/', 1): blob.data for blob in originals}

    def check_then_delete(uid, cid, **kwargs):
        assert {blob.name: blob.data for blob in world.list_blobs(prefix)} == expected
        delete(uid, cid, **kwargs)

    world.delete_source.side_effect = check_then_delete
    assert run_merge(world, caplog)[0]
    assert world.delete_source.call_count == 2
    assert all(blob.data is None for blob in originals)
    assert heard('merged') == before


@pytest.mark.parametrize(
    'fault',
    ['manifest', 'media', 'overlap', 'overlap-across-empty', 'uncovered', 'manifest-copy', 'pack-copy', 'replaced'],
)
def test_failed_diagnostic_pack_check_or_copy_keeps_both_sources(world, monkeypatch, caplog, fault):
    rows = {
        'overlap': [(0, RATE), (0.5, RATE), (1, 0)],
        'overlap-across-empty': [(0, RATE), (0.25, 0), (0.5, RATE)],
    }.get(fault, MIXED)
    media, manifest = diagnostic_pack(world, rows)
    played(START, b''.join(noise[:5]) if fault == 'uncovered' else b''.join(noise))
    played(START + 5, noise[1], 'b')  # Another source cannot cover the missing second.
    if fault == 'manifest':
        manifest.data += b' '
    if fault == 'media':
        media.generation += 1
    if fault == 'replaced':
        carry = merge_carried_audio.carry_audio

        def replace_after_check(*args):
            manifest.generation += 1
            carry(*args)

        monkeypatch.setattr(merge_carried_audio, 'carry_audio', replace_after_check)
    if fault.endswith('-copy'):
        original = merge_carried_audio._copy
        fail = manifest if fault == 'manifest-copy' else media

        def fail_copy(uid, bucket, path, *args):
            if path == fail.name:
                raise ConnectionError('unavailable')
            return original(uid, bucket, path, *args)

        monkeypatch.setattr(merge_carried_audio, '_copy', fail_copy)
    assert not run_merge(world, caplog)[0]
    world.delete_source.assert_not_called()
    assert media.data and manifest.data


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
    (manifest,) = [
        json.loads(blob.data)
        for blob in world.list_blobs(f'audio-outbox/{UID}/merged/set-aside/{world.name}/audio-outbox/a/')
        if blob.stored_metadata['format'] == 'audio-custody-manifest-v1'
    ]
    assert [round(f['start']) for f in manifest['frames'] if f['gap_before']][-1] == START + 5


def test_two_raw_copies_of_one_time_both_move_along(world, monkeypatch, caplog):
    """A reconnect can store other sound at the same time. Only the earlier copy is listed."""
    really_delete(world, monkeypatch)
    raw(world, START, noise[0] + noise[1], root='first')
    raw(world, START + 1, noise[2] + noise[3], root='second')
    before = heard('a')
    assert run_merge(world, caplog) == (True, [])
    stored = b''.join(kept(world)) + b''.join(b.data for b in world.list_blobs(f'chunks/{UID}/merged/'))
    assert all(part in stored for part in noise[:4])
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
    assert set_aside(world) == [b'other bytes']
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
    stored = [blob.data for kind in ('raw-live', 'chunks') for blob in world.list_blobs(f'{kind}/{UID}/a/')]
    played(START, noise[1])
    done, (line,) = run_merge(world, caplog)
    assert done is True and line.endswith('reasons=projection')
    assert [blob.data for blob in world.list_blobs(f'chunks/{UID}/merged/')] == [noise[1]]
    assert set_aside(world) == stored and len(stored) == 2
    assert len(heard('merged')) == 1


def test_a_move_that_fails_keeps_every_original(world, monkeypatch, caplog):
    raw(world, START, noise[0])
    played(START, noise[1])
    monkeypatch.setattr(merge_carried_audio, '_copy', MagicMock(side_effect=ConnectionError('unavailable')))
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
    assert since(before) == {'hidden': (1, 1.0), 'carried': (1, 1.0)}


def since(before):
    now = counted()
    return {k: (now[k][0] - n, round(now[k][1] - s, 3)) for k, (n, s) in before.items() if now[k] != (n, s)}


def test_a_piece_moved_on_by_a_second_merge_counts_once_with_its_seconds(world, caplog):
    raw(world, START, noise[0] + noise[1])
    played(START + 1, noise[2])
    assert run_merge(world, caplog)[0] is True
    before = counted()
    assert merge.perform_merge_async(
        UID, ['merged', 'c'], reprocess=False, merge_job_id='job2', merge_lease_epoch=1, merge_target_id='again'
    )
    assert since(before) == {'carried': (1, 2.0)}


def test_copies_that_succeeded_beside_a_failed_one_are_counted(world, monkeypatch, caplog):
    packs = [raw(world, START + 10 * n, noise[n], root=f'phone{n}') for n in range(3)]
    for n in range(3):
        played(START + 10 * n, noise[5])
    carry, before = merge_carried_audio._carry, counted()

    def fail_the_first(uid, target_id, stored, *rest):
        if stored['path'] == packs[0].name:
            raise ServiceUnavailable('no answer')
        return carry(uid, target_id, stored, *rest)

    monkeypatch.setattr(merge_carried_audio, '_carry', fail_the_first)
    assert run_merge(world, caplog)[0] is False
    assert since(before) == {'hidden': (3, 3.0), 'stopped': (1, 1.0), 'carried': (2, 2.0)}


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


@pytest.fixture
def flaky(world, monkeypatch):
    """Storage whose set-aside copies or listings can fail. Like the real library, a listing uses the given retry."""
    monkeypatch.setattr(
        merge_carried_audio, 'RETRY', merge_carried_audio.RETRY.with_delay(0.001, 0.002).with_timeout(0.1)
    )
    storage_copy, storage_list = world.copy_blob, world.list_blobs
    world.copies, world.before_copy, world.after_copy = [], [], []

    def copy_blob(source, bucket, name, *, retry, timeout=None, **kwargs):
        if 'set-aside' not in name:
            return storage_copy(source, bucket, name, retry=retry, **kwargs)
        if world.before_copy:
            raise world.before_copy[0] if world.keeps_failing else world.before_copy.pop()
        storage_copy(source, bucket, name, retry=retry, **kwargs)
        world.copies.append(name)
        if world.after_copy:
            raise world.after_copy.pop()

    world.keeps_failing = False
    monkeypatch.setattr(world, 'copy_blob', copy_blob, raising=False)
    really_delete(world, monkeypatch)
    raw(world, START, noise[0])
    played(START, noise[1])
    world.before = heard('a')
    world.failed_lists = []

    def list_blobs(prefix, *, retry=None, **kwargs):
        def page():
            if world.failed_lists and prefix.startswith(world.failed_lists[0]):
                raise ServiceUnavailable(world.failed_lists.pop())
            return storage_list(prefix, **kwargs)

        return retry(page)() if retry else page()

    monkeypatch.setattr(world, 'list_blobs', list_blobs, raising=False)
    return world


@pytest.mark.parametrize('error', [ServiceUnavailable('503'), TooManyRequests('429'), ConnectionError('reset')])
def test_a_short_storage_failure_does_not_stop_the_merge(flaky, caplog, error):
    flaky.before_copy.append(error)
    assert run_merge(flaky, caplog) == (True, [])
    assert not flaky.before_copy and len(flaky.copies) == 2 == len({*flaky.copies}), 'one pack and one manifest'
    assert kept(flaky) == [noise[0]] and heard('merged') == flaky.before


@pytest.mark.parametrize('listing', [f'audio-outbox/{UID}/a/set-aside/', f'audio-outbox/{UID}/a/0/'])
def test_a_listing_that_fails_once_does_not_stop_the_merge(flaky, caplog, listing):
    flaky.failed_lists.append(listing)
    assert run_merge(flaky, caplog) == (True, [])
    assert not flaky.failed_lists and kept(flaky) == [noise[0]]


def test_a_copy_whose_reply_is_lost_counts_once(flaky, caplog):
    flaky.after_copy.append(ServiceUnavailable('the reply was lost'))
    assert run_merge(flaky, caplog) == (True, [])
    assert not flaky.after_copy and len(flaky.copies) == 2
    assert kept(flaky) == [noise[0]] and heard('merged') == flaky.before


def test_storage_that_stays_away_stops_the_merge_with_every_original(flaky, caplog):
    originals = {blob.name: blob.data for blob in flaky.list_blobs('')}
    flaky.before_copy.append(ServiceUnavailable('503'))
    flaky.keeps_failing = True
    assert run_merge(flaky, caplog) == (False, [])
    flaky.delete_source.assert_not_called()
    left = {blob.name: blob.data for blob in flaky.list_blobs('')}
    assert not flaky.copies and {name: left[name] for name in originals} == originals
    assert heard('a') == flaky.before


def test_a_merge_that_stopped_is_tried_again_later(flaky, caplog):
    flaky.before_copy.append(TimeoutError('not a failure storage reports'))
    assert run_merge(flaky, caplog) == (False, [])
    flaky.delete_source.assert_not_called()
    flaky.release.assert_not_called()
    assert run_merge(flaky, caplog)[0] is True
    assert kept(flaky) == [noise[0]] and heard('merged') == flaky.before


def test_an_account_deletion_that_starts_during_the_wait_refuses_the_copy(flaky, monkeypatch, caplog):
    flaky.before_copy.append(ServiceUnavailable('503'))
    checks = []

    def gate(uid, bucket=None):
        checks.append(not flaky.before_copy)
        if checks[-1]:
            raise DestructiveOperationInProgress('the account is being deleted')
        return nullcontext()

    monkeypatch.setattr(storage, 'owner_storage_write_gate', gate)
    with pytest.raises(DestructiveOperationInProgress):
        merge_carried_audio._copy(UID, flaky, next(iter(flaky.blobs)), 17, flaky, 'audio-outbox/set-aside/x')
    assert checks == [False, True] and not flaky.copies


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
    assert moved(world)
    erase()
    assert not [blob.name for blob in world.blobs.values() if blob.data is not None and UID in blob.name]


def test_moved_audio_is_an_exact_copy(world, monkeypatch, caplog):
    really_delete(world, monkeypatch)
    pack = raw(world, START, noise[0], level='enhanced')
    before = (pack.data, dict(pack.stored_metadata))
    played(START, noise[1], level='enhanced')
    assert run_merge(world, caplog)[0] is True
    assert [(blob.data, blob.stored_metadata) for blob in moved(world)] == [before]


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_two_sources_with_the_same_pack_folder_stay_apart(world, monkeypatch, caplog, level):
    """Both gapped packs have the same hour, channel, root and sequence, so only the recording's ID tells them apart."""
    really_delete(world, monkeypatch)
    for cid, parts, early in (('a', noise[:2], 0), ('b', noise[2:4], 0.5)):
        gapped_capture(world, parts, cid, framed=False, level=level)
        played(START - early, noise[4] + noise[5], cid, level=level)
        played(START + 5 - early, noise[5] + noise[4], cid, level=level)
    folders = [
        {blob.name.split('/', 3)[3].rsplit('/', 1)[0] for blob in world.list_blobs(f'raw-live/{UID}/{cid}/')}
        for cid in 'ab'
    ]
    assert folders[0] == folders[1] and len(folders[0]) == 1
    before = sorted(heard('a') + heard('b'))
    assert run_merge(world, caplog) == (True, [])
    assert sorted(kept(world)) == sorted([noise[0] + noise[1], noise[2] + noise[3]])
    assert sorted(heard('merged')) == before
    assert len(world.list_blobs(f'audio-outbox/{UID}/merged/set-aside/{world.name}/audio-outbox/')) == 2
    skipped = []
    listed = storage.list_audio_chunks(UID, 'merged', require_archive=True, strict_raw=True, skipped=skipped)
    assert len(listed) == 4 and not skipped


def test_a_merge_of_two_merges_keeps_every_piece_apart(world, monkeypatch):
    """Four recordings with packs of the same folder name, merged two by two and then together."""
    really_delete(world, monkeypatch)
    for cid, part in zip('abcd', noise):
        raw(world, START, part, cid)
        played(START, noise[5], cid)
    before = heard('a')
    for number, (sources, target) in enumerate([('ab', 'one'), ('cd', 'two'), (('one', 'two'), 'both')]):
        assert merge.perform_merge_async(
            UID, [*sources], reprocess=False, merge_job_id=f'job{number}', merge_lease_epoch=1, merge_target_id=target
        )
    assert sorted(kept(world, 'both')) == sorted(noise[:4])
    assert {blob.name.split('/')[2] for blob in world.list_blobs('')} == {'both'}
    assert len(world.list_blobs(f'audio-outbox/{UID}/both/')) == 8, 'every pack and its own manifest'
    assert heard('both') == before


@pytest.mark.parametrize(
    'values', [{'sample_rate': None}, {'frame_schema': 'audio_frames_v9'}], ids=['no rate', 'unknown frame table']
)
def test_a_pack_one_reader_accepts_and_another_refuses_is_kept_apart(world, monkeypatch, caplog, values):
    """The Go playback reader refuses the whole recording for such a pack, even when files cover it."""
    really_delete(world, monkeypatch)
    pack = raw(world, START, noise[0], level='enhanced', framed=False)
    metadata = {k: v for k, v in {**pack.stored_metadata, **values}.items() if v is not None}
    pack.metadata = pack.stored_metadata = metadata
    assert metadata['gap_count'] == '0'
    played(START, noise[1], level='enhanced')
    before, stored = heard('a'), pack.data
    assert run_merge(world, caplog) == (True, [])
    assert set_aside(world) == [stored]
    assert heard('merged') == before


@pytest.fixture
def two_archives(world, routes, monkeypatch):  # noqa: F811
    """New raw audio goes to the regional archive, everything else to the private one."""
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', routes.private.name)
    return routes


def everything(archives):
    return {
        (bucket.name, blob.name): blob.data
        for bucket in (archives.private, archives.regional)
        for blob in bucket.list_blobs('')
    }


def forbid_merge_route_writes(monkeypatch):
    def unexpected_write(*args, **kwargs):
        pytest.fail('a framed merge must not reserve or publish a raw-live route')

    monkeypatch.setattr(raw_live_route_writes, 'reserve', unexpected_write)
    monkeypatch.setattr(raw_live_route_writes, 'publish', unexpected_write)


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize('percent', ['0', '100'])
def test_framed_merge_uses_private_storage_and_preserves_other_regional_sound(
    two_archives, monkeypatch, level, percent
):
    private, regional = two_archives.private, two_archives.regional
    really_delete(private, monkeypatch)
    monkeypatch.setattr(raw_live_route_writes, 'delete_conversation_routes', MagicMock())
    original = store_framed_projection(private, 'a', START, level, noise[0], noise[1])
    assert original.bucket == regional.name
    # Same source, folder and time, but a different capture and manifest.
    other = raw(regional, START, noise[2], root='root', level=level)
    manifest = regional.blob(other.metadata['custody_manifest_path'])
    hidden = {
        f'raw-live/{other.name.split("/", 2)[2]}': other.data,
        f'audio-outbox/{manifest.name.split("/", 2)[2]}': manifest.data,
    }
    before = heard('a')
    monkeypatch.setenv('AUDIO_CUSTODY_FRAMED_PERCENT', percent)
    forbid_merge_route_writes(monkeypatch)
    routes_before = set(two_archives.db.rows)
    for source, cid, target in [('a', 'b', 'merged'), ('merged', 'c', 'again')]:
        assert merge.perform_merge_async(
            UID, [source, cid], reprocess=False, merge_job_id=target, merge_lease_epoch=1, merge_target_id=target
        )
        assert heard(target) == before
        assert not any(name.split('/')[2] == source for _, name in everything(two_archives))
        (projection,) = private.list_blobs(f'chunks/{UID}/{target}/')
        receipt = json.loads(projection.metadata['framed_receipt'])
        assert receipt['bucket'] == private.name
        assert set(two_archives.db.rows) == routes_before
        assert not regional.list_blobs('')
        assert [blob.name for blob in private.list_blobs(f'raw-live/{UID}/{target}/')] == [receipt['path']]
        assert audio_outbox.read_pcm(UID, audio_outbox.AudioReceipt(**receipt)) == noise[0] + noise[1]
        aside = f'audio-outbox/{UID}/{target}/set-aside/{regional.name}/'
        copies = private.list_blobs(f'audio-outbox/{UID}/{target}/')
        copies.remove(private.blob(receipt['manifest_path']))
        assert {blob.name.removeprefix(aside): blob.data for blob in copies} == hidden


def test_framed_merge_retry_reuses_published_regional_destination_read_only(two_archives, monkeypatch, caplog):
    private = two_archives.private
    store_framed_projection(private, 'a', START, 'enhanced', noise[0], noise[1])
    # A merge worker from before the update published the target, then stopped before source deletion.
    prior = store_framed_projection(private, 'merged', START, 'enhanced', noise[0], noise[1])
    assert prior.bucket == two_archives.regional.name
    before = everything(two_archives)
    forbid_merge_route_writes(monkeypatch)
    assert run_merge(private, caplog)[0] is True
    assert everything(two_archives) == before
    assert heard('merged') == heard('a')


def test_framed_merge_retry_keeps_sources_if_regional_destination_is_pending(two_archives, monkeypatch, caplog):
    private = two_archives.private
    source = store_framed_projection(private, 'a', START, 'standard', noise[0], noise[1])
    path = source.path.replace('/a/', '/merged/')
    raw_live_route_writes.reserve(UID, 'merged', path, lambda: two_archives.regional.name)
    before = everything(two_archives)
    forbid_merge_route_writes(monkeypatch)
    assert run_merge(private, caplog)[0] is False
    private.delete_source.assert_not_called()
    assert everything(two_archives) == before


def test_framed_merge_preserves_a_different_manifest_generation(world, monkeypatch, caplog):
    source = store_framed_projection(world, 'a', START, 'standard', noise[0], noise[1])
    manifest = world.blob(source.manifest_path)
    publish = merge.upload_projection

    def replace_after_publish(*args, **kwargs):
        publish(*args, **kwargs)
        manifest.generation += 1
        manifest.data = b'another generation'

    monkeypatch.setattr(merge, 'upload_projection', replace_after_publish)
    assert run_merge(world, caplog)[0] is True
    (held,) = world.list_blobs(f'audio-outbox/{UID}/merged/set-aside/')
    assert held.data == b'another generation'


@pytest.mark.parametrize('regional', [True, False])
@pytest.mark.parametrize('framed', [True, False])
@pytest.mark.parametrize('erase', ['recording', 'account'])
def test_set_aside_is_in_one_archive_and_every_erase_and_export_finds_it(
    two_archives, monkeypatch, caplog, regional, framed, erase
):
    world = two_archives.private
    really_delete(world, monkeypatch)
    monkeypatch.setattr(raw_live_route_writes, 'delete_conversation_routes', MagicMock())
    if not regional:
        monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '0')
    receipt = audio_outbox.commit_pcm_window(
        UID, noise[0], 'a', START, RATE, 'phone', 0, [frame(noise[0], START)], data_protection_level='standard',
        framed=framed,
    )  # fmt: skip
    source = two_archives.regional if regional else world
    assert receipt.bucket == source.name
    pack, manifest = source.blob(receipt.path).data, source.blob(receipt.manifest_path).data
    played(START, noise[1])
    routes_before = set(two_archives.db.rows)
    assert run_merge(world, caplog) == (True, [])

    aside = f'audio-outbox/{UID}/merged/set-aside/{source.name}'
    names = {
        f'{aside}/raw-live/{receipt.path.split("/", 2)[2]}': pack,
        f'{aside}/audio-outbox/{receipt.manifest_path.split("/", 2)[2]}': manifest,
    }
    left = everything(two_archives)
    assert {k: v for k, v in left.items() if '/merged/set-aside/' in k[1]} == {
        (world.name, name): data for name, data in names.items()
    }
    assert not [name for name in left if name[1].split('/')[2] in 'ab'], 'the sources are gone'
    assert set(two_archives.db.rows) == routes_before, 'no route names the copies'

    # The copied manifest still names its first recording. Erasing that one again must not reach it.
    assert json.loads(manifest)['capture']['conversation_id'] == 'a'
    storage.delete_conversation_audio_files(UID, 'a')
    assert everything(two_archives) == left

    client = MagicMock(bucket=storage._get_storage_client().bucket, list_blobs=lambda b, prefix: b.list_blobs(prefix))
    exported = dsar_export._custody_audio_blobs(client, UID)
    assert {blob.name for blob in exported} == set(names)
    assert {dsar_export._custody_conversation_id(blob.name, UID) for blob in exported} == {'merged'}

    if erase == 'recording':
        storage.delete_conversation_audio_files(UID, 'merged')
    else:
        storage.delete_all_user_storage_objects(UID, before_page=lambda: None)
    assert everything(two_archives) == {}
