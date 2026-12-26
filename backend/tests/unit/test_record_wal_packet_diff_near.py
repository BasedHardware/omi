"""Packs close to an uploaded file are read first; the others only if the whole file is not there."""

from types import SimpleNamespace

import pytest

from database.record_wal_handoff import HandoffConflict
from tests.unit.test_record_wal_packet_diff import _add_live_opus_pack, _make_opus_pack_bytes, _MemoryBucket
from utils.batch_pipeline import record_wal_packet_diff as pd, record_wal_sample

UID, CID, OTHER = 'u1', 'c1', 'c2'
T0 = 1_800_000_000
PACK_SECONDS, PACKS = 2, 60
PER_SECOND = 50


def sound(start, end, take=0):
    """The Opus packets the microphone gave between two seconds of the record. Another take has other bytes."""
    return [bytes((0xF8, take, index >> 8, index & 255)) for index in range(round(start * PER_SECOND), round(end * 50))]


@pytest.fixture
def world(monkeypatch, tmp_path):
    archive = _MemoryBucket('omi-private-cloud-sync')
    read, rechecked, slices = [], [], []
    manifest, recheck = record_wal_sample._manifest, pd.recheck_manifest_inventory

    def counted(bucket, uid, cid, media, *args, **kwargs):
        read.append(media.name)
        return manifest(bucket, uid, cid, media, *args, **kwargs)

    def rechecks(versions, budget):
        rechecked.extend(media.name for media, _, _ in versions)
        recheck(versions, budget)

    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: archive)
    monkeypatch.setattr(record_wal_sample, '_manifest', counted)
    monkeypatch.setattr(pd, 'private_archive_bucket', lambda: archive.name)
    monkeypatch.setattr(pd, 'recheck_manifest_inventory', rechecks)
    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, {}))

    def pack(start, packets, *, cid=CID, timed=True):
        """A live pack from this second of the record. Its metadata has the capture times, as the live writer stores them."""
        blob = _add_live_opus_pack(archive, UID, cid, f'pack{start:06.1f}', packets, T0 + start)
        if timed:
            blob.metadata.update(
                capture_start=str(float(T0 + start)), capture_end=str(T0 + start + len(packets) / PER_SECOND)
            )
        if cid == CID:
            slices.append({'path': blob.name, 'generation': blob.generation, 'first': 0, 'count': len(packets) * 320})
        return blob

    def record(*holes):
        """Live packs of two seconds for two minutes, without those that start in ``holes``."""
        for start in range(0, PACKS * PACK_SECONDS, PACK_SECONDS):
            if start not in holes:
                pack(start, sound(start, start + PACK_SECONDS))

    def upload(*files, late=0, most_packs=None, evidence=None):
        """The verdict on files of (first second, packets), named by a phone whose clock is ``late``."""
        paths = []
        for start, packets in files:
            path = tmp_path / f'audio_omi_opus_16000_1_fs320_{T0 + start + late}.bin'
            path.write_bytes(_make_opus_pack_bytes(packets))
            paths.append(str(path))
        read.clear()
        size = max(blob.size for name, blob in archive.blobs.items() if name.startswith('audio-outbox/'))
        limit = pd.MAX_MANIFEST_TOTAL if most_packs is None else size * most_packs
        budget = pd.ArtifactReadBudget(float('inf'), limit, pd.MAX_OBJECTS)
        return pd.verdict(paths, UID, CID, 'omi', 'd', object(), budget, True, {'slices': slices}, evidence=evidence)

    return SimpleNamespace(
        archive=archive, pack=pack, record=record, upload=upload, read=read, rechecked=rechecked, slices=slices
    )


def test_a_file_of_a_long_record_is_found_in_the_packs_around_it(world):
    world.record()
    result = world.upload((60, sound(60, 66)), most_packs=15)
    assert (result.state, result.near, result.matched_seconds) == ('matched', True, 6)
    # The packs from 10 seconds before the file to 10 seconds after it, and only these are checked again.
    assert sorted(world.read) == sorted(world.rechecked)
    assert sorted(world.read) == [f'raw-live/{UID}/{CID}/pack{start:06.1f}/0.bin' for start in range(50, 76, 2)]


