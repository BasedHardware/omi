"""The WAL packet proof reads the shared archive and committed regional raw-live packs as one inventory."""

import hashlib
import json
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import raw_live_routes
from tests.unit.test_record_wal_packet_diff import (
    _add_live_opus_pack,
    _add_live_pcm_pack,
    _artifact_store,
    _closed_row,
    _make_opus_pack_bytes,
    _MemoryBucket,
    _MemoryClient,
    _stage_record_job,
)
from utils.batch_pipeline import record_wal_packet_diff as pd, record_wal_sample
from utils.batch_pipeline.record_wal_unsigned import RetainedProof
from utils.other.audio_frame_table import FRAME_SCHEMA

UID, CID = 'u1', 'c1'
PACKS = {f'pack{n}': ([bytes((0xF8, 20 * n + i + 1)) for i in range(12)], 1000.0 + n * 0.24) for n in range(2)}


@pytest.fixture
def archive(monkeypatch, tmp_path):
    shared, regional = _MemoryBucket(), _MemoryBucket('canonical-regional')
    client = _MemoryClient([shared, regional])
    shared.client = regional.client = client
    receipts = []
    artifacts = _artifact_store(_MemoryBucket('omi-staging-test'))
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', regional.name)
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    monkeypatch.setattr(record_wal_sample, 'get_private_cloud_sync_bucket', lambda: shared)
    monkeypatch.setattr(pd.authority_reads, 'authority', lambda *_args, **_kwargs: (7, _closed_row()))
    monkeypatch.setattr(
        raw_live_routes,
        'committed_receipts',
        lambda uid, cid, *, limit, timeout: receipts[:limit] if (uid, cid) == (UID, CID) else [],
    )

    def add(bucket, name, *, commit=True):
        blob = _add_live_opus_pack(bucket, UID, CID, name, *PACKS[name])
        if bucket is regional and commit:
            receipts.append(_receipt(regional, blob.name, f'audio-outbox/{UID}/{CID}/{name}/manifest.json'))
        return blob

    def verdict(*blobs, budget=None):
        """Upload both packs whole against a record that admitted ``blobs``."""
        jobs = [
            _stage_record_job(
                artifacts,
                UID,
                CID,
                f's{index}',
                PACKS[blob.name.split('/')[3]][1],
                0.24,
                [
                    {
                        'bucket': blob.bucket.name,
                        'path': blob.name,
                        'generation': blob.generation,
                        'offset_frame': 0,
                        'frames': 12 * 320,
                        'sample_rate': 16000,
                    }
                ],
            )
            for index, blob in enumerate(blobs)
        ]
        paths = []
        for payloads, start in PACKS.values():
            path = tmp_path / f'audio_omi_opus_16000_1_fs320_{start}.bin'
            path.write_bytes(_make_opus_pack_bytes(payloads))
            paths.append(str(path))
        budget = budget or _budget()
        return pd.verdict(paths, UID, CID, 'omi', 'd1', object(), budget, True, jobs=jobs, artifacts=artifacts)

    return SimpleNamespace(shared=shared, regional=regional, receipts=receipts, add=add, verdict=verdict)


def _budget(max_objects=pd.MAX_OBJECTS):
    return pd.ArtifactReadBudget(float('inf'), pd.MAX_MANIFEST_TOTAL, max_objects)


def _receipt(bucket, path, manifest_path):
    media, manifest = bucket.blobs[path], bucket.blobs[manifest_path]
    return {
        'bucket': bucket.name,
        'path': path,
        'generation': str(media.generation),
        'sha256': media.metadata['sha256'],
        'manifest_path': manifest_path,
        'manifest_generation': str(manifest.generation),
        'manifest_sha256': manifest.metadata['sha256'],
        'samples': 12 * 320,
        'sample_rate': 16000,
    }


@pytest.mark.parametrize('homes', [('shared', 'shared'), ('regional', 'regional'), ('shared', 'regional')])
def test_the_proof_finds_every_pack_wherever_it_is_stored(archive, homes):
    blobs = [archive.add(getattr(archive, home), name) for home, name in zip(homes, PACKS)]
    result = archive.verdict(*blobs)
    assert (result.state, result.unmatched_runs) == ('matched', {})
    assert result.matched_seconds == pytest.approx(0.48)
    proven = {'capture_start': 1000.0, 'file_seconds': 0.48, 'matched_seconds': 0.48}
    assert result.receipt() == {'packet_match': proven}


@pytest.mark.parametrize('broken', ['shared', 'regional', 'receipts'])
def test_an_unreadable_archive_is_a_failed_check_and_never_missing_audio(archive, monkeypatch, broken):
    """Even with every admitted pack in the readable archive, the inventory is incomplete."""

    def unavailable(*_args, **_kwargs):
        raise ServiceUnavailable('storage unavailable')

    if broken == 'receipts':
        monkeypatch.setattr(raw_live_routes, 'committed_receipts', unavailable)
        blobs = [archive.add(archive.shared, name) for name in PACKS]
    else:
        blobs = [archive.add(bucket, name) for bucket, name in zip((archive.shared, archive.regional), PACKS)]
        monkeypatch.setattr(getattr(archive, broken), 'list_blobs', unavailable)
    result = archive.verdict(*blobs)
    assert (result.state, result.unmatched_runs) == ('check_failed', {})
    assert result.state in pd.RETRYABLE


