"""Which time of an upload the finished units of a recording already hold. Compares times, never audio or words."""

from datetime import datetime
from functools import partial
from itertools import chain
import math
from pathlib import Path
import time

from google.api_core.exceptions import NotFound

from config.record_audio import record_identity
from config.recorded_time_tolerances import CLOCK_SKEW_SECONDS
from database.audio_timeline import parse_span_blob_metadata
from database.conversations import decode_transcript_segments_verified
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget
from utils.batch_pipeline.artifacts import InvalidRetainedManifest
from utils.batch_pipeline.audio import RATE
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.record_wal_sample import staged_provenance
from utils.conversations.v3.word_floor import text_word_count
from utils.other.audio_opus import opus_packet_samples
from utils.other.raw_audio import wal_packets
from utils.other.raw_live_source import regional_objects
from utils.other.storage import get_private_cloud_sync_bucket

MAX_AUDIO_SECONDS = 1200  # decoded audio held in memory
# A shorter hole is a unit boundary, not evidence of missing audio.
MIN_GAP_SECONDS = 2.0
MAX_LIVE_PIECES = 4096
# Up to this long, the time between two lines of one conversation is a pause or speech nobody could make out, and is
# never sent as missing. No more than the seconds late_rollover.py stores without transcribing them.
MAX_PAUSE_SECONDS = 10.0
# Lines are joined over pauses of any length (TranscriptSegment.combine_segments), so a line may hide a hole: the time
# its words do not fill even in fast speech.
FAST_WORDS_PER_SECOND = 3.0
MAX_UNITS = 64
MAX_MANIFEST_BYTES = 32 * 1024 * 1024


class Unclear(Exception):
    """The record cannot say which time is covered, or its owner removed or restricted it. ``args`` may say which."""


def phone_clock_ahead(clock) -> float | None:
    """Seconds the phone's clock is ahead: its own send time against the arrival. None when that proves nothing.

    Late file ends predate receipt even on fast phones, so never compare with worker time. A slow connection makes the
    phone look behind.
    """
    try:
        ahead = float(clock[0]) - clock[1] if clock else None
    except (ValueError, TypeError):
        return None
    return ahead if ahead is not None and abs(ahead) <= CLOCK_SKEW_SECONDS else None


def phone_clock_offset(clock) -> int | None:
    """``phone_clock_ahead`` in whole seconds, the precision of WAL names."""
    ahead = phone_clock_ahead(clock)
    return None if ahead is None else round(ahead)


