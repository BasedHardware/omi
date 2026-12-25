"""A merge deletes its sources, so stored audio its listing skipped must exist in another copy first."""

import hashlib
import logging
from collections.abc import Callable
from typing import Any

from database.audio_timeline import COVERAGE_TOLERANCE_SECONDS, chunk_span, get_extension_for_path, span_valid
from utils import encryption
from utils.other.raw_audio_read import uncovered_raw_packs

logger = logging.getLogger(__name__)

# Two copies of one recording can start and end a few samples apart. Only that much of a skipped
# object's edges may stay uncovered, and never more than a tenth of it, so a tiny object still
# needs a real copy.
EDGE_TOLERANCE_SECONDS = 0.1
EDGE_TOLERANCE_SHARE = 0.1


class SkippedAudioNotCovered(RuntimeError):
    """The merge would delete the only copy of some stored audio. Another attempt can't change that."""


def stored_chunk_pcm(bucket: Any, uid: str, chunk: dict[str, Any]) -> bytes | None:
    """The PCM stored in exactly the listed object, or None when its bytes hold none.

    The ordinary chunk reader may answer from the raw file, which is what needs proof here. A failed
    download raises, so a timeout is never taken for missing audio.
    """
    extension = get_extension_for_path(chunk['path'])
    if 'opus' in extension:
        return None  # Lossy, so it can't match a digest.
    pinned = {'if_generation_match': int(chunk['generation'])} if chunk.get('generation') else {}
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


def unreadable_reasons(chunks: list[dict[str, Any]], skipped: list[dict[str, Any]]) -> set[str]:
    """Why stored audio was left out of a listing that covers its time with nothing else. Metadata only."""
    found = set()
    for item in skipped:
        bounds = _bounds(item)
        # As below: an estimated clock proves no overlap, and neither do missing or impossible times.
        if bounds and span_valid(*bounds) and item['reason'] != 'arrival_clock' and not _uncovered(*bounds, chunks)[1]:
            continue
        found.add(item['reason'])
    return found


def _held_in_projections(
    packs: list[dict[str, Any]], chunks: list[dict[str, Any]], read_chunk: Callable[[dict[str, Any]], bytes | None]
) -> set[int]:
    """Ids of the packs whose exact PCM is inside a chunk that has no recorded length.

    Sessions without a capture clock store each window twice: a pack on an estimated clock, which no
    listing can place, and its PCM joined in order into one chunk. The pack's own digest is the only
    proof; the start time just picks which chunk to read.
    """
    windows = []
    for item in packs:
        bounds = _bounds(item)
        try:
            size = round((bounds[1] - bounds[0]) * int(item['sample_rate'])) * 2 if bounds else 0
        except (KeyError, OverflowError, TypeError, ValueError):
            continue
        if bounds and size > 0 and item.get('pcm_sha256'):
            windows.append((bounds[0], size, item['pcm_sha256'], id(item)))
    windows.sort(key=lambda window: window[0])
    held: set[int] = set()
    for chunk in chunks:
        # Chunk names round the first window's start to a millisecond.
        first = next((i for i, w in enumerate(windows) if abs(w[0] - chunk['timestamp']) <= 0.001), None)
        pcm = read_chunk(chunk) if first is not None else None
        if not pcm:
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
) -> None:
    """Raise unless the ``(chunks, skipped)`` of every source shows each skipped object is covered.

    A chunk without a recorded length proves nothing by its time, only by holding the same PCM. The
    same goes for any chunk beside a skipped object on an estimated clock. A skipped object without
    valid times proves nothing either. Coverage never comes from another source: two devices
    recording at once hold different audio. Every attempt that met a skip logs one line without ids;
    ``attempt=1`` (0 for a merge without a job) counts merges rather than retries.
    """
    skipped_seconds = uncovered = 0.0
    unmeasured = 0
    reasons: list[str] = []
    stop = False
    for chunks, skipped in listings:
        measured = [chunk for chunk in chunks if chunk_span(chunk)]
        unplaced: list[tuple[dict, float]] = []
        for item in skipped:
            bounds = _bounds(item)
            reasons.append(item['reason'])
            if bounds is None or not span_valid(*bounds):
                unmeasured += 1
                stop = True
                continue
            # An estimated clock says nothing about when its audio was recorded, so time never covers it.
            missing, lost = _uncovered(*bounds, [] if item['reason'] == 'arrival_clock' else measured)
            skipped_seconds += bounds[1] - bounds[0]
            if lost:
                unplaced.append((item, missing))
            else:
                uncovered += missing
        if unplaced:
            unlengthed = [chunk for chunk in chunks if not chunk_span(chunk)]
            held = _held_in_projections([item for item, _ in unplaced], unlengthed, read_chunk)
            left = [missing for item, missing in unplaced if id(item) not in held]
            uncovered += sum(left)
            stop = stop or bool(left)
    if not reasons:
        return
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
