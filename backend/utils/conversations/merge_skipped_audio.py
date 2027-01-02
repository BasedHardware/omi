"""A merge deletes its sources, so stored audio its listing skipped must exist in another copy first."""

import hashlib
import logging
from collections.abc import Callable, Iterator
from enum import StrEnum
from itertools import groupby
from typing import Any, NamedTuple

from google.api_core.exceptions import NotFound
from prometheus_client import Counter

from config import audio_archive
from database.audio_timeline import COVERAGE_TOLERANCE_SECONDS, chunk_span, get_extension_for_path, span_valid
from utils import encryption
from utils.observability.reasons import ReasonFamily, reason_label
from utils.other.raw_audio_read import COVERED_BY_TIME, read_pack, uncovered_raw_packs
from utils.pusher_audio_window import AUDIO_TIMELINE_CONTINUITY_TOLERANCE

logger = logging.getLogger(__name__)

# Two copies of one recording can start and end a few samples apart. Only that much of a skipped
# object's edges may stay uncovered, and never more than a tenth of it, so a tiny object still
# needs a real copy.
EDGE_TOLERANCE_SECONDS = 0.1
EDGE_TOLERANCE_SHARE = 0.1


class MergeAudioOutcome(StrEnum):
    """What a merge did with stored audio that isn't in its sources' playback list, once per attempt."""

    UNKNOWN = 'unknown'
    HIDDEN = 'hidden'  # Time alone cannot prove identity. Ends as proven, carried or stopped.
    PROVEN = 'proven'  # Another copy holds the same bytes.
    CARRIED = 'carried'
    STOPPED = 'stopped'


AUDIO_OBJECTS = Counter('omi_conversation_merge_unlisted_audio_total', 'Unlisted audio a merge handled', ['outcome'])
AUDIO_SECONDS = Counter(
    'omi_conversation_merge_unlisted_audio_seconds_total', 'Seconds of unlisted audio a merge handled', ['outcome']
)


def count_audio(outcome: MergeAudioOutcome, objects: int, seconds: float) -> None:
    for counter, amount in ((AUDIO_OBJECTS, objects), (AUDIO_SECONDS, max(0.0, seconds))):
        counter.labels(outcome=reason_label(ReasonFamily.WORK_OUTCOME, outcome, MergeAudioOutcome)).inc(amount)


def stored_seconds(item: dict[str, Any]) -> float:
    if 'seconds' in item:
        return item['seconds']
    bounds = _bounds(item)
    return bounds[1] - bounds[0] if bounds and span_valid(*bounds) else 0.0


class SkippedAudioNotCovered(RuntimeError):
    """The merge would delete the only copy of some stored audio. Another attempt can't change that."""


def stored_chunk_pcm(bucket: Any, uid: str, chunk: dict[str, Any]) -> bytes | None:
    """The PCM stored in exactly the listed object, or None when its bytes hold none.

    The ordinary chunk reader may answer from the raw file, which is what needs proof here. A failed
    download raises, so a timeout is never taken for missing audio.
    """
    pinned = {'if_generation_match': int(chunk['generation'])} if chunk.get('generation') else {}
    if chunk['path'].startswith(f'raw-live/{uid}/'):
        if not pinned or not audio_archive.admitted(uid, 'READ'):
            return None
        try:
            return read_pack(bucket, chunk['path'], uid, pinned, sample_rate=int(chunk['capture_rate']))
        except (KeyError, TypeError, ValueError):
            return None
    extension = get_extension_for_path(chunk['path'])
    if 'opus' in extension:
        return None  # Lossy, so it can't match a digest.
    data = bucket.blob(chunk['path']).download_as_bytes(**pinned)
    if not extension.endswith('enc'):
        return data
    try:
        return encryption.decrypt_audio_file(data, uid)
    except Exception as error:
        logger.warning(
            'event=conversation_merge_chunk_read outcome=undecodable exception_type=%s', type(error).__name__
        )
        return None


def _bounds(item: dict[str, Any]) -> tuple[float, float] | None:
    try:
        return float(item['start']), float(item['end'])
    except (KeyError, TypeError, ValueError):
        return None


