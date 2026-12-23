"""A merge deletes its sources, so stored audio its listing skipped must exist in another copy first."""

import logging
from typing import Any

from database.audio_timeline import chunk_span, span_valid
from utils.other.raw_audio_read import LEFT_OUT_FOR_UNMEASURED_CHUNK, uncovered_raw_packs

logger = logging.getLogger(__name__)

# Two copies of one recording can start and end a few samples apart. This is the total allowed
# for one skipped object, so many small holes still stop the merge.
EDGE_TOLERANCE_SECONDS = 0.1


class SkippedAudioNotCovered(RuntimeError):
    """The merge would delete the only copy of some stored audio."""


def _bounds(item: dict[str, Any]) -> tuple[float, float] | None:
    try:
        return float(item['start']), float(item['end'])
    except (KeyError, TypeError, ValueError):
        return None


def _uncovered_seconds(start: float, end: float, chunks: list[dict[str, Any]]) -> float:
    span = {'start': start, 'samples': round((end - start) * 16000), 'sample_rate': 16000}
    left = uncovered_raw_packs([{'timestamp': start, 'raw_end': end, 'span': span}], chunks)
    return sum(item['span']['samples'] for item in left) / 16000


def require_skipped_audio_covered(listings: list[tuple[list[dict], list[dict]]], *, attempt: int) -> None:
    """Raise unless the ``(chunks, skipped)`` of every source shows each skipped object is covered.

    A chunk without a recorded length proves nothing, and neither does a skipped object without
    valid times. Every attempt that met a skip logs one line without ids; ``attempt=1`` (0 for a
    merge without a job) counts merges rather than retries. ``readable_left_out`` only counts readable
    packs dropped for a chunk without a recorded length; those don't stop the merge.
    """
    skipped_seconds = uncovered = 0.0
    unmeasured = left_out = 0
    reasons: list[str] = []
    stop = False
    for chunks, skipped in listings:
        measured = [chunk for chunk in chunks if chunk_span(chunk)]
        for item in skipped:
            if item['reason'] == LEFT_OUT_FOR_UNMEASURED_CHUNK:
                left_out += 1
                continue
            bounds = _bounds(item)
            if bounds is not None and bounds[0] == bounds[1]:
                continue  # It holds no audio.
            reasons.append(item['reason'])
            if bounds is None or not span_valid(*bounds):
                unmeasured += 1
                stop = True
                continue
            missing = _uncovered_seconds(*bounds, measured)
            skipped_seconds += bounds[1] - bounds[0]
            uncovered += missing
            stop = stop or missing > EDGE_TOLERANCE_SECONDS
    if not reasons and not left_out:
        return
    logger.warning(
        'event=conversation_merge_skipped_audio outcome=%s attempt=%d objects=%d seconds=%.1f '
        'uncovered_seconds=%.1f unmeasured=%d readable_left_out=%d reasons=%s',
        'stopped' if stop else 'covered' if reasons else 'counted',
        attempt,
        len(reasons),
        skipped_seconds,
        uncovered,
        unmeasured,
        left_out,
        ','.join(sorted(set(reasons))),
    )
    if stop:
        raise SkippedAudioNotCovered('merge skipped stored audio that no other copy covers')
