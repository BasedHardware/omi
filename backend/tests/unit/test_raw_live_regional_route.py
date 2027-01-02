"""A failed two-object write stays on its reserved route across rollback."""

from functools import partial
from pathlib import Path
import time
from types import SimpleNamespace

import yaml

import pytest
from google.api_core.exceptions import NotFound

from database import conversation_merge_jobs, raw_live_route_writes, raw_live_routes
from database.conversation_merge_policy import UploadPending
from tests.unit.fixtures.listen_merge_routes import CID, UID, route, world as world
from tests.unit.test_audio_custody_frames import frame
from tests.unit.test_live_audio_hold import host, quick as quick, second, settled, speak
from tests.unit.test_audio_durable_outbox import Blob, Bucket, remote
from utils import audio_index
from utils.conversations.merge_conversations_job import regional_pack_paths
from utils.other import audio_frame_table, audio_outbox, live_audio_archive, raw_audio_read, storage


def test_shared_wal_destination_does_not_enable_raw_live_discovery_or_reservations(monkeypatch):
    from config.record_wal_storage import new_raw_live_route, new_record_wal_route, raw_live_regional_bucket

    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', 'regional')
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_WAL_PERCENT', '100')
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '100')
    monkeypatch.delenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', raising=False)
    assert new_record_wal_route('owner') == 'regional'
    assert raw_live_regional_bucket() == ''
    assert new_raw_live_route('owner') is None


@pytest.mark.asyncio
@pytest.mark.parametrize('framed', [True, False])
@pytest.mark.parametrize('protection', ['standard', 'enhanced'])
async def test_rejected_regional_pack_survives_hold_without_publication(world, quick, monkeypatch, framed, protection):
    monkeypatch.setattr(storage.users_db, 'get_data_protection_level', lambda uid: protection)
    quick(HOLD_SECONDS=0.25)
    monkeypatch.setenv('AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED', 'false')
    monkeypatch.setattr(live_audio_archive, 'framed_pack', lambda uid: framed)
    monkeypatch.setattr(conversation_merge_jobs, 'merged_away', lambda *args: False)
    attempts = []

    def commit(*args, **kwargs):
        attempts.append(args)
        return audio_outbox.commit_capture(*args, **kwargs)

    monkeypatch.setattr(live_audio_archive, 'commit_capture', commit)
    socket = host()
    archive = live_audio_archive.LiveAudioArchive(socket)
    await speak(archive, 0, 2, CID)
    # Simulate a bad frozen table after the arrival clock has already been normalized.
    archive.frames[id(archive.packs[0])][1]['start'] = 1000
    await archive.leave()
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '0')
    await settled(archive)

    assert len(attempts) >= 2 and not archive.uncommitted
    assert not socket.events
    row = route(world)
    assert row['pending_for'] == CID and 'receipt' not in row and 'published_for' not in row
    assert row['bucket'] == world.regional.name
    assert not world.private.list_blobs('')
    (original,) = world.regional.list_blobs('')
    assert original.name == row['path']
    payload = original.data
    if protection == 'enhanced':
        assert original.name.endswith('.enc')
        payload = storage.encryption.decrypt_audio_chunk(payload, UID)[0]
    assert payload == second(0) + second(1)
    with pytest.raises(UploadPending):
        regional_pack_paths(UID, CID, before_copy=True)
    assert raw_audio_read.list_packs(world.private, UID, CID, fresh=True, strict=True) == []

    original_bytes = original.data
    with pytest.raises(ValueError, match='capture frames overlap'):
        audio_outbox.commit_capture(*attempts[0])
    assert world.regional.blob(row['path']).data == original_bytes
    world.db.document(f'users/{UID}/deleted_conversations/{CID}').create({})
    with pytest.raises(ValueError, match='conversation deletion'):
        audio_outbox.commit_capture(*attempts[0])