def staged_seconds(path) -> float:
    """Duration from packet headers, before anything is decoded."""
    info = staged_provenance(path, normalize_names=True)
    packets = wal_packets(Path(path).read_bytes())
    if info.get('codec') == 'pcm16':
        samples = sum(len(packet) // 2 for packet in packets)
    elif info.get('codec') == 'opus':
        samples = sum(opus_packet_samples(packet, info['sample_rate']) for packet in packets)
    else:
        raise Unclear
    return samples / info['sample_rate']


def uncovered(start: float, end: float, spans, *, minimum: float = MIN_GAP_SECONDS) -> list[tuple[float, float]]:
    """Holes of at least ``minimum`` seconds left in [start, end) by ``spans``."""
    holes, cursor = [], start
    for left, right in [*sorted(spans), (end, end)]:
        left = min(left, end)
        if left > cursor and left - cursor >= minimum:
            holes.append((cursor, left))
        cursor = max(cursor, right)
    return holes


def touching_units(tx, uid, cid, start: float, end: float) -> list[dict] | None:
    """The finished units of one conversation that touch [start, end). None when it has no units."""
    segments = tx.get('intakes', 'bp_' + record_identity(uid, cid)[0]).get('segment_ids', [])
    units = []
    for job in (tx.get('jobs', segment) for segment in segments):
        left = job.get('capture_at')
        length = job.get('duration_seconds')
        if left is None or length is None:
            raise Unclear('no_units')
        if left < end and left + length > start:
            # With a recovery state the unit is finished, but its words are held back from the conversation.
            if job.get('state') != 'committed' or job.get('recovery_state'):
                raise Unclear('unfinished')
            units.append(dict(job))
    return units if segments else None


def sound_spans(store, units, deadline: float, known: dict) -> list[tuple[float, float]]:
    """When the server has sound in these units, from the manifest each unit was made from.

    A unit's own time proves less: it also spans holes of up to 30 s, in which the server got nothing. ``known`` keeps
    what was read, by manifest. A manifest never changes.
    """
    budget = ArtifactReadBudget(deadline, MAX_MANIFEST_BYTES, MAX_UNITS)
    artifacts = None
    for unit in units:
        uri = unit.get('audio_uri')
        if uri in known:
            continue
        if artifacts is None:
            artifacts = artifacts_for(store)
            if artifacts.authorize_read:
                artifacts.authorize_read = partial(artifacts.authorize_read, allow_token_mint=False)
        try:
            start, references = artifacts.load_record_source_table(WorkItem.from_dict(unit), read_budget=budget)
        except (InvalidRetainedManifest, NotFound):
            raise Unclear('unit_holes') from None
        # Only these have no hole of their own: a live pack is listed by its unbroken runs, and a chunk with this span
        # was cut at every hole. Masked samples were never listened to in this unit.
        if unit.get('live_receipt_overlap_samples') or not all(
            ref['path'].startswith('raw-live/') or parse_span_blob_metadata(ref.get('metadata')) for ref in references
        ):
            raise Unclear('unit_holes')
        known[uri] = [
            (start + ref['start_frame'] / RATE, start + (ref['start_frame'] + ref['frames']) / RATE)
            for ref in references
        ]
    return [span for unit in units for span in known[unit['audio_uri']]]


def word_spans(uid, row) -> list[tuple[float, float]]:
    """When one recording has words. Words heard live stay where no unit replaced them (live_projection.replace_record)."""
    segments = row.get('transcript_segments')
    if not segments:
        return []
    words = decode_transcript_segments_verified(uid, segments, bool(row.get('transcript_segments_compressed')))
    if any(word.get('audio_alignment') == 'unplaced' for word in words):
        raise Unclear('has_words')
    origin = row['started_at'].timestamp()
    return [(origin + word['start'], origin + word['end']) for word in words]


def said_lines(uid, row) -> list[tuple[float, float, float]]:
    """The lines of one conversation as ``(start, end, seconds its words cannot fill)``.

    The only evidence left once its units have expired, so any text without a usable time leaves everything open.
    """
    segments = row.get('transcript_segments')
    if not segments:
        return []
    lines = []
    for line in decode_transcript_segments_verified(uid, segments, bool(row.get('transcript_segments_compressed'))):
        words = text_word_count(line.get('text') or '')
        if not words:
            continue
        times = line.get('start'), line.get('end')
        if line.get('audio_alignment') == 'unplaced' or not all(
            isinstance(value, (int, float)) and math.isfinite(value) for value in times
        ):
            raise Unclear('unplaced')
        if times[1] < times[0] or not isinstance(row.get('started_at'), datetime):
            raise Unclear('unplaced')
        origin = row['started_at'].timestamp()
        unsaid = max(0.0, times[1] - times[0] - words / FAST_WORDS_PER_SECOND)
        lines.append((origin + times[0], origin + times[1], unsaid))
    return lines


def said_spans(lines) -> list[tuple[float, float]]:
    """Lines with the pauses between them, and the second or two that a line may start late or end early."""
    joined = []
    for start, end, _ in sorted(lines):
        if joined and start - joined[-1][1] <= MAX_PAUSE_SECONDS:
            joined[-1][1] = max(joined[-1][1], end)
        else:
            joined.append([start, end])
    return [(start - MIN_GAP_SECONDS, end + MIN_GAP_SECONDS) for start, end in joined]


def live_sound_spans(uid, cid) -> list[tuple[float, float]]:
    """When the server stored live sound of one recording, finished units or not.

    A piece is counted from its first to its last frame, pauses included, so this only shows where sound may be.
    """
    deadline = time.monotonic() + 10
    bucket = get_private_cloud_sync_bucket()
    stored = bucket.list_blobs(prefix=f'raw-live/{uid}/{cid}/', timeout=10, retry=None)
    routed = regional_objects(bucket, uid, cid, deadline=deadline, limit=MAX_LIVE_PIECES)
    spans = []
    for blob in chain(stored, (found for _, found, _ in routed)):
        try:
            span = tuple(float(blob.metadata[key]) for key in ('capture_start', 'capture_end'))
        except (KeyError, TypeError, ValueError):
            raise Unclear('live_sound') from None
        if not all(map(math.isfinite, span)) or len(spans) >= MAX_LIVE_PIECES or time.monotonic() >= deadline:
            raise Unclear('live_sound')
        spans.append(span)
    return spans
