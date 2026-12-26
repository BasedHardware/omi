"""Keep a merge source's stored audio that only its time says is also stored elsewhere.

A recording often stores the same second twice: raw, and in the file that plays. A listing leaves out raw audio
wherever other audio has the same time. That is right for playback, but two connections can overlap in time with
different sound, and a merge then deletes its sources. So the merged recording gets this audio too. There, the same
copied files still cover its time, so nothing new is played.
"""

import hashlib
from concurrent.futures import wait
from typing import Any

from google.api_core.exceptions import NotFound, PreconditionFailed

from utils import encryption
from utils.conversations.merge_skipped_audio import MergeAudioOutcome, count_audio, stored_seconds
from utils.executors import storage_executor
from utils.other import storage
from utils.other.audio_frame_table import FRAME_SCHEMA, committed_frames, gapped_frames
from utils.other.audio_outbox import commit_capture
from utils.other.raw_live_source import receipt_bucket

# The pool is shared, so one merge takes only a few of its workers. A pack holds about a minute of sound.
PARALLEL_COPIES = 8
# Audio no listing could read before the merge. One such pack makes a strict reader refuse the whole recording, so
# the merged recording keeps it apart, where only deletion, an export and the next merge find it.
SET_ASIDE = 'set-aside'


def carry_audio(uid: str, target_id: str, items: list[dict[str, Any]], source_ids: list[str]) -> None:
    """Store every item under the merged recording, or raise with all sources intact. A repeat writes nothing new."""
    items = items + _set_aside_before(uid, source_ids)
    for at in range(0, len(items), PARALLEL_COPIES):
        batch = items[at : at + PARALLEL_COPIES]
        copies = [storage_executor.submit(_carry, uid, target_id, item.get('run', item)) for item in batch]
        wait(copies)  # None may still be writing once a failed merge is rolled back.
        for item, copy in zip(batch, copies):
            if copy.exception() is not None:
                count_audio(MergeAudioOutcome.STOPPED, 1, stored_seconds(item))
            copy.result()
            count_audio(MergeAudioOutcome.CARRIED, 1, stored_seconds(item))


def _set_aside_before(uid: str, source_ids: list[str]) -> list[dict[str, Any]]:
    """A source that is itself a merged recording can hold audio no listing shows."""
    bucket = storage.get_private_cloud_sync_bucket()
    return [
        {'path': blob.name, 'generation': blob.generation}
        for source_id in source_ids
        for blob in bucket.list_blobs(prefix=f'audio-outbox/{uid}/{source_id}/{SET_ASIDE}/', timeout=30, retry=None)
    ]


def _carry(uid: str, target_id: str, stored: dict[str, Any]) -> None:
    private = storage.get_private_cloud_sync_bucket()
    path, generation = stored['path'], int(stored['generation'])
    prefix, owner, source_id, rest = path.split('/', 3)
    if owner != uid or prefix not in ('raw-live', 'chunks', 'audio-outbox'):
        raise ValueError('merge source audio is outside its owner')
    if prefix == 'audio-outbox':
        _copy(uid, private, private.blob(path), generation, private, f'{prefix}/{uid}/{target_id}/{rest}')
        return
    aside = f'audio-outbox/{uid}/{target_id}/{SET_ASIDE}/{prefix}/{source_id}/{rest}'
    if prefix == 'chunks':
        bucket = storage.chunk_source_bucket(stored.get('bucket'))
        _copy(uid, bucket, bucket.blob(path), generation, private, aside)
        return
    bucket = receipt_bucket(private, stored.get('bucket') or private.name)
    blob = bucket.blob(path, generation=generation)
    blob.reload(if_generation_match=generation, timeout=10, retry=None)
    metadata = blob.metadata or {}
    if stored.get('reason') not in (None, 'disabled'):
        _copy(uid, bucket, blob, generation, private, aside)
    elif metadata.get('frame_schema') != FRAME_SCHEMA and metadata.get('gap_count') == '0':
        # The private bucket is always listed. A regional pack without a committed route is not.
        _copy(uid, bucket, blob, generation, private, f'{prefix}/{uid}/{target_id}/{rest}')
    elif not _commit_with_frames(uid, target_id, rest, bucket, blob, generation):
        _copy(uid, bucket, blob, generation, private, aside)


def _commit_with_frames(uid, target_id, rest, bucket, blob, generation) -> bool:
    """Only a pack's manifest knows its gaps, and it names the pack's own recording. So the copy gets a new one."""
    metadata = blob.metadata or {}
    framed = metadata.get('frame_schema') == FRAME_SCHEMA
    try:
        frames, _ = (committed_frames if framed else gapped_frames)(bucket, blob, uid)
        raw = blob.download_as_bytes(if_generation_match=generation, timeout=30, retry=None)
        encrypted = metadata.get('encrypted') == 'true'
        raw = encryption.decrypt_audio_file(raw, uid) if encrypted else raw
        if hashlib.sha256(raw).hexdigest() != metadata['sha256']:
            return False
    except (NotFound, ValueError, KeyError, TypeError):
        return False  # Damaged before the merge.
    commit_capture(
        uid,
        raw,
        f"{target_id}/{rest.rsplit('/', 1)[0]}",
        {**metadata, 'conversation_id': target_id},
        frames,
        data_protection_level='enhanced' if encrypted else 'standard',
    )
    return True


def _copy(uid, bucket, blob, generation, target, name) -> None:
    """A server-side copy of exactly the listed version. It never replaces what is already there."""
    try:
        with storage.owner_storage_write_gate(uid, target):
            bucket.copy_blob(
                blob, target, name, if_generation_match=0, if_source_generation_match=generation, retry=None
            )
    except PreconditionFailed:
        blob.reload(if_generation_match=generation, timeout=10, retry=None)
        there = target.get_blob(name, retry=None)
        if there is None or (there.size, getattr(there, 'crc32c', None)) != (blob.size, getattr(blob, 'crc32c', None)):
            raise
