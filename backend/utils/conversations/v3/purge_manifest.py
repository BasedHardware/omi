"""Exact versions only. Never pass an approved recording to a prefix eraser."""

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from database import archive_links, audio_purge
from database.conversation_sources import names_a_document
from database.recording_purge_proof import MAX_OBJECTS, Refused, digest, require
from utils.other import storage

REGIONAL = ('record-wal', 'raw-live', 'audio-outbox')
DIRECT = ('chunks', 'audio', 'merged', 'playback', *REGIONAL)
UPLOADS = ('raw-sync', 'raw-mobile-batch')
MAX_UPLOADS = 4096


def _versions(bucket, prefix, limit):
    result = []
    for blob in bucket.list_blobs(prefix=prefix, versions=True, max_results=limit + 1, timeout=5, retry=None):
        require(len(result) < limit and blob.name.startswith(prefix), 'coverage')
        result.append(blob)
    return result


def _uploads(bucket, uid):
    versions = []
    for family in UPLOADS:
        versions.extend(_versions(bucket, f'{family}/{uid}/', MAX_UPLOADS - len(versions)))
    return versions


def _target(blob, uid, rid, direct, protected):
    meta = blob.metadata or {}
    require(isinstance(meta, dict) and isinstance(meta.get('conversation_id', ''), str), 'shared')
    links = audio_purge.original_names(meta)
    if links is None or meta.get(archive_links.UNCERTAIN):
        raise Refused('shared')
    if not direct:
        owner = meta.get('conversation_id')
        require(links and owner not in (None, '', 'unknown'), 'shared')
        require(all(names_a_document(n) and n not in ('multiple', 'unknown') for n in links), 'shared')
        if owner == 'multiple':
            require(len(links) >= 2, 'shared')
        if links.isdisjoint(protected):
            return None
    require(
        links <= {rid}
        and meta.get('conversation_id', rid) == rid
        and meta.get('uid', uid) == uid
        and meta.get('owner_id', uid) == uid,
        'shared',
    )
    require(not getattr(blob, 'temporary_hold', False) and not getattr(blob, 'event_based_hold', False), 'hold')
    version = {
        'bucket': blob.bucket.name,
        'path': blob.name,
        'generation': int(blob.generation or 0),
        'metageneration': int(blob.metageneration or 0),
        'bytes': blob.size,
    }
    require(
        version['generation'] > 0 and version['metageneration'] > 0 and type(blob.size) is int and blob.size >= 0,
        'version',
    )
    return version


def inventory(client, uid, rid, protected) -> dict[str, Any]:
    """Mirror storage._purge_files. Only independent, read-only listings can overlap."""
    private = storage.private_cloud_sync_bucket
    require(private and not os.getenv('OMI_LOCAL_STORAGE_ROOT'), 'storage')
    require(not os.getenv('BUCKET_CANONICAL_AUDIO'), 'canonical')
    scopes: dict[str, tuple[str, ...]] = {
        name: DIRECT for name in (private, os.getenv('BUCKET_AUDIO_DERIVED', '').strip()) if name
    }
    if regional := storage.canonical_regional_bucket():
        scopes.setdefault(regional, REGIONAL)
    objects = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        uploads = pool.submit(_uploads, storage.recording_purge_bucket(private), uid)
        lists = []
        for name, families in scopes.items():
            bucket = storage.recording_purge_bucket(name)
            for family in families:
                lists.append(pool.submit(_versions, bucket, f'{family}/{uid}/{rid}/', MAX_OBJECTS))
        for future in [*lists, uploads]:
            for blob in future.result():
                item = _target(blob, uid, rid, future is not uploads, protected)
                if item is not None:
                    require(len(objects) < MAX_OBJECTS, 'coverage')
                    objects.append(item)
    require(archive_links.open_paths(uid, firestore_client=client, empty_only=True) == set(), 'intake')
    return {'objects': sorted(objects, key=digest), 'buckets': sorted(scopes)}


def check(client, entry, removed=0):
    expected = entry['manifest']
    require(
        inventory(client, entry['uid'], entry['rid'], entry['protected'])
        == {**expected, 'objects': expected['objects'][removed:]}
    )


def version_absent(item):
    blob = storage.recording_purge_bucket(item['bucket']).blob(item['path'], generation=item['generation'])
    return not blob.exists(timeout=5, retry=None)


def erase(client, entry, token, fence, record):
    uid, rid = entry['uid'], entry['rid']
    for index, item in enumerate(entry['manifest']['objects']):
        blob = storage.recording_purge_bucket(item['bucket']).blob(item['path'], generation=item['generation'])
        batch = audio_purge.delete_controlled_generation(client, uid, token, blob, item, fence)
        record(batch, index + 1, item['bytes'])
    check(client, entry, len(entry['manifest']['objects']))
    for name in entry['manifest']['buckets']:
        storage.invalidate_pack_index(storage.recording_purge_bucket(name), uid, rid)
