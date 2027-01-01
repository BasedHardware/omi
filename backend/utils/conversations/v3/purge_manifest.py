"""Exact versions only. Never pass an approved recording to a prefix eraser."""

import os
from typing import Any

from database import archive_links, audio_purge
from database.recording_purge_proof import digest, require
from utils.other import audio_packs, storage

DIRECT = ('chunks', 'audio', 'merged', 'playback', 'raw-live', 'audio-outbox', 'record-wal')
UPLOADS = ('raw-sync', 'raw-mobile-batch')
MAX_SCOPE = 256
MAX_OBJECTS = 32


def inventory(client, uid, rid) -> dict[str, Any]:
    """Freeze neighboring playback too. A truncated negative proof is unusable."""
    private = storage.private_cloud_sync_bucket
    require(private and not os.getenv('OMI_LOCAL_STORAGE_ROOT'), 'storage')
    buckets = {private, os.getenv('BUCKET_AUDIO_DERIVED', '').strip(), storage.canonical_regional_bucket()} - {'', None}
    if os.getenv('BUCKET_CANONICAL_AUDIO'):
        # Even an empty legacy archive needs a new deletion marker. There is
        # no version-only primitive for this or a surviving-pack rewrite.
        canonical = storage.get_canonical_audio_bucket()
        for prefix in (audio_packs.INDEX_PREFIX, audio_packs.PACK_PREFIX, audio_packs.SOURCE_PREFIX):
            found = canonical.list_blobs(prefix=audio_packs.owner_prefix(prefix, uid), versions=True, max_results=1)
            require(next(iter(found), None) is None, 'canonical')
        require(False, 'canonical')
    objects, neighbors = [], []
    remaining = MAX_SCOPE
    for name in sorted(buckets):
        bucket = storage.recording_purge_bucket(name)
        for family in DIRECT + UPLOADS:
            prefix = f'{family}/{uid}/'
            for blob in bucket.list_blobs(
                prefix=prefix, versions=True, max_results=remaining + 1, timeout=5, retry=None
            ):
                remaining -= 1
                require(remaining >= 0 and blob.name.startswith(prefix), 'coverage')
                meta = blob.metadata or {}
                links = audio_purge.original_names(meta)
                require(links is not None and not meta.get(archive_links.UNCERTAIN), 'shared')
                direct = family in DIRECT
                belongs = blob.name.startswith(f'{prefix}{rid}/') if direct else rid in links
                if not direct:
                    require(links and meta.get('conversation_id') not in (None, '', 'unknown', 'multiple'), 'shared')
                version: dict[str, Any] = {
                    'bucket': name,
                    'path': blob.name,
                    'generation': int(blob.generation or 0),
                    'metageneration': int(blob.metageneration or 0),
                    'bytes': blob.size,
                }
                require(
                    version['generation'] > 0
                    and version['metageneration'] > 0
                    and type(blob.size) is int
                    and blob.size >= 0,
                    'version',
                )
                if not belongs:
                    require(rid not in links, 'shared')
                    neighbors.append(digest(version))
                    continue
                require(
                    links is not None
                    and links <= {rid}
                    and meta.get("conversation_id", rid) == rid
                    and meta.get('uid', uid) == uid
                    and meta.get('owner_id', uid) == uid,
                    'shared',
                )
                require(
                    not getattr(blob, 'temporary_hold', False) and not getattr(blob, 'event_based_hold', False), 'hold'
                )
                require(len(objects) < MAX_OBJECTS, 'coverage')
                objects.append(version)
    require(archive_links.open_paths(uid, firestore_client=client, empty_only=True) == set(), 'intake')
    return {'objects': sorted(objects, key=digest), 'neighbors': digest(sorted(neighbors)), 'buckets': sorted(buckets)}


def check(client, entry, removed=0):
    expected = entry['manifest']
    require(inventory(client, entry['uid'], entry['rid']) == {**expected, 'objects': expected['objects'][removed:]})


def erase(client, entry, token, fence, record):
    uid, rid = entry['uid'], entry['rid']
    for index, item in enumerate(entry['manifest']['objects']):
        check(client, entry, index)
        blob = storage.recording_purge_bucket(item['bucket']).blob(item['path'], generation=item['generation'])
        audio_purge.delete_controlled_generation(client, uid, token, blob, item, fence)
        record(index + 1)
    check(client, entry, len(entry['manifest']['objects']))
    for name in entry['manifest']['buckets']:
        storage.invalidate_pack_index(storage.recording_purge_bucket(name), uid, rid)