def _uncovered(start: float, end: float, chunks: list[dict[str, Any]]) -> tuple[float, bool]:
    """Seconds no chunk covers, and whether that is more than a clock edge."""
    # At least one: a single sample captured at a higher rate would otherwise round to nothing missing.
    span = {'start': start, 'samples': max(1, round((end - start) * 16000)), 'sample_rate': 16000}
    left = uncovered_raw_packs([{'timestamp': start, 'raw_end': end, 'span': span}], chunks)
    seconds = sum(item['span']['samples'] for item in left) / 16000
    hole = any(
        item['timestamp'] > start + COVERAGE_TOLERANCE_SECONDS
        and item['raw_end'] < end - COVERAGE_TOLERANCE_SECONDS
        and item['span']['samples'] / 16000 > COVERAGE_TOLERANCE_SECONDS
        for item in left
    )
    return seconds, hole or seconds > min(EDGE_TOLERANCE_SECONDS, EDGE_TOLERANCE_SHARE * (end - start))


def _identity(pack: dict[str, Any]) -> tuple[Any, ...]:
    return pack.get('bucket'), pack['path'], pack['generation']


def _diagnostic_coverage(item: dict[str, Any], chunks: list[dict]) -> tuple[float, float]:
    """Return audio seconds and missing seconds. Never let an invalid table fall back to its wall span."""
    overlaps: list[str] = []
    frames, rate = item['read_frames'](overlaps=overlaps)
    if rate != int(item['sample_rate']) or 'audio' in overlaps:
        raise ValueError('invalid diagnostic capture')
    if item['reason'] == 'bounds':
        if len(frames) == 1 and frames[0]['samples'] == 0 and _bounds(item) == (frames[0]['start'], frames[0]['start']):
            return 0.0, 0.0
        raise ValueError('invalid diagnostic capture bounds')
    if 'empty' not in overlaps:
        raise ValueError('no diagnostic overlap')

    audio = []
    previous_end = None
    total = 0
    for frame in frames:
        start, samples = frame['start'], frame['samples']
        if not samples:
            continue
        # validate_frames compares neighbours. An empty row can hide an overlap between two audio frames.
        if previous_end is not None and start - previous_end < -AUDIO_TIMELINE_CONTINUITY_TOLERANCE:
            raise ValueError('capture frames overlap')
        end = start + samples / rate
        previous_end = end if previous_end is None else max(previous_end, end)
        total += samples
        span = {'start': start, 'samples': max(1, round(samples * 16000 / rate)), 'sample_rate': 16000}
        audio.append({'timestamp': start, 'raw_end': end, 'span': span})
    missing = uncovered_raw_packs(audio, chunks)
    return total / rate, sum(part['span']['samples'] for part in missing) / 16000


class _CaptureRun(NamedTuple):
    keys: tuple[int, ...]
    samples: memoryview
    rate: int
    streaming_digest: str | None = None


def _capture_runs(packs, read_chunk) -> Iterator[_CaptureRun]:
    """Decode one immutable pack at a time. Frame offsets count samples, excluding clock gaps."""

    ordered = sorted((p for p in packs if 'run' in p), key=lambda p: p['start'])
    for _, group in groupby(ordered, lambda item: _identity(item['run'])):
        items = list(group)
        first = items[0]['run']
        pcm = read_chunk(first)
        digest = first.get('pcm_sha256')
        if not pcm or not digest:
            return
        rate = int(first['capture_rate'])
        if rate <= 0:
            return
        streaming = hashlib.sha256(pcm).hexdigest() != digest
        if streaming and first.get('capture_codec') != 'opus':
            return
        cursor = 0
        for item in items:
            run = item['run']
            if run.get('raw_capture_rate', rate) != rate:
                return
            start = run.get('raw_capture_offset_samples', 0) * 2
            size = run.get('raw_capture_samples', round((item['end'] - item['start']) * rate)) * 2
            # Playback tolerates a sample of rounding. Deleting the source requires every sample.
            expected = item['frame_samples'] * 2 if item['frame_samples'] is not None else size
            if len(pcm) != expected or size <= 0 or start < 0 or start + size > len(pcm):
                return
            if streaming:
                # Listen hashes the continuous decoder output sent to Pusher. A fresh Opus
                # decoder lacks that history. Only the complete pack has a streaming digest.
                if start != cursor:
                    return
                cursor += size
            else:
                yield _CaptureRun((id(item),), memoryview(pcm)[start : start + size], rate)
        if streaming:
            if cursor != len(pcm):
                return
            yield _CaptureRun(tuple(map(id, items)), memoryview(pcm), rate, digest)


