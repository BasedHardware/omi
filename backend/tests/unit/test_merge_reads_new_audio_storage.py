"""A merge keeps every sample of recordings stored with compressed manifests and one PCM copy."""

import struct

import pytest
from cryptography.exceptions import InvalidTag

from database import raw_live_routes
from tests.unit.fixtures.single_pcm_world import CountingBlob
from tests.unit.test_audio_custody_frames import frame
from tests.unit.test_audio_durable_outbox import Blob, remote  # noqa: F401 (fixture)
from tests.unit.test_raw_live_receipt_recovery import world  # noqa: F401 (fixture)
from utils.conversations import merge_conversations as merge
from utils.other import audio_outbox, raw_audio_read, single_pcm_copy, storage

UID, TARGET, RATE = 'owner', 'merged', 16000
SOURCES = {'a': 1000.0, 'b': 2000.0}


def pcm(cid):
    return struct.pack('<h', 7 if cid == 'a' else 9) * 320


@pytest.fixture
def stored(world, monkeypatch):  # noqa: F811
    monkeypatch.setenv('AUDIO_CUSTODY_MANIFEST_GZIP_PERCENT', '100')
    monkeypatch.setenv('AUDIO_CUSTODY_SINGLE_PCM_PERCENT', '100')
    monkeypatch.setattr(Blob, 'open', CountingBlob.open, raising=False)
    monkeypatch.setattr(Blob, '_stored', lambda blob: None, raising=False)
    monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda bucket: False)
    monkeypatch.setattr(merge, '_get_storage_client', lambda: world.private.client)
    monkeypatch.setattr(merge, 'private_cloud_sync_bucket', world.private.name)
    monkeypatch.setattr(merge, 'owner_storage_write_gate', storage.owner_storage_write_gate)
    monkeypatch.setattr(merge.conversations_db, 'create_audio_files_from_chunks', lambda uid, cid: ['audio'])
    monkeypatch.setattr(single_pcm_copy.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **kw: {})

    def receipts(uid, cid, **kwargs):
        rows = [row for path, row in world.db.rows.items() if path[-2] == 'raw_live_routes']
        return [row['receipt'] for row in rows if row.get('published_for') == cid]

    def receipt_for_path(uid, path, **kwargs):
        return next((row for cid in SOURCES for row in receipts(uid, cid) if row['path'] == path), None)

    monkeypatch.setattr(raw_live_routes, 'committed_receipts', receipts)
    monkeypatch.setattr(raw_audio_read, 'receipt_for_path', receipt_for_path)

    def copy_blob(source, bucket, name, *, if_generation_match, retry, if_source_generation_match=None):
        assert if_generation_match == 0 and retry is None
        assert if_source_generation_match in (None, source.generation)
        copy = bucket.blob(name)
        copy.metadata = dict(source.stored_metadata)
        copy.upload_from_string(source.data, if_generation_match=0)

    for bucket in (world.private, world.regional):
        monkeypatch.setattr(bucket, 'copy_blob', copy_blob, raising=False)
    return world


def original(cid, level):
    """What Listen stores: the original pack and its compressed manifest."""
    data, start = pcm(cid), SOURCES[cid]
    frames = [frame(data[:320], start), frame(data[320:], start + 0.01, 1, 320)]
    return audio_outbox.commit_pcm_window(
        UID, data, cid, start, RATE, 'root', 0, frames, data_protection_level=level, framed=True
    )


def single_copy(cid, level):
    """What Pusher stores once Listen confirms the original: one chunk, no pack of its own."""
    return single_pcm_copy.commit_pcm_chunk(UID, pcm(cid), cid, SOURCES[cid], RATE, level)


def run_merge(stored):
    """The merge's own copy, then the loss of every source object, as its deletion does."""
    merge._copy_audio_chunks_for_merge(UID, [{'id': cid} for cid in SOURCES], TARGET, strict=True, skip_existing=True)
    for bucket in (stored.private, stored.regional):
        for name, blob in bucket.blobs.items():
            if name.split('/')[2] in SOURCES:
                blob.data = None
    chunks = sorted(storage.list_audio_chunks(UID, TARGET), key=lambda chunk: chunk['timestamp'])
    return [
        (
            chunk['timestamp'],
            storage.download_audio_chunks_and_merge(UID, TARGET, [chunk['timestamp']], fill_gaps=False),
        )
        for chunk in chunks
    ]


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize('regional', ['0', '100'])
@pytest.mark.parametrize('copies', ['both', 'original_only', 'single_copy_only', 'original_unreadable'])
def test_merge_keeps_every_sample_from_whichever_copy_exists(stored, monkeypatch, copies, regional, level):
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', regional)
    for cid in SOURCES:
        if copies != 'single_copy_only':
            receipt = original(cid, level)
            bucket = stored.regional if regional == '100' else stored.private
            manifest = bucket.blob(receipt.manifest_path)
            assert manifest.stored_metadata['manifest_encoding'] == 'gzip'
            if copies == 'original_unreadable':
                manifest.data = manifest.data[:-4]
        if copies != 'original_only':
            single_copy(cid, level)
            assert len(stored.private.list_blobs(f'chunks/{UID}/{cid}/')) == 1
    if copies == 'original_unreadable' and level == 'enhanced':
        with pytest.raises(InvalidTag):  # Stops before anything is deleted.
            run_merge(stored)
        assert all(stored.private.list_blobs(f'chunks/{UID}/{cid}/') for cid in SOURCES)
        return
    assert run_merge(stored) == [(SOURCES[cid], pcm(cid)) for cid in SOURCES]