def test_a_count_reads_every_pack_so_not_found_never_means_not_read(world):
    world.record()
    # The phone's answer stops at the near packs. A count of the same file does not, and finds the same sound.
    answer = world.upload((60, sound(60, 66)))
    assert (answer.state, answer.near, len(world.read)) == ('matched', True, 13)
    evidence = pd.Evidence()
    counted = world.upload((60, sound(60, 66)), evidence=evidence)
    assert (counted.state, counted.near, len(world.read)) == ('matched', False, PACKS)
    assert len(evidence.runs) == PACKS
    assert [len(placed) for placed in evidence.placed.values()] == [6 * PER_SECOND]
    # Asking for the count left nothing behind that changes the next answer.
    assert world.upload((60, sound(60, 66))) == answer


def test_a_count_that_cannot_read_every_pack_gives_no_result(world):
    world.record()
    for start, packets in ((60, sound(60, 66)), (60, sound(300, 306))):
        evidence = pd.Evidence()
        assert world.upload((start, packets), most_packs=15, evidence=evidence).state == 'over_limit'
        assert not evidence.runs and not evidence.placed
    evidence = pd.Evidence()
    assert world.upload((60, sound(300, 306)), evidence=evidence).state == 'unmatched'
    assert len(world.read) == len(evidence.runs) == PACKS


def test_every_file_of_an_upload_has_its_own_near_packs(world):
    world.record()
    result = world.upload((20, sound(20, 22)), (90, sound(90, 92)))
    assert (result.state, result.near, len(world.read)) == ('matched', True, 22)


@pytest.mark.parametrize('late,near', [(-9, True), (5, True), (9, True), (12, False), (-40, False), (600, False)])
def test_a_phone_clock_that_is_off_is_as_before(world, late, near):
    world.record()
    result = world.upload((60, sound(60, 66)), late=late)
    assert (result.state, result.near) == ('matched', near)
    assert len(world.read) == len(set(world.read)) and (len(world.read) == PACKS) != near
    if not near:  # The place could not be told in time, so the phone keeps its file.
        assert world.upload((60, sound(60, 66)), late=late, most_packs=30).state == 'over_limit'


@pytest.mark.parametrize('late', [-11, 11])
def test_the_place_must_be_the_files_own_time_too(world, late):
    # The pack is still among the near ones, but the file sits in it 11 seconds off.
    world.record()
    result = world.upload((60, sound(60, 62)), late=late)
    assert (result.state, result.near, len(world.read)) == ('matched', False, PACKS)


@pytest.mark.parametrize('lost', [1, 3])
def test_a_gap_inside_the_file_keeps_it_on_the_phone(world, lost):
    world.record(62)
    kept = sound(62, 64)
    world.pack(62, kept[:40] + [b'\xf8\x07lost'] * lost + kept[40 + lost :])
    result = world.upload((60, sound(60, 66)))
    assert (result.state, result.near) == ('partial', False)
    assert [run for runs in result.unmatched_runs.values() for run in runs] == [(140, lost)]
    assert len(world.read) == PACKS and not world.rechecked


def test_a_missing_pack_inside_the_file_keeps_it_on_the_phone(world):
    world.record(62)
    assert world.upload((60, sound(60, 66))).state == 'partial'


@pytest.mark.parametrize('starts,ends', [(114, 126), (-6, 6)])
def test_a_file_across_two_records_stays_on_the_phone(world, starts, ends):
    # The other half is in the archive too, but another conversation has it.
    world.record()
    for start in (*range(-10, 0, 2), *range(120, 130, 2)):
        world.pack(start, sound(start + 200, start + 202), cid=OTHER)
    result = world.upload((starts, sound(starts, ends) if starts > 0 else sound(194, 200) + sound(0, 6)))
    assert (result.state, result.matched_seconds, result.unmatched_seconds) == ('partial', 6, 6)
    assert {name.split('/')[2] for name in world.read} == {CID}


