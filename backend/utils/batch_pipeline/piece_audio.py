"""Store one transcribed Go Batch piece as a playback chunk: create-only, and never judged by its name alone."""

import functools
import hashlib
import io
from typing import Any, Callable

from google.api_core.exceptions import NotFound, PreconditionFailed
from pydub import AudioSegment

from database.audio_timeline import parse_span_blob_metadata
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.conversation_disclosure import disclose
from models.pre_pairing_quarantine import utc_datetime
from utils import encryption
from utils.other import storage
from utils.sync.merge_audio import pcm16_16k_slice

TOLERANCE = 0.001
RATE = 16000
# Encoding is the largest part of a save's CPU. Effort 5 takes about half the CPU of libopus's own 9, at the same size
# and nearly the same sound.
OPUS_COMPLEXITY = 5
# Two connections can record different sound from the same millisecond, and a name is that millisecond. The second one
# goes a millisecond further on, at most this many times.
BESIDE = 5


def undeleted(uid: str, row: dict, segments: list[dict], *, capture: bool = False) -> list[dict]:
    """The lines without those of cards the owner deleted: they stay in the recording, but no reader shows them.

    ``capture`` also takes a recording whose cards are still being built. Raises while a deletion is under way.
    """
    # A word at a single instant holds no sound, and ``disclose`` would call its whole transcript incomplete for ever.
    numbered = [{**line, 'id': number} for number, line in enumerate(segments) if line['end'] > line['start']]
    shown = disclose(uid, {**row, 'transcript_segments': numbered}, capture=capture)
    if shown.incomplete:
        raise BatchPrivacyBlocked('conversation_deleted')  # Look again later.
    return [segments[line['id']] for line in (shown.row or {}).get('transcript_segments', ())]


def deleted_times(row: dict, segments: list[dict], shown: list[dict]) -> list[tuple[float, float]]:
    """When the recording holds what its owner deleted: the deleted cards' time, and hidden lines that lie outside it."""
    times = []
    for span in row.get('deleted_spans') or []:
        first, last = utc_datetime(span['start']), utc_datetime(span['end'])
        if first is None or last is None:
            raise BatchPrivacyBlocked('conversation_deleted')
        times.append((first.timestamp(), last.timestamp()))
    origin, kept, cards = row['started_at'].timestamp(), {id(line) for line in shown}, list(times)
    for line in segments:
        first, last = origin + line['start'], origin + line['end']
        # A line that crosses the edge of a deleted card is hidden whole, but only the card's side of its sound is.
        if last > first and id(line) not in kept and not any(first < b and last > a for a, b in cards):
            times.append((first, last))
    return times


