"""Exact PCM proof that two canonical mono WAL clips share samples, with no store or job access.

``wal_overlap`` (Python batch intake) and ``go_session_repeats`` (Go uploads) both trim with it.
"""

from dataclasses import replace
import io
import wave

from utils.batch_pipeline.audio import RATE, audio_unit
from utils.sync.capture_clock import is_early_capture_time, is_implausible_future_capture_time

# Filename clocks have whole-second precision. Compare nearby placements
# only, using nonconstant, unique stereo-independent canonical mono PCM.
CLOCK_SLOP = RATE
ANCHOR = RATE // 4


def eligible(context, *, device, platform, conversation, record, sampled, group, decode):
    """Python WAL intake keeps the original unit when it carries recording or frame provenance."""
    return bool(
        platform == 'ios'
        and device
        and not (conversation or record or sampled or group or decode is not None)
        and not any(
            (context or {}).get(key)
            for key in (
                'capture_clock_policy',
                'capture_evidence_claims',
                'recording_session_id',
                'capture_source_conversation_id',
            )
        )
    )


def trimmable(unit, now):
    """Python stores the frame map with the unit and must keep it intact."""
    return not unit.coverage_runs and trusted_clock(unit, now)


def trusted_clock(unit, now):
    """Both paths require a unit placed by its own trusted clock."""
    return not (
        unit.stored_capture_at is not None
        or unit.recovery_id
        or is_early_capture_time(unit.capture_at)
        or is_implausible_future_capture_time(unit.capture_at, now=now)
    )


def pcm(wav):
    with wave.open(io.BytesIO(wav), 'rb') as stream:
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, RATE):
            raise ValueError('expected canonical WAL audio')
        return stream.readframes(stream.getnframes())


def _extent(left, left_at, right, right_at, limit, *, backward=False):
    """Binary-search the last exactly equal sample in the aligned edge."""
    low, high = 0, limit
    while low < high:
        size = (low + high + 1) // 2
        if backward:
            equal = left[left_at - 2 * size : left_at] == right[right_at - 2 * size : right_at]
        else:
            equal = left[left_at : left_at + 2 * size] == right[right_at : right_at + 2 * size]
        if equal:
            low = size
        else:
            high = size - 1
    return low


def shared_samples(incoming, prior, offset):
    """Return exact, unambiguous incoming sample ranges near the clock overlap."""
    incoming_count, prior_count = len(incoming) // 2, len(prior) // 2
    first = max(0, -offset - CLOCK_SLOP)
    last = min(prior_count - ANCHOR, incoming_count - ANCHOR - offset + CLOCK_SLOP)
    if first > last:
        return []
    matches = []
    # Start at both edges of the possible overlap. For the interior, walk
    # with a half-anchor step so boundaries need not share a sample phase.
    prior_at = first
    while prior_at <= last:
        lo = max(0, prior_at + offset - CLOCK_SLOP)
        hi = min(incoming_count, prior_at + offset + CLOCK_SLOP + ANCHOR)
        needle = prior[2 * prior_at : 2 * (prior_at + ANCHOR)]
        if needle != needle[:2] * ANCHOR:
            position = incoming.find(needle, 2 * lo, 2 * hi)
            if (
                position >= 0
                and position % 2 == 0
                and incoming.find(needle, position + 1, 2 * hi) == -1
                and prior.find(needle, 2 * max(0, prior_at - 2 * CLOCK_SLOP), 2 * prior_at + len(needle) - 1) == -1
                and prior.find(needle, 2 * prior_at + 1, 2 * (prior_at + 2 * CLOCK_SLOP + ANCHOR)) == -1
            ):
                start = position // 2
                if matches and start - prior_at != matches[0][2]:
                    return []  # Multiple alignments cannot prove shared custody.
                prefix = _extent(incoming, position, prior, 2 * prior_at, min(start, prior_at), backward=True)
                tail = _extent(
                    incoming,
                    position,
                    prior,
                    2 * prior_at,
                    min(incoming_count - start, prior_count - prior_at),
                )
                matches.append((start - prefix, start + tail, start - prior_at))
                end = prior_at + tail
                if end > last:
                    break
                prior_at = end
                continue
        if prior_at == last:
            break
        prior_at = min(last, prior_at + ANCHOR // 2)
    return [(start, end) for start, end, _ in matches]


def uncovered_samples(count, matches):
    cursor = 0
    ranges = []
    for start, end in sorted(matches):
        if start > cursor:
            ranges.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < count:
        ranges.append((cursor, count))
    return ranges


def slice_units(unit, ranges):
    data = pcm(unit.wav)
    for start, end in ranges:
        if not 0 <= start < end <= len(data) // 2:
            raise ValueError('WAL overlap repair range outside original audio')
        piece = audio_unit(unit.capture_at + start / RATE, data[2 * start : 2 * end])
        yield replace(piece, estimated_clock=unit.estimated_clock)