def test_what_the_record_did_not_take_stays_on_the_phone(world):
    world.record()
    next(entry for entry in world.slices if 'pack0062' in entry['path'])['count'] -= 320
    result = world.upload((60, sound(60, 66)))
    assert (result.state, result.unmatched_seconds) == ('partial', 0.02)


def test_the_same_bytes_twice_near_the_file_are_no_proof(world):
    world.record(66)
    world.pack(66, sound(60, 62))
    assert world.upload((60, sound(60, 62))).state == 'unmatched'


def test_the_same_bytes_far_away_do_not_matter_once_the_file_is_at_its_own_time(world):
    world.record(100)
    world.pack(100, sound(60, 62))
    result = world.upload((60, sound(60, 62)))
    assert (result.state, result.near) == ('matched', True)


def test_the_same_bytes_only_far_away_are_not_found_near(world):
    # As before: they are the only place in the whole record. All of it was read to tell.
    world.record(60, 100)
    world.pack(100, sound(60, 62))
    result = world.upload((60, sound(60, 62)))
    assert (result.state, result.near, len(world.read)) == ('matched', False, PACKS - 1)


@pytest.mark.parametrize(
    'metadata',
    [
        {},
        {'capture_start': 'nan', 'capture_end': str(T0 + 2)},
        {'capture_start': str(T0)},
        {'capture_start': str(T0 + 2), 'capture_end': str(T0)},
    ],
)
def test_a_pack_of_unknown_time_makes_all_be_read_at_once(world, metadata):
    world.record(0)
    world.pack(0, sound(0, 2), timed=False).metadata.update(metadata)
    result = world.upload((60, sound(60, 66)))
    assert (result.state, result.near, len(world.read)) == ('matched', False, PACKS)
    assert world.upload((60, sound(60, 66)), most_packs=30).state == 'over_limit'


def test_an_owner_who_changed_while_the_near_packs_were_read_keeps_the_file(world, monkeypatch):
    world.record()

    def authority(*_args, expected_generation=None, **_kwargs):
        if expected_generation is not None:
            raise HandoffConflict('native owner context changed')
        return 7, {}

    monkeypatch.setattr(pd.authority_reads, 'authority', authority)
    assert world.upload((60, sound(60, 66))).state == 'authority_refused'


def test_a_near_pack_that_was_replaced_after_the_read_keeps_the_file(world, monkeypatch):
    world.record()
    recheck = pd.recheck_manifest_inventory

    def replaced(versions, budget):
        old = versions[0][0]
        world.archive.put(old.name, old.data, old.metadata)
        recheck(versions, budget)

    monkeypatch.setattr(pd, 'recheck_manifest_inventory', replaced)
    assert world.upload((60, sound(60, 66))).state == 'check_failed'


@pytest.mark.parametrize('proof', [{'source_claims': {}}, {'retained': object()}])
def test_proofs_about_the_whole_record_read_all_of_it(world, monkeypatch, proof):
    asked = []
    monkeypatch.setattr(pd, 'read_opus_manifest_inventory', lambda *_args, **kwargs: asked.append(kwargs['first']))
    budget = pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, pd.MAX_OBJECTS)
    wal = [('w.bin', 0, [])]
    pd.verdict([], UID, CID, 'omi', 'd', object(), budget, True, {'slices': [{}]}, files=wal, **proof)
    assert asked == [None]


@pytest.mark.parametrize('damaged,state', [(0, 'matched'), (62, 'check_failed'), (74, 'check_failed')])
def test_only_a_damaged_pack_near_the_file_stops_the_proof(world, damaged, state):
    world.record()
    manifest = world.archive.blobs[f'audio-outbox/{UID}/{CID}/pack{damaged:06.1f}/manifest.json']
    manifest.data = b' ' + manifest.data[1:]
    assert world.upload((60, sound(60, 66))).state == state