@pytest.mark.parametrize('framed', [True, False])
def test_regional_custody_retry_and_inventory_without_bucket_listing(remote, monkeypatch, framed):
    uid, cid = 'owner', 'conversation'
    regional = Bucket()
    regional.name = 'canonical-regional'
    buckets = {bucket.name: bucket for bucket in (remote, regional)}
    client = SimpleNamespace(bucket=buckets.__getitem__)
    remote.client = regional.client = client
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(Blob, 'exists', lambda blob, **kwargs: blob.data is not None, raising=False)
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', regional.name)
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '100')
    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'true')
    monkeypatch.setenv('RAW_LIVE_GAPPED_PACKS_ENABLED', 'true')

    rows = {}

    def reserve(owner, conversation, path, choose_bucket):
        assert (owner, conversation) == (uid, cid)
        if path not in rows:
            rows[path] = {'bucket': choose_bucket()}
        return rows[path]

    def publish(owner, conversation, receipt):
        assert (owner, conversation) == (uid, cid)
        row = rows[receipt['path']]
        assert row['bucket'] == receipt['bucket']
        row['receipt'] = receipt

    def inventory(owner, conversation, *, limit, timeout):
        assert (owner, conversation) == (uid, cid)
        return [row['receipt'] for row in rows.values() if 'receipt' in row][:limit]

    monkeypatch.setattr(raw_live_route_writes, 'reserve', reserve)
    monkeypatch.setattr(raw_live_route_writes, 'publish', publish)
    monkeypatch.setattr(raw_live_routes, 'committed_receipts', inventory)

    def lookup(owner, path, *, timeout):
        assert owner == uid
        return rows.get(path, {}).get('receipt')

    monkeypatch.setattr(raw_audio_read, 'receipt_for_path', lookup)
    monkeypatch.setattr(raw_live_routes, 'receipt_for_path', lookup)

    def no_regional_listing(*args, **kwargs):
        pytest.fail('serving raw-live discovery must use the route index')

    monkeypatch.setattr(regional, 'list_blobs', no_regional_listing)
    media = b'\x04\x17' * 160
    frames = [frame(media, 1000), frame(media, 1003, 1, len(media), True)]
    real_archive = storage.archive_capture_bytes

    def fail_manifest(*args, **kwargs):
        if args[2] == 'audio-outbox':
            raise OSError('manifest PUT failed')
        return real_archive(*args, **kwargs)

    def commit(sequence=0, clock_source='server_projected'):
        return audio_outbox.commit_pcm_window(
            uid,
            media * 2,
            cid,
            1000,
            16000,
            'root',
            sequence,
            frames,
            data_protection_level='standard',
            framed=framed,
            clock_source=clock_source,
        )

    monkeypatch.setattr(storage, 'archive_capture_bytes', fail_manifest)
    with pytest.raises(OSError, match='manifest PUT'):
        commit()
    assert [row['bucket'] for row in rows.values()] == [regional.name]
    assert raw_audio_read.list_packs(remote, uid, cid, fresh=True, strict=True) == []

    monkeypatch.setenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', '0')
    monkeypatch.setattr(storage, 'archive_capture_bytes', real_archive)
    receipt = commit()
    assert receipt.bucket == regional.name
    assert commit() == receipt
    with pytest.raises(ValueError, match='manifest digest mismatch'):
        commit(clock_source='arrival_estimate')
    assert not remote.list_blobs('raw-live/')
    assert audio_outbox.read_pcm(uid, receipt) == media * 2

    legacy = commit(sequence=2)
    assert legacy.bucket == remote.name
    assert commit(sequence=2) == legacy

    packs = raw_audio_read.list_packs(remote, uid, cid, fresh=True, strict=True)
    deadline = time.monotonic() + 5

    def parallel_packs():
        return raw_audio_read.list_packs(
            remote,
            uid,
            cid,
            fresh=True,
            strict=True,
            deadline=deadline,
            regional_map=partial(audio_index._regional_map, deadline=deadline),
        )

    assert parallel_packs() == packs
    with monkeypatch.context() as patch:
        for name in ('reload', 'download_as_bytes'):
            patch.setattr(regional.blob(receipt.manifest_path), name, lambda **kwargs: pytest.fail('manifest read'))
        everything = {'start': 999.0, 'samples': 16000 * 10, 'sample_rate': 16000}
        covered = raw_audio_read.covers_interval([{'timestamp': 999.0, 'span': everything}])
        assert raw_audio_read.list_packs(remote, uid, cid, fresh=True, strict=True, covered=covered) == []
    media_blob = regional.blob(receipt.path)
    digest = media_blob.stored_metadata['sha256']
    media_blob.stored_metadata['sha256'] = 'changed'
    with pytest.raises(ValueError, match='media digest mismatch'):
        parallel_packs()
    media_blob.stored_metadata['sha256'] = digest
    assert {pack['path'] for pack in packs} == {receipt.path, legacy.path}
    assert {pack['path'] for pack in raw_audio_read.list_packs(regional, uid, cid, fresh=True, strict=True)} == {
        receipt.path
    }
    assert {pack['generation'] for pack in packs if pack['path'] == receipt.path} == {int(receipt.generation)}
    assert raw_audio_read.read_pack(remote, receipt.path, uid) == media * 2
    if not framed:
        blob = regional.blob(receipt.path)
        pinned = SimpleNamespace(name=blob.name, generation=blob.generation, metadata=None)
        saved_frames, rate = audio_frame_table.gapped_frames(regional, pinned, uid, metadata=blob.metadata)
        assert rate == 16000
        assert [row['start'] for row in saved_frames] == [1000, 1003]

    # A later current generation must never silently replace the acknowledged one.
    regional.blob(receipt.manifest_path).generation += 1
    with pytest.raises(NotFound):
        parallel_packs()
    with pytest.raises(NotFound):
        audio_outbox.read_pcm(uid, receipt)
    with pytest.raises(NotFound):
        commit()


