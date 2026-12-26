"""Pure audio-timeline span helpers (stdlib only).

This module is deliberately import-free: ``database/`` modules (notably
``database.conversations``) need the v2 chunk-span vocabulary, but hermetic
tests exec database modules against a stubbed ``utils`` package, so the
helpers must live at this layer rather than in ``utils.audio_timeline``.
``utils.audio_timeline`` re-exports them; it owns the stateful capture-clock
primitives (CaptureTimeline, SendMap, ProviderEpochTranslator) that only the
utils/routers layers use.
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from typing import Dict, List, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)

# 1 ms: filename-rounding tolerance for coverage and continuity checks.
COVERAGE_TOLERANCE_SECONDS = 0.001
# Past this many parts a listing joins neighbours this close, so a long recording's list stays small.
MAX_EXACT_PARTS = 50
NEAR_SECONDS = 1.0
# Go builds a whole part in memory, at most 256 MiB (2.3 hours) of sound.
MAX_JOINED_SECONDS = 7200.0


def chunk_span(chunk: object) -> Optional[Dict]:
    """Validated v2 span metadata ('start', 'samples', 'sample_rate') or None."""
    span = chunk.get('span') if isinstance(chunk, Mapping) else None
    if not isinstance(span, Mapping):
        return None
    try:
        start = float(span['start'])
        samples = int(span['samples'])
        rate = int(span['sample_rate'])
    except (KeyError, TypeError, ValueError):
        return None
    if samples <= 0 or rate <= 0 or not math.isfinite(start):
        return None
    return {'start': start, 'samples': samples, 'sample_rate': rate}


def span_blob_metadata(span: object) -> Dict[str, str]:
    """Blob metadata keys carrying one authoritative v2 span.

    Validating constructor: raises ValueError on non-Mapping or non-finite/non-positive
    spans to prevent corrupted metadata from reaching cloud storage.
    """
    if not isinstance(span, Mapping):
        raise ValueError("span must be a Mapping")
    try:
        start = float(span['start'])
        samples = int(span['samples'])
        rate = int(span['sample_rate'])
    except (KeyError, TypeError, ValueError) as err:
        raise ValueError("Invalid span fields") from err
    if samples <= 0 or rate <= 0 or not math.isfinite(start):
        raise ValueError("Span values must be finite and positive")
    return {
        'v2_start': repr(start),
        'v2_samples': str(samples),
        'v2_sample_rate': str(rate),
    }


def parse_span_blob_metadata(metadata: object) -> Optional[Dict]:
    """Rehydrate a v2 span from blob metadata, or None when absent/malformed.

    Only a real mapping is a metadata document: a GCS blob carries ``None`` or
    a dict, and anything else (an ORM/test double answering attribute probes)
    is not span evidence and must fail closed to the legacy listing behavior.

    A well-formed ``v2_playback_start`` — finite and never ahead of the raw
    span start, since skew normalization only moves capture starts back onto
    the server clock — rides along as ``playback_start`` for playback wall
    math; malformed values leave the span on the raw capture clock.
    """
    if not isinstance(metadata, Mapping):
        return None
    try:
        start = float(metadata['v2_start'])
        samples = int(metadata['v2_samples'])
        rate = int(metadata['v2_sample_rate'])
    except (KeyError, TypeError, ValueError):
        return None
    if samples <= 0 or rate <= 0 or not math.isfinite(start):
        return None
    span = {'start': start, 'samples': samples, 'sample_rate': rate}
    try:
        playback_start = float(metadata['v2_playback_start'])
    except (KeyError, TypeError, ValueError):
        return span
    if math.isfinite(playback_start) and playback_start <= start:
        span['playback_start'] = playback_start
    return span


def chunk_span_bounds(item: object) -> Optional[Tuple[float, float]]:
    """``(start, end)`` of one stored ``chunk_spans`` entry, or None if malformed.

    Entries are ``{start, end}`` objects (Firestore cannot store nested
    arrays); a ``[start, end]`` pair is accepted for in-memory callers.
    Attribute-style carriers (e.g. Pydantic v2 ``BaseModel``, which does not
    inherit from ``Mapping``) are read via ``.start`` / ``.end`` — this keeps
    the module import-free while accepting what the write path stores.
    """
    if isinstance(item, Mapping):
        raw_start, raw_end = item.get('start'), item.get('end')
    elif hasattr(item, 'start') and hasattr(item, 'end'):
        # Pydantic v2 BaseModel et al: not a Mapping, but carries .start/.end.
        # Downstream bool/float/span_valid checks still fail closed on bad values.
        raw_start, raw_end = getattr(item, 'start'), getattr(item, 'end')
    elif isinstance(item, (list, tuple)) and len(item) == 2:
        raw_start, raw_end = item[0], item[1]
    else:
        return None
    if isinstance(raw_start, bool) or isinstance(raw_end, bool):
        return None
    try:
        start, end = float(raw_start), float(raw_end)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if not span_valid(start, end):
        return None
    return start, end


def span_valid(start: float, end: float) -> bool:
    return math.isfinite(start) and math.isfinite(end) and end > start


def group_chunks_by_coverage(
    chunks: object, *, gap_threshold: float, tolerance: float = COVERAGE_TOLERANCE_SECONDS
) -> List[List[Dict]]:
    """Group listed chunks into contiguous AudioFile parts.

    v2 listings (every chunk carrying span metadata) split at actual uncovered
    ends or overlaps — not just start-to-start differences; a single spanless
    chunk keeps the whole listing legacy so no false coverage is claimed.
    """
    if not isinstance(chunks, list):
        return []

    # Non-finite gap_threshold falls back to 0.0 (splitting conservatively on any gap).
    try:
        gap_threshold_val = float(gap_threshold)
        if not math.isfinite(gap_threshold_val):
            gap_threshold_val = 0.0
    except (TypeError, ValueError):
        gap_threshold_val = 0.0

    # Non-finite tolerance defaults back to the authoritative COVERAGE_TOLERANCE_SECONDS constant.
    try:
        tolerance_val = float(tolerance)
        if not math.isfinite(tolerance_val):
            tolerance_val = COVERAGE_TOLERANCE_SECONDS
    except (TypeError, ValueError):
        tolerance_val = COVERAGE_TOLERANCE_SECONDS

    spans: List[Optional[Tuple[float, float]]] = []
    for chunk in chunks:
        if not isinstance(chunk, Mapping):
            spans.append(None)
            continue
        span = chunk.get('span')
        if not isinstance(span, Mapping):
            spans.append(None)
            continue
        try:
            start = float(span['start'])
            samples = float(span['samples'])
            rate = float(span['sample_rate'])
            if samples <= 0 or rate <= 0 or not math.isfinite(start):
                spans.append(None)
                continue
            end = start + samples / rate
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            spans.append(None)
            continue
        spans.append((start, end) if span_valid(start, end) else None)
    v2_listing = bool(spans) and all(span is not None for span in spans)

    groups: List[List[Dict]] = []
    for index, chunk in enumerate(chunks):
        split = False
        if groups and v2_listing:
            prev_end = spans[index - 1]
            this_start = spans[index]
            split = prev_end is not None and this_start is not None and abs(this_start[0] - prev_end[1]) > tolerance_val
        if not split and groups:
            prev_chunk = groups[-1][-1]
            try:
                curr_ts = float(chunk['timestamp'])
                prev_ts = float(prev_chunk['timestamp'])
                if not (math.isfinite(curr_ts) and math.isfinite(prev_ts)):
                    logger.warning(
                        "Non-finite timestamp encountered in audio chunks (curr=%r, prev=%r); splitting chunk group",
                        curr_ts,
                        prev_ts,
                    )
                    split = True
                else:
                    split = curr_ts - prev_ts > gap_threshold_val
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning(
                    "Malformed timestamp in audio chunk (%s); splitting chunk group",
                    exc,
                )
                split = True
        if split or not groups:
            groups.append([chunk])
        else:
            groups[-1].append(chunk)
    return groups


def join_near_groups(groups: List[List[Dict]]) -> List[List[Dict]]:
    """Join neighbouring exact groups whose clocks differ by at most ``NEAR_SECONDS``, up to ``MAX_JOINED_SECONDS``.

    A phone stamps each piece on its own clock, so pieces recorded back to back rarely meet within a millisecond.
    Every piece keeps its own span; the builders fill a small gap with silence and play an overlap once, so times
    inside a joined part stay true. A part that starts or ends no later than the one before it stays apart, and so
    does one holding a timestamp that another piece shares: the builders tell those apart by the exact grouping.
    """
    if any(chunk_span(chunk) is None for group in groups for chunk in group):
        return groups  # Without a span on every chunk, nothing says where the audio ends.
    stamps = Counter(chunk['timestamp'] for group in groups for chunk in group)
    joined: List[List[Dict]] = []
    before: Optional[Tuple[float, float]] = None
    for group in groups:
        last = group[-1]['span']
        start, end = float(group[0]['span']['start']), float(last['start']) + last['samples'] / last['sample_rate']
        apart = any(stamps[chunk['timestamp']] > 1 for chunk in group)
        near = before is not None and abs(start - before[1]) <= NEAR_SECONDS and start > before[0] and end > before[1]
        if near and not apart and end - joined[-1][0]['span']['start'] <= MAX_JOINED_SECONDS:
            joined[-1].extend(group)
        else:
            joined.append(list(group))
        before = None if apart else (float(last['start']), end)
    return joined


def group_playback_parts(chunks: List[Dict], *, gap_threshold: float) -> List[List[Dict]]:
    """The parts a conversation's playback list stores: exact coverage groups, joined once there are many."""
    groups = group_chunks_by_coverage(chunks, gap_threshold=gap_threshold)
    return join_near_groups(groups) if len(groups) > MAX_EXACT_PARTS else groups


def get_extension_for_path(path: str) -> str:
    """Extract the private cloud sync extension from a GCS path."""
    if path.endswith('.batch.enc'):
        return 'batch.enc'
    elif path.endswith('.batch.bin'):
        return 'batch.bin'
    elif path.endswith('.opus.enc'):
        return 'opus.enc'
    elif path.endswith('.opus'):
        return 'opus'
    elif path.endswith('.enc'):
        return 'enc'
    elif path.endswith('.bin'):
        return 'bin'
    return 'bin'


def strip_extension(filename: str) -> str:
    """Strip private cloud sync extension to get the timestamp string.

    Handles both single-chunk filenames (e.g. '1000.000.opus') and
    batch filenames (e.g. '1000.000-1010.000.batch.bin').
    """
    for ext in ('.batch.enc', '.batch.bin', '.opus.enc', '.opus', '.enc', '.bin'):
        if filename.endswith(ext):
            return filename[: -len(ext)]
    return filename.rsplit('.', 1)[0]
