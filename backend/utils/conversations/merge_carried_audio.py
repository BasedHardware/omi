"""Keep a merge source's stored audio that only its time says is also stored elsewhere.

A recording often stores the same second twice: raw, and in the file that plays. A listing leaves out raw audio
wherever other audio has the same time. That is right for playback, but two connections can overlap in time with
different sound, and a merge then deletes its sources. So the merged recording keeps this audio too.

It is kept apart from the raw audio that playback looks at. The copied files already cover its time, so no reader needs
it there, and one pack that a strict reader can't open makes it refuse the whole recording.
"""

from concurrent.futures import wait
from typing import Any

from google.api_core.exceptions import PreconditionFailed
from google.cloud.storage.retry import DEFAULT_RETRY

from database.audio_timeline import parse_span_blob_metadata
from utils.conversations.merge_skipped_audio import MergeAudioOutcome, count_audio, stored_seconds
from utils.executors import storage_executor
from utils.other import storage
from utils.other.raw_live_source import receipt_bucket

# The pool is shared, so one merge takes only a few of its workers.
PARALLEL_COPIES = 8
# A long recording needs hundreds of calls, and one that fails stops the merge. Every call here can be repeated.
RETRY = DEFAULT_RETRY.with_timeout(30)
# Under the recording's ``audio-outbox/``, where only deletion, an export and the next merge find it.
SET_ASIDE = 'set-aside'


def carry_audio(uid: str, target_id: str, items: list[dict[str, Any]], source_ids: list[str], private: Any) -> None:
    """Store every item under the merged recording, or raise with all sources intact. A repeat writes nothing new."""
    items = items + _set_aside_before(uid, source_ids, private)
    for at in range(0, len(items), PARALLEL_COPIES):
        batch = items[at : at + PARALLEL_COPIES]
        copies = [storage_executor.submit(_carry, uid, target_id, item.get('run', item), private) for item in batch]
        wait(copies)  # None may still be writing once a failed merge is rolled back.
        for item, copy in zip(batch, copies):
            if not item.get('manifest'):  # Part of the piece it describes, which is counted.
                outcome = MergeAudioOutcome.CARRIED if copy.exception() is None else MergeAudioOutcome.STOPPED
                count_audio(outcome, 1, stored_seconds(item))
        for copy in copies:
            copy.result()


def _set_aside_before(uid: str, source_ids: list[str], private: Any) -> list[dict[str, Any]]:
    """A source that is itself a merged recording can hold audio no listing shows."""
    return [
        {'path': blob.name, 'generation': blob.generation, **_described(blob)}
        for source_id in source_ids
        for blob in private.list_blobs(prefix=f'audio-outbox/{uid}/{source_id}/{SET_ASIDE}/', timeout=30, retry=RETRY)
    ]


def _described(blob: Any) -> dict[str, Any]:
    """What the counter needs to know about a set-aside object: the seconds it holds, or that it is a manifest."""
    if blob.name.split('/')[5] == 'audio-outbox':
        return {'manifest': True}
    metadata = blob.metadata or {}
    if span := parse_span_blob_metadata(metadata):
        return {'seconds': span['samples'] / span['sample_rate']}
    return {'start': metadata.get('capture_start'), 'end': metadata.get('capture_end')}


def _carry(uid: str, target_id: str, stored: dict[str, Any], private: Any) -> None:
    path, generation = stored['path'], int(stored['generation'])
    prefix, owner, name = path.split('/', 2)
    if owner != uid or prefix not in ('raw-live', 'chunks', 'audio-outbox'):
        raise ValueError('merge source audio is outside its owner')
    into = f'audio-outbox/{uid}/{target_id}'
    if prefix == 'audio-outbox':  # Set aside by an earlier merge.
        _copy(uid, private, path, generation, private, f"{into}/{name.split('/', 1)[1]}")
        return
    if prefix == 'chunks':
        bucket = storage.chunk_source_bucket(stored.get('bucket'))
    else:
        bucket = receipt_bucket(private, stored.get('bucket') or private.name)
    # The bucket and the source recording stay in the name, so no two objects meet.
    aside = f'{into}/{SET_ASIDE}/{bucket.name}'
    if prefix == 'raw-live':
        # The pack's manifest has its gaps and frame times. Its folder has the same name as the pack's.
        folder = f"audio-outbox/{uid}/{name.rsplit('/', 1)[0]}/"
        for manifest in bucket.list_blobs(prefix=folder, timeout=30, retry=RETRY):
            held = manifest.name.split('/', 2)[2]
            if '/' not in manifest.name.removeprefix(folder):
                _copy(uid, bucket, manifest.name, int(manifest.generation), private, f'{aside}/audio-outbox/{held}')
    _copy(uid, bucket, path, generation, private, f'{aside}/{prefix}/{name}')


def _copy(uid: str, bucket: Any, path: str, generation: int, target: Any, name: str) -> None:
    """A server-side copy of exactly the listed version. It never replaces what is already there."""
    blob = bucket.blob(path)

    def copy() -> None:
        # Checked before every try: the account's deletion can start during the wait.
        with storage.owner_storage_write_gate(uid, target):
            bucket.copy_blob(
                blob,
                target,
                name,
                if_generation_match=0,
                if_source_generation_match=generation,
                timeout=30,
                retry=None,
            )

    try:
        RETRY(copy)()
    except PreconditionFailed:  # Also after a copy whose reply was lost.
        blob.reload(if_generation_match=generation, timeout=10, retry=RETRY)
        there = target.get_blob(name, timeout=10, retry=RETRY)
        if there is None or (there.size, getattr(there, 'crc32c', None)) != (blob.size, getattr(blob, 'crc32c', None)):
            raise