class _CaptureCoverage:
    """Match whole runs in order, consuming each projected sample at most once per source."""

    def __init__(self, packs, read_chunk):
        self.runs = _capture_runs(packs, read_chunk)
        self.pending = next(self.runs, None)
        self.tail = b''

    def consume(self, pcm, rate, held):
        if not pcm or len(pcm) % 2:
            self.tail = b''  # No match may bridge an unreadable chunk.
            return
        data = self.tail + pcm
        self.tail = b''
        offset = 0
        while self.pending:
            keys, run, capture_rate, digest = self.pending
            if str(16000 if rate is None else rate) != str(capture_rate):
                return
            if digest:
                # Hash once at the next unconsumed sample, even across chunk boundaries.
                # Never scan every possible offset or substitute a fresh decoder's audio.
                index = offset
                candidate = memoryview(data)[index : index + len(run)]
                if len(candidate) < len(run):
                    self.tail = data[index:]
                    return
                if hashlib.sha256(candidate).hexdigest() != digest:
                    self.pending = None
                    return
            else:
                index = offset if data.startswith(run, offset) else data.find(run, offset)
                while index >= 0 and index % 2:
                    index = data.find(run, index + 1)
                if index < 0:
                    # Only this suffix can start a match across the next chunk boundary.
                    self.tail = data[max(offset, len(data) - len(run) + 2) :]
                    return
            held.update(keys)
            offset = index + len(run)
            self.pending = next(self.runs, None)


def _held_in_projections(
    packs: list[dict[str, Any]], chunks: list[dict[str, Any]], read_chunk: Callable[[dict[str, Any]], bytes | None]
) -> set[int]:
    """Ids of packs and runs whose exact PCM is in this source's spanless chunks.

    Sessions without a capture clock store each window twice: a pack on an estimated clock, which no
    listing can place, and its PCM joined in order into one chunk. The pack's own digest is the only
    proof; the start time just picks which chunk to read. Capture-clock runs prove a separate
    copy against the same stream, independent of those estimated times.
    """
    windows = []
    for item in packs:
        if 'run' in item:
            continue
        bounds = _bounds(item)
        try:
            size = round((bounds[1] - bounds[0]) * int(item['sample_rate'])) * 2 if bounds else 0
        except (KeyError, OverflowError, TypeError, ValueError):
            continue
        if bounds and size > 0 and item.get('pcm_sha256'):
            windows.append((bounds[0], size, item['pcm_sha256'], id(item)))
    windows.sort(key=lambda window: window[0])
    held: set[int] = set()
    capture = _CaptureCoverage(packs, read_chunk)
    for chunk in sorted(chunks, key=lambda chunk: chunk['timestamp']):
        # Chunk names round the first window's start to a millisecond.
        first = next((i for i, w in enumerate(windows) if abs(w[0] - chunk['timestamp']) <= 0.001), None)
        pcm = read_chunk(chunk) if first is not None or capture.pending else None
        if capture.pending:
            capture.consume(pcm, chunk.get('record_sample_rate'), held)
        if not pcm or first is None:
            continue
        view, offset, digests = memoryview(pcm), 0, {}
        for _, size, digest, key in windows[first:]:
            if offset == len(pcm):
                break
            if offset + size > len(pcm):
                continue
            # Windows are mostly one size, so a mismatch costs one hash, not one per later window.
            if (offset, size) not in digests:
                digests[offset, size] = hashlib.sha256(view[offset : offset + size]).hexdigest()
            if digests[offset, size] == digest:
                held.add(key)
                offset += size
    return held