def without(parts: list[tuple[float, float]], times: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """The parts less these times, to the nearest sample."""
    for first, last in times:
        after = last + 0.5 / RATE
        parts = [
            (a, b)
            for start, end in parts
            for a, b in ((start, min(end, first)), (max(start, after) if end > last else end, end))
            if b - a > TOLERANCE
        ]
    return parts


def divided(
    parts: list[tuple[float, float]], places: list[tuple[float, float]]
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """What of the parts lies in these places, and the rest."""
    outside = without(parts, places)
    return without(parts, outside), outside


def reaches(place: tuple[float, float], times: list[tuple[float, float]]) -> bool:
    """Whether it holds any of these times. The sample at an edge is rounded to one side, so it says nothing."""
    return any(place[0] < last - 1 / RATE and place[1] > first + 1 / RATE for first, last in times)


def covered(start: float, length: float, times: list[tuple[float, float]], slack: float) -> bool:
    """Whether this sound is from these times, but for ``slack`` seconds of it and always less than half."""
    # Counted to the end: ``without`` drops what is under a millisecond, and an object can be that short.
    at, rest = start, length
    for first, last in sorted(times):
        inside = min(last, start + length) - max(first, at)
        if inside > 0:
            at, rest = max(first, at) + inside, rest - inside
    return rest <= slack and rest < length / 2


def lies_in(blob: Any, times: list[tuple[float, float]]) -> bool:
    """Whether all of the object's sound is from these times. ``store`` may have moved it some milliseconds on, which
    tells nothing about an object that is hardly longer than that: most of it has to lie there too."""
    span = parse_span_blob_metadata(blob.metadata)
    if span is None:
        return False
    return covered(span['start'], span['samples'] / span['sample_rate'], times, BESIDE / 1000 + TOLERANCE)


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


def samples_of(wav: bytes) -> bytes:
    """The piece's sound as 16 kHz mono PCM16, what is hashed and stored."""
    return AudioSegment.from_wav(io.BytesIO(wav)).set_frame_rate(RATE).set_channels(1).set_sample_width(2).raw_data


def slices(pcm: bytes, start: float, parts: list[tuple[float, float]] | None) -> list[tuple[float, bytes]]:
    """``(timestamp, PCM16)`` of the whole piece, or of the given parts on the piece's clock."""
    if parts is None:
        return [(start, pcm)] if pcm else []
    return [(start + a, cut) for a, b in parts if (cut := pcm16_16k_slice(pcm, a, b))]


def saved_near(uid: str, conversation_id: str, start: float, end: float) -> list[Any]:
    """The objects of saves in this time, each with its generation. One can be of another device's piece."""
    folder = f'chunks/{uid}/{conversation_id}/'
    around = {'start_offset': f'{folder}{start - 1:.3f}', 'end_offset': f'{folder}{end + 1:.3f}'}
    found = storage.get_private_cloud_sync_bucket().list_blobs(prefix=folder, timeout=10, retry=None, **around)
    # Only a save writes both marks.
    marks = lambda stored: stored.get('rendition') == 'sync-pcm-reencode' and stored.get('pcm_sha256')
    return [blob for blob in found if marks(blob.metadata or {})]


def written_by(uid: str, conversation_id: str, job: str) -> list[Any]:
    """The objects that the save with this obligation wrote as new sound, each with its generation."""
    found = storage.get_private_cloud_sync_bucket().list_blobs(prefix=f'chunks/{uid}/{conversation_id}/', timeout=10)
    return [blob for blob in found if (blob.metadata or {}).get('save') == job]


def span_of(blob: Any, start: float) -> tuple[float, float] | None:
    """When the object's sound is, counted from ``start``, or None when it does not say."""
    span = parse_span_blob_metadata(blob.metadata)
    if span is None:
        return None
    first = span['start'] - start
    return first, first + span['samples'] / span['sample_rate']


def near(blob: Any, start: float, end: float) -> bool:
    """Whether ``saved_near`` lists it for this time."""
    return f'{start - 1:.3f}' <= blob.name.rpartition('/')[2] < f'{end + 1:.3f}'


def place_in(blob: Any, pcm: bytes, start: float) -> tuple[float, float] | None:
    """Where in this piece the object's sound is, or None when it is no part of it. Its hash decides, not its name."""
    span = parse_span_blob_metadata(blob.metadata)
    if span is None or span['sample_rate'] != RATE:
        return None
    first, samples = round((span['start'] - start) * RATE), span['samples']
    # ``store`` may have moved the name some milliseconds on, and the clock rounds to a sample.
    for at in (first - beside * RATE // 1000 + off for beside in range(BESIDE + 1) for off in (0, -1, 1)):
        sound = pcm[2 * at : 2 * (at + samples)] if at >= 0 else b''
        if len(sound) == 2 * samples and hashlib.sha256(sound).hexdigest() == blob.metadata['pcm_sha256']:
            return at / RATE, (at + samples) / RATE
    return None


def compare(
    bucket,
    name: str,
    timestamp: float,
    samples: int,
    pcm: bytes | None = None,
    on_found: Callable[[Any], None] | None = None,
) -> str | int | None:
    """A match, a conflict, the number of samples to skip, or None for a free name.

    Audio is skipped only when its hash is the stored object's. A stored object that is longer, or has
    no hash of its samples, proves nothing. A dry run has no audio and estimates from start and length.
    ``on_found`` gets a stored object that holds all or the start of this sound.
    """
    answer, blob = _compared(bucket, name, timestamp, samples, pcm)
    if on_found is not None and answer not in (None, 'conflict'):
        on_found(blob)
    return answer


def _compared(bucket, name: str, timestamp: float, samples: int, pcm: bytes | None) -> tuple[str | int | None, Any]:
    blob = bucket.blob(name)
    try:
        blob.reload(timeout=10, retry=None)
    except NotFound:
        return None, blob
    stored = blob.metadata or {}
    span = parse_span_blob_metadata(stored)
    if not span or span['sample_rate'] != 16000:
        return 'conflict', blob
    delta, held = abs(span['start'] - timestamp), span['samples']
    if pcm is None:
        return ('present' if delta <= TOLERANCE and abs(held - samples) <= 1600 else 'conflict'), blob
    if held < samples:
        # A name is rounded to a millisecond, so audio on another clock can share it.
        same = delta < 0.5 / 16000 and stored.get('pcm_sha256') == hashlib.sha256(pcm[: 2 * held]).hexdigest()
        return (held if same else 'conflict'), blob
    if delta > TOLERANCE or held != samples:
        return 'conflict', blob
    if known := stored.get('pcm_sha256'):
        return ('present' if known == hashlib.sha256(pcm).hexdigest() else 'conflict'), blob
    # Live capture and older saves kept only the hash of their own encoding, made at libopus's default effort.
    known = stored.get('sha256')
    return (
        'present' if known and known == hashlib.sha256(storage.encode_pcm_to_opus(pcm)).hexdigest() else 'conflict'
    ), blob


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
    marks: dict[str, str] | None = None,
    on_found: Callable[[Any], None] | None = None,
) -> str:
    """``stored``, ``present`` or ``conflict``. An existing object is never overwritten, patched or deleted.

    ``on_created`` gets the object this call wrote, with its generation, and never one that was already there.
    ``marks`` are stored on it, for ``written_by``. ``on_found`` gets each stored object that this call leaves sound to.
    """
    bucket = storage.get_private_cloud_sync_bucket()
    offset = beside = 0
    encode = functools.lru_cache(maxsize=1)(
        lambda skipped: storage.encode_pcm_to_opus(pcm[2 * skipped :], complexity=OPUS_COMPLEXITY)
    )
    while True:
        at = timestamp + offset / 16000 + beside / 1000
        result = _store_at(
            bucket, uid, conversation_id, at, pcm[2 * offset :], encode(offset), level, on_created, marks, on_found
        )
        if isinstance(result, int):
            offset += result
            if f'{timestamp + offset / 16000 + beside / 1000:.3f}' != f'{at:.3f}':
                continue
            result = 'conflict'  # Under a millisecond further on is the same name: the object would prove itself twice.
        if result != 'conflict' or beside == most_beside:
            return result
        beside += 1


def would_store(bucket, uid: str, conversation_id: str, timestamp: float, samples: int, level: str) -> str:
    """What ``store`` would answer, estimated from start and length, without reading audio."""
    for beside in range(BESIDE + 1):
        at = timestamp + beside / 1000
        found = [compare(bucket, name, at, samples) for name in names(uid, conversation_id, at, level)]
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
    marks: dict[str, str] | None,
    on_found: Callable[[Any], None] | None,
) -> str | int:
    samples = len(pcm) // 2
    name, other = names(uid, conversation_id, timestamp, level)
    if (found := compare(bucket, other, timestamp, samples, pcm, on_found)) is not None:
        return found
    blob = bucket.blob(name)
    blob.metadata = {
        **storage.span_blob_metadata({'start': timestamp, 'samples': samples, 'sample_rate': 16000}),
        'canonical': 'false',
        'codec': 'opus',
        'rendition': 'sync-pcm-reencode',
        'sha256': hashlib.sha256(opus).hexdigest(),
        'pcm_sha256': hashlib.sha256(pcm).hexdigest(),
        **(marks or {}),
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
    found = compare(bucket, name, timestamp, samples, pcm, on_found)
    if found is None:
        raise ConnectionError('stored piece vanished during its write')
    return found
