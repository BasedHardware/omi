"""Store one transcribed Go Batch piece as a playback chunk: create-only, and never judged by its name alone."""

import hashlib
import io
from typing import Any, Callable

from google.api_core.exceptions import NotFound, PreconditionFailed
from pydub import AudioSegment

from utils import encryption
from utils.other import storage
from utils.sync.merge_audio import pcm16_16k_slice

TOLERANCE = 0.001


def retained_segments(row: dict, segments: list[dict], start: float, end: float, unit: str) -> list[dict]:
    """The piece's segments still in the stored transcript, on the piece's own clock."""
    origin = row['started_at'].timestamp()
    retained = []
    for segment in segments:
        stamp = origin + segment['start']
        if segment['unit'] != unit:
            continue
        # A merge adds and removes the clock offset in floats: allow a millisecond at both ends.
        if str(segment.get('speaker_id_scope') or '').startswith('final:batch:') and not (
            start - TOLERANCE <= stamp < end + TOLERANCE
        ):
            continue
        retained.append(
            {
                'start': max(stamp - start, 0.0),
                'end': origin + segment['end'] - start,
                'split_piece': segment['split_piece'],
            }
        )
    return retained


def slices(wav: bytes, start: float, parts: list[tuple[float, float]] | None) -> list[tuple[float, bytes]]:
    """``(timestamp, PCM16)`` of the whole piece, or of the given parts on the piece's clock."""
    sound = AudioSegment.from_wav(io.BytesIO(wav)).set_frame_rate(16000).set_channels(1).set_sample_width(2)
    pcm = sound.raw_data
    if parts is None:
        return [(start, pcm)] if pcm else []
    return [(start + a, cut) for a, b in parts if (cut := pcm16_16k_slice(pcm, a, b))]


def compare(bucket, name: str, timestamp: float, samples: int, digests: set[str] | None) -> str | None:
    """None when no object has this name, else ``present`` or ``conflict``, from its stored metadata alone.

    Only the same start, length and content is ``present``. An object without the length or a digest proves
    nothing, so it is a conflict. ``digests`` None (a dry run) compares start and length only.
    """
    blob = bucket.blob(name)
    try:
        blob.reload(timeout=10, retry=None)
    except NotFound:
        return None
    stored = blob.metadata or {}
    try:
        same = abs(float(stored['v2_start']) - timestamp) <= TOLERANCE and (
            abs(int(stored['v2_samples']) - samples) <= (0 if digests is not None else 1600)
            and int(stored['v2_sample_rate']) == 16000
        )
    except (KeyError, TypeError, ValueError):
        return 'conflict'
    known = {stored.get('pcm_sha256'), stored.get('sha256')} - {None}
    return 'present' if same and (digests is None or known & digests) else 'conflict'


def names(uid: str, conversation_id: str, timestamp: float, level: str) -> tuple[str, str]:
    """The name a piece is written under, and the one it has if the owner's protection level changed since."""
    base = f'chunks/{uid}/{conversation_id}/{timestamp:.3f}.opus'
    return (f'{base}.enc', base) if level == 'enhanced' else (base, f'{base}.enc')


def store(
    uid: str, conversation_id: str, timestamp: float, pcm: bytes, level: str, on_created: Callable[[Any], None]
) -> str:
    """``stored``, ``present`` or ``conflict``. An existing object is never overwritten, patched or deleted.

    ``on_created`` gets the object this call wrote, with its generation, and never one that was already there.
    """
    bucket = storage.get_private_cloud_sync_bucket()
    opus = storage.encode_pcm_to_opus(pcm)
    digests = {hashlib.sha256(pcm).hexdigest(), hashlib.sha256(opus).hexdigest()}
    samples = len(pcm) // 2
    name, other = names(uid, conversation_id, timestamp, level)
    if (found := compare(bucket, other, timestamp, samples, digests)) is not None:
        return found
    blob = bucket.blob(name)
    blob.metadata = {
        **storage.span_blob_metadata({'start': timestamp, 'samples': samples, 'sample_rate': 16000}),
        'canonical': 'false',
        'codec': 'opus',
        'rendition': 'sync-pcm-reencode',
        'sha256': hashlib.sha256(opus).hexdigest(),
        'pcm_sha256': hashlib.sha256(pcm).hexdigest(),
    }
    payload = encryption.encrypt_audio_chunk(opus, uid) if level == 'enhanced' else opus
    with storage.owner_storage_write_gate(uid, bucket):
        try:
            blob.upload_from_string(payload, content_type='application/octet-stream', if_generation_match=0)
            on_created(blob)
            return 'stored'
        except PreconditionFailed:
            pass
    # Refused because the name exists: that alone never counts as saved. One that vanished since is retried.
    found = compare(bucket, name, timestamp, samples, digests)
    if found is None:
        raise ConnectionError('stored piece vanished during its write')
    return found