def require_skipped_audio_covered(
    listings: list[tuple[list[dict], list[dict]]],
    *,
    attempt: int,
    read_chunk: Callable[[dict[str, Any]], bytes | None],
) -> list[list[dict[str, Any]]]:
    """Raise unless the ``(chunks, skipped)`` of every source shows each skipped object is covered.

    A chunk without a recorded length proves nothing by its time, only by holding the same PCM. The
    same goes for any chunk beside a skipped object on an estimated clock. A skipped object without
    valid times proves nothing either. Coverage never comes from another source: two devices
    recording at once hold different audio. Every attempt that met a skip logs one line without ids;
    ``attempt=1`` (0 for a merge without a job) counts merges rather than retries.

    Returns, for every source, the stored audio that only its time covers. That is no proof of the same sound, so
    the merge must keep each of these (``carry_audio``). Readable raw packs among them are ordinary and not logged.
    """
    skipped_seconds = uncovered = 0.0
    unmeasured = 0
    reasons: list[str] = []
    stop = False
    carried: list[list[dict[str, Any]]] = []
    for chunks, skipped in listings:
        # Time is no proof of the same sound, so nothing is left behind on its strength.
        moved = {_identity(item['run']): item for item in skipped if item['reason'] == COVERED_BY_TIME}
        skipped = [item for item in skipped if item['reason'] != COVERED_BY_TIME]
        measured = [chunk for chunk in chunks if chunk_span(chunk)]
        unplaced: list[tuple[dict, float]] = []
        for item in skipped:
            bounds = _bounds(item)
            reasons.append(item['reason'])
            if 'read_frames' in item:
                try:
                    seconds, missing = _diagnostic_coverage(item, measured)
                except (KeyError, TypeError, ValueError, NotFound):
                    unmeasured += 1
                    stop = True
                    count_audio(MergeAudioOutcome.STOPPED, 1, 0)
                    continue
                skipped_seconds += seconds
                uncovered += missing
                if missing:
                    stop = True
                    count_audio(MergeAudioOutcome.STOPPED, 1, seconds)
                else:
                    moved[_identity(item)] = {**item, 'seconds': seconds}
                continue
            if bounds is None or not span_valid(*bounds):
                unmeasured += 1
                stop = True
                count_audio(MergeAudioOutcome.STOPPED, 1, 0)
                continue
            # An estimated clock says nothing about when its audio was recorded, so time never covers it.
            missing, lost = _uncovered(*bounds, [] if item['reason'] == 'arrival_clock' else measured)
            skipped_seconds += bounds[1] - bounds[0]
            if lost or ('run' in item and missing > 0):
                unplaced.append((item, missing))
            else:
                uncovered += missing
                moved.setdefault(_identity(item.get('run', item)), item)
        carried.append(list(moved.values()))
        count_audio(MergeAudioOutcome.HIDDEN, len(moved), sum(map(stored_seconds, moved.values())))
        if unplaced:
            unlengthed = [chunk for chunk in chunks if not chunk_span(chunk)]
            held = _held_in_projections([item for item, _ in unplaced], unlengthed, read_chunk)
            left = [missing for item, missing in unplaced if id(item) not in held]
            for item, _ in unplaced:
                proven = MergeAudioOutcome.PROVEN if id(item) in held else MergeAudioOutcome.STOPPED
                count_audio(proven, 1, stored_seconds(item))
            uncovered += sum(left)
            stop = stop or bool(left)
    if not reasons:
        return carried
    logger.warning(
        'event=conversation_merge_skipped_audio outcome=%s attempt=%d objects=%d seconds=%.1f '
        'uncovered_seconds=%.1f unmeasured=%d reasons=%s',
        'stopped' if stop else 'covered',
        attempt,
        len(reasons),
        skipped_seconds,
        uncovered,
        unmeasured,
        ','.join(sorted(set(reasons))),
    )
    if stop:
        raise SkippedAudioNotCovered('merge skipped stored audio that no other copy covers')
    return carried
