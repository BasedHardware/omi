"""Whether two recordings of one device put a moment at the same time, proven by what was said around it.

The stored clock fields can't prove it. ``clock: device`` says which clock timed a recording, not that the clock was
right: in December 2026 the phone's copy and the live recording of one device were usually about a second apart, and
some pairs tens of seconds. So the two transcripts decide: a phrase of eight words that each has once (``sync_offset``)
gives the distance between their clocks there. Without such phrases there is no proof.
"""

from datetime import timedelta
import statistics
from typing import Any

from utils.conversations.v3 import sync_offset, sync_repeats
from utils.conversations.v3.outline import device_sync_landing, utc

SECONDS = 2.0  # further apart is another moment
STEP = 300.0  # one clock can drift against the other inside a recording


def offsets(recording, other):
    """``(epoch seconds, distance)`` of the phrases both recordings hold, by the clock of ``recording``."""
    if not (_one_clock(recording) and _one_clock(other)):
        return []
    return sync_repeats.agreed_offsets(
        _lines(recording), [sync_repeats.Cover(line['start'], line['end'], line['text']) for line in _lines(other)]
    )


def proven(found, start, end):
    """The parts of ``start`` to ``end`` where the phrases of the minutes around say that both clocks agree. One phrase
    alone says nothing: it may have been said twice."""
    while start < end:
        stop = min(end, start + STEP)
        near = [away for at, away in found if start - STEP <= at <= stop + STEP]
        if len(near) >= sync_offset.MIN_ANCHORS and abs(statistics.median(near)) <= SECONDS:
            yield start, stop
        start = stop


def _one_clock(recording):
    """False for a live recording that took in lines of the phone's copy: those are timed by the phone, so they would
    agree with the copy whatever the clock of the live sound is."""
    copy = recording.get('sync_live_target') is False or device_sync_landing(recording)
    segments = recording.get('transcript_segments') or ()
    return copy or not any(sync_repeats.is_sync(segment, recording) for segment in segments)


def _lines(recording) -> list[dict[str, Any]]:
    origin = utc(recording['started_at'])
    lines: list[dict[str, Any]] = [
        {
            'conversation_id': recording['id'],
            'start': origin + timedelta(seconds=float(segment['start'])),
            'end': origin + timedelta(seconds=float(segment['end'])),
            'text': segment.get('text') or '',
        }
        for segment in recording.get('transcript_segments') or ()
        if segment.get('audio_alignment') != 'unplaced'
    ]
    return sorted((line for line in lines if line['end'] > line['start']), key=lambda line: line['start'])
