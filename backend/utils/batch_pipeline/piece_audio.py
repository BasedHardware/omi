"""Store one transcribed Go Batch piece as a playback chunk: create-only, and never judged by its name alone."""

import functools
import hashlib
import io
from typing import Any, Callable

from google.api_core.exceptions import NotFound, PreconditionFailed
from pydub import AudioSegment

from database.audio_timeline import parse_span_blob_metadata
from utils import encryption
from utils.other import storage
from utils.sync.merge_audio import pcm16_16k_slice

TOLERANCE = 0.001
# Encoding is the largest part of a save's CPU. Effort 5 takes about half the CPU of libopus's own 9, at the same size
# and nearly the same sound.
OPUS_COMPLEXITY = 5
# Two connections can record different sound from the same millisecond, and a name is that millisecond. The second one
# goes a millisecond further on, at most this many times.
BESIDE = 5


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


def compare(blob, timestamp: float, samples: int, pcm: bytes | None = None) -> str | int | None:
    """A match, a conflict, the number of samples to skip, or None for a free name.

    Audio is skipped only when its hash is the stored object's. A stored object that is longer, or has
    no hash of its samples, proves nothing. A dry run has no audio and estimates from start and length.
    """
    try:
        blob.reload(timeout=10, retry=None)
    except NotFound:
        return None
    stored = blob.metadata or {}
    span = parse_span_blob_metadata(stored)
    if not span or span['sample_rate'] != 16000:
        return 'conflict'
    delta, held = abs(span['start'] - timestamp), span['samples']
    if pcm is None:
        return 'present' if delta <= TOLERANCE and abs(held - samples) <= 1600 else 'conflict'
    if held < samples:
        # A name is rounded to a millisecond, so audio on another clock can share it.
        same = delta < 0.5 / 16000 and stored.get('pcm_sha256') == hashlib.sha256(pcm[: 2 * held]).hexdigest()
        return held if same else 'conflict'
    if delta > TOLERANCE or held != samples:
        return 'conflict'
    if known := stored.get('pcm_sha256'):
        return 'present' if known == hashlib.sha256(pcm).hexdigest() else 'conflict'
    # Live capture and older saves kept only the hash of their own encoding, made at libopus's default effort.
    known = stored.get('sha256')
    return 'present' if known and known == hashlib.sha256(storage.encode_pcm_to_opus(pcm)).hexdigest() else 'conflict'


def names(uid: str, conversation_id: str, timestamp: float, level: str) -> tuple[str, str]:
    """The name a piece is written under, and the one it has if the owner's protection level changed since."""
    base = f'chunks/{uid}/{conversation_id}/{timestamp:.3f}.opus'
    return (f'{base}.enc', base) if level == 'enhanced' else (base, f'{base}.enc')


def store(
    uid: str,
    conversation_id: str,
    timestamp: float,
    pcm: bytes,
    level: str,
    on_created: Callable[[Any], None],
    most_beside: int = BESIDE,
    *,
    on_match: Callable[[Any, bytes, int, int, int | None], bool] | None = None,
    check_upload: bool = False,
    before_write: Callable[[], None] | None = None,
) -> str:
    """``stored``, ``present`` or ``conflict``. An existing object is never overwritten, patched or deleted.

    ``on_created`` gets the object this call wrote, with its generation, and never one that was already there.
    Outside the write fence, ``on_match`` gets the created or matching generation, our encoding,
    skipped samples, collision shift in ms and the matched prefix length (None for the rest).
    A refused prefix stops the save before it can write a suffix.
    """
    bucket = storage.get_private_cloud_sync_bucket()
    offset = beside = 0
    encode = functools.lru_cache(maxsize=1)(
        lambda skipped: storage.encode_pcm_to_opus(pcm[2 * skipped :], complexity=OPUS_COMPLEXITY)
    )
    while True:
        at = timestamp + offset / 16000 + beside / 1000
        result, blob = _store_at(
            bucket,
            uid,
            conversation_id,
            at,
            pcm[2 * offset :],
            encode(offset),
            level,
            on_created,
            before_write,
            check_upload,
        )
        if on_match is not None:
            # A damaged span on our sampled upload is a failed check, not a name collision.
            # Otherwise a retry can write beside the bad file and list both.
            if (
                result == 'conflict'
                and 'saver_check_start' in (blob.metadata or {})
                and abs(float(blob.metadata['saver_check_start']) - at) <= TOLERANCE
                and blob.metadata.get('pcm_sha256') == hashlib.sha256(pcm[2 * offset :]).hexdigest()
            ):
                on_match(blob, encode(offset), offset, beside, None)
                return 'conflict'
            if isinstance(result, int) and not on_match(blob, encode(offset), offset, beside, result):
                return 'conflict'
        if isinstance(result, int):
            offset += result
            if f'{timestamp + offset / 16000 + beside / 1000:.3f}' != f'{at:.3f}':
                continue
            result = 'conflict'  # Under a millisecond further on is the same name: the object would prove itself twice.
        if result in ('stored', 'present') and on_match is not None:
            on_match(blob, encode(offset), offset, beside, None)
        if result != 'conflict' or beside == most_beside:
            return result
        beside += 1


def would_store(bucket, uid: str, conversation_id: str, timestamp: float, samples: int, level: str) -> str:
    """What ``store`` would answer, estimated from start and length, without reading audio."""
    for beside in range(BESIDE + 1):
        at = timestamp + beside / 1000
        found = [compare(bucket.blob(name), at, samples) for name in names(uid, conversation_id, at, level)]
        if (result := next((f for f in found if f), 'stored')) != 'conflict':
            return str(result)
    return 'conflict'


def _store_at(
    bucket,
    uid: str,
    conversation_id: str,
    timestamp: float,
    pcm: bytes,
    opus: bytes,
    level: str,
    on_created: Callable[[Any], None],
    before_write: Callable[[], None] | None,
    check_upload: bool,
) -> tuple[str | int, Any]:
    samples = len(pcm) // 2
    name, other = names(uid, conversation_id, timestamp, level)
    alternate = bucket.blob(other)
    if (found := compare(alternate, timestamp, samples, pcm)) is not None:
        return found, alternate
    blob = bucket.blob(name)
    blob.metadata = {
        **storage.span_blob_metadata({'start': timestamp, 'samples': samples, 'sample_rate': 16000}),
        # Atomic with creation: even an interrupted upload or a failed cleanup leaves the check due on retry.
        **({'saver_check_start': repr(timestamp)} if check_upload else {}),
        'canonical': 'false',
        'codec': 'opus',
        'rendition': 'sync-pcm-reencode',
        'sha256': hashlib.sha256(opus).hexdigest(),
        'pcm_sha256': hashlib.sha256(pcm).hexdigest(),
    }
    payload = encryption.encrypt_audio_chunk(opus, uid) if level == 'enhanced' else opus
    if before_write is not None:
        before_write()
    with storage.owner_storage_write_gate(uid, bucket):
        try:
            blob.upload_from_string(payload, content_type='application/octet-stream', if_generation_match=0)
            on_created(blob)
            return 'stored', blob
        except PreconditionFailed:
            pass
    # Refused because the name exists: that alone never counts as saved. One that vanished since is retried.
    blob = bucket.blob(name)
    found = compare(blob, timestamp, samples, pcm)
    if found is None:
        raise ConnectionError('stored piece vanished during its write')
    return found, blob