def test_route_transactions_keep_the_first_destination_and_respect_conversation_deletion(monkeypatch):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    client = StrictFirestore()
    monkeypatch.setattr(raw_live_route_writes, 'get_firestore_client', lambda: client)
    uid, cid, path = 'owner', 'conversation', 'raw-live/owner/conversation/pack.bin'
    selected = raw_live_route_writes.reserve(uid, cid, path, lambda: 'regional')
    assert selected['bucket'] == 'regional'
    assert raw_live_route_writes.reserve(uid, cid, path, lambda: 'private') == selected

    with pytest.raises(ValueError, match='protection changed'):
        raw_live_route_writes.reserve(uid, cid, path + '.enc', lambda: 'private')

    receipt = {'bucket': 'regional', 'path': path, 'generation': '17'}
    raw_live_route_writes.publish(uid, cid, receipt)
    raw_live_route_writes.publish(uid, cid, receipt)
    assert raw_live_route_writes.reserve(uid, cid, path, lambda: 'private')['receipt'] == receipt

    with pytest.raises(ValueError, match='receipt changed'):
        raw_live_route_writes.publish(uid, cid, {**receipt, 'generation': '18'})

    client.document(f'users/{uid}/deleted_conversations/{cid}').create({})
    with pytest.raises(ValueError, match='conversation deletion'):
        raw_live_route_writes.reserve(uid, cid, path, lambda: 'private')
    with pytest.raises(ValueError, match='reservation is unavailable'):
        raw_live_route_writes.publish(uid, cid, receipt)


def test_conversation_erasure_sweeps_unreceipted_regional_pack_and_manifest(monkeypatch):
    from tests.unit.test_owner_storage_purge_and_gate import _Bucket, _Client

    scope = 'owner/conversation'
    retained = 'owner/other'
    prefixes = ('raw-live', 'audio-outbox')
    buckets = {
        name: _Bucket({f'{prefix}/{cid}/object' for prefix in prefixes for cid in (scope, retained)})
        for name in ('private', 'regional')
    }
    monkeypatch.setattr(storage, '_get_storage_client', lambda: _Client(buckets))
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setenv('BUCKET_PRIVATE_CLOUD_SYNC', 'private')
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', 'regional')
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    cleanup = []

    def remove_routes(uid, cid):
        assert all(
            bucket.names == {f'{prefix}/{retained}/object' for prefix in prefixes} for bucket in buckets.values()
        )
        cleanup.append((uid, cid))

    monkeypatch.setattr(raw_live_route_writes, 'delete_conversation_routes', remove_routes)
    storage.delete_conversation_audio_files('owner', 'conversation')
    assert cleanup == [('owner', 'conversation')]


def test_prod_new_canonical_assignments_and_reader_discovery():
    backend = Path(__file__).resolve().parents[2]
    prod = yaml.safe_load((backend / 'deploy/runtime_env/prod.overlay.yaml').read_text())
    configured = []

    def collect(node):
        if isinstance(node, dict):
            if 'AUDIO_CANONICAL_REGIONAL_WAL_PERCENT' in node:
                env = {
                    key: row['value']
                    for key, row in node.items()
                    if key.startswith(('AUDIO_CANONICAL_', 'BUCKET_AUDIO_CANONICAL_', 'PUSHER_INVENTORY_'))
                }
                configured.append(env)
            for item in node.values():
                collect(item)

    collect(prod)
    assert len(configured) == 6
    for env in configured:
        assert env['BUCKET_AUDIO_CANONICAL_REGIONAL'] == 'omi-audio-canonical-uc1'
        assert env['AUDIO_CANONICAL_REGIONAL_WAL_PERCENT'] == '1'
        assert env['AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT'] == '100'
        assert env['AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED'] == 'true'
        assert env['PUSHER_INVENTORY_MANIFEST_LONG_TTL_ENABLED'] == 'true'
    reader = yaml.safe_load(
        (backend / 'charts/batch-pipeline-worker/prod_omi_batch-pipeline-worker_values.yaml').read_text()
    )
    assert reader['audioCanonicalRegionalBucket'] == 'omi-audio-canonical-uc1'
    assert reader['audioCanonicalRegionalRawLiveEnabled'] is True