def test_a_pack_held_in_both_archives_counts_once_at_the_committed_copy(archive):
    blobs = [archive.add(archive.shared, name) for name in PACKS]
    copy = archive.add(archive.regional, 'pack0')
    versions = []
    runs, _ = record_wal_sample.read_opus_manifest_inventory(UID, CID, _budget(), versions=versions)
    assert {item.name: item.bucket for item, _, _ in versions} == {
        copy.name: archive.regional,
        blobs[1].name: archive.shared,
    }
    assert [len(run) for run in runs] == [12, 12]
    result = archive.verdict(copy, blobs[1])
    assert (result.state, result.matched_seconds) == ('matched', pytest.approx(0.48))
    # Same path, same generation, other archive: not the object playback would read.
    assert (copy.name, copy.generation) == (blobs[0].name, blobs[0].generation)
    result = archive.verdict(*blobs)
    assert (result.state, result.matched_seconds) == ('partial', pytest.approx(0.24))
    span = {'path': copy.name, 'generation': copy.generation, 'first': 0, 'count': 12 * 320}
    assert RetainedProof.disjoint([{**span, 'bucket': archive.regional.name}], versions)
    assert not RetainedProof.disjoint([span], versions)
    # The shared copy cannot stand in for a committed copy that playback would reject.
    archive.receipts[0]['samples'] -= 1
    assert archive.verdict(copy, blobs[1]).state == 'check_failed'


def test_only_receipts_admit_regional_objects(archive):
    first = archive.add(archive.shared, 'pack0')
    unfinished = archive.add(archive.regional, 'pack1', commit=False)
    assert archive.verdict(first, unfinished).state == 'partial'
    path, manifest_path = unfinished.name, f'audio-outbox/{UID}/{CID}/pack1/manifest.json'
    archive.receipts.append(_receipt(archive.regional, path, manifest_path))
    assert archive.verdict(first, unfinished).state == 'matched'


@pytest.mark.parametrize(
    'field, value',
    [
        ('bucket', 'elsewhere'),
        ('path', f'raw-live/{UID}/other/pack1/0.bin'),
        ('generation', '999'),
        ('sha256', '0' * 64),
        ('manifest_path', f'audio-outbox/{UID}/{CID}/gone/manifest.json'),
        ('manifest_generation', '999'),
        ('manifest_sha256', '0' * 64),
        ('samples', 12 * 320 - 1),
        ('sample_rate', 48000),
    ],
)
def test_a_receipt_that_playback_would_reject_fails_the_check(archive, field, value):
    blobs = [archive.add(archive.regional, name) for name in PACKS]
    assert archive.verdict(*blobs).state == 'matched'
    archive.receipts[1][field] = value
    assert archive.verdict(*blobs).state == 'check_failed'


@pytest.mark.parametrize('kind', ['raw-live', 'audio-outbox'])
def test_a_missing_committed_object_fails_the_check(archive, kind):
    blobs = [archive.add(archive.regional, name) for name in PACKS]
    assert archive.verdict(*blobs).state == 'matched'
    del archive.regional.blobs[next(name for name in archive.regional.blobs if name.startswith(kind))]
    assert archive.verdict(*blobs).state == 'check_failed'


def test_a_framed_pack_needs_a_framed_manifest(archive):
    blobs = [archive.add(archive.regional, name) for name in PACKS]
    blobs[0].metadata['frame_schema'] = FRAME_SCHEMA
    assert archive.verdict(*blobs).state == 'check_failed'
    listed = archive.regional.blobs[archive.receipts[0]['manifest_path']]
    manifest = json.loads(listed.data)
    manifest['capture']['frame_schema'] = FRAME_SCHEMA
    body = json.dumps(manifest).encode()
    archive.regional.put(listed.name, body, {**listed.metadata, 'sha256': hashlib.sha256(body).hexdigest()})
    archive.receipts[0] = _receipt(archive.regional, blobs[0].name, listed.name)
    assert archive.verdict(*blobs).state == 'matched'


def test_a_regional_object_replaced_after_the_read_cannot_release_the_phone_copy(archive, monkeypatch):
    blobs = [archive.add(archive.regional, name) for name in PACKS]
    recheck = pd.recheck_manifest_inventory

    def replaced(versions, budget):
        moved = archive.regional.blob(blobs[0].name)
        moved.metageneration += 1
        archive.regional.blobs[moved.name] = moved
        recheck(versions, budget)

    monkeypatch.setattr(pd, 'recheck_manifest_inventory', replaced)
    assert archive.verdict(*blobs).state == 'check_failed'


def test_both_archives_share_one_set_of_read_limits(archive):
    for bucket, name in zip((archive.shared, archive.regional), PACKS):
        archive.add(bucket, name)
    _add_live_pcm_pack(archive.regional, UID, CID, 'pcm')
    archive.receipts.append(
        _receipt(archive.regional, f'raw-live/{UID}/{CID}/pcm/0.bin', f'audio-outbox/{UID}/{CID}/pcm/manifest.json')
    )

    def read(max_objects=pd.MAX_OBJECTS, **limits):
        budget = _budget(max_objects)
        runs, _ = record_wal_sample.read_opus_manifest_inventory(UID, CID, budget, **limits)
        return len(runs), budget.objects

    # Four listings, one receipt query and two manifest bodies. The derived PCM object is listed, not read.
    assert read(7, max_listed=3, max_packs=2) == (2, 7)
    for limits in ({'max_listed': 2}, {'max_packs': 1}, {'max_objects': 6}):
        with pytest.raises(pd.ArtifactReadLimit):
            read(**limits)


def test_without_regional_raw_live_the_route_index_is_never_read(archive, monkeypatch):
    blobs = [archive.add(archive.shared, name) for name in PACKS]
    archive.add(archive.regional, 'pack0')
    monkeypatch.delenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED')
    monkeypatch.setattr(raw_live_routes, 'committed_receipts', lambda *_a, **_k: pytest.fail('regional read'))
    monkeypatch.setattr(archive.regional, 'list_blobs', lambda **_k: pytest.fail('regional read'))
    assert archive.verdict(*blobs).state == 'matched'
