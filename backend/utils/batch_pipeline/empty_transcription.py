"""Positive STT-empty receipts, fenced to the closed audio and pending generation."""

import math
from collections.abc import Mapping
from datetime import datetime

FIELD = 'record_transcription_empty'
EMPTY_OUTCOMES = frozenset({'silence', 'no_recoverable_speech'})


# Every field no_audio reads, for readers that project or adapt a row.
NO_AUDIO_FIELDS = (
    FIELD,
    'status',
    'record_audio_closed',
    'record_upload_sessions',
    'record_audio_partial',
    'transcript_segments',
)


def pending_generation(row):
    return [row.get('home_transcription_pending_at'), row.get('episode_transcription_pending_at')]


def stamp(current, result, span):
    """Only the validated empty-result assignment supplies terminal_empty_outcome.

    Persist with the existing transcript/receipt transaction; no extra reads,
    job transitions, audio changes or provider calls. Old projectors increment
    the revision without refreshing this receipt, which safely invalidates it.
    """
    if span.get('terminal_empty_outcome') not in EMPTY_OUTCOMES:
        return
    stored = current.get(FIELD)
    previous = stored if isinstance(stored, Mapping) else {}  # no_audio's True carries no spans
    generation = pending_generation(current)
    spans = (
        [dict(span) for span in previous.get('spans') or []]
        if previous.get('pending_generation') == generation
        and previous.get('projection_revision') == current.get('record_projection_revision')
        else []
    )
    spans.append({'start': span['start'], 'end': span['end']})
    merged = []
    for span in sorted(spans, key=lambda item: item['start']):
        if merged and span['start'] <= merged[-1]['end']:
            merged[-1]['end'] = max(merged[-1]['end'], span['end'])
        else:
            merged.append(span)
    result[FIELD] = {
        'version': 1,
        'projection_revision': result['record_projection_revision'],
        'pending_generation': generation,
        'spans': merged,
    }


def no_audio(row):
    """Workerd closed a batch recording that never had audio (pushdrecord/due.go): no transcript will land.

    Its marker is the boolean True, not a receipt, because nothing was transcribed. A reopened or
    partial recording owes its transcript again.
    """
    return (
        row.get(FIELD) is True
        and row.get('status') == 'completed'
        and row.get('record_audio_closed') is True
        and not row.get('record_upload_sessions')
        and not row.get('record_audio_partial')
        and not row.get('transcript_segments')
    )


def terminal(row):
    """A partial empty unit, summary failure or old revision never settles STT."""
    receipt = row.get(FIELD)
    if (
        not isinstance(receipt, Mapping)
        or receipt.get('version') != 1
        or not row.get('record_projection_revision')
        or receipt.get('projection_revision') != row.get('record_projection_revision')
        or receipt.get('pending_generation') != pending_generation(row)
        or row.get('record_upload_sessions')
        or row.get('record_audio_partial')
    ):
        return False
    if row.get('server_batch_audio_closed') is True:
        start, end = row.get('server_batch_audio_start'), row.get('server_batch_audio_end')
    elif row.get('record_audio_closed') is True:
        start, end = row.get('started_at'), row.get('finished_at')
        start = start.timestamp() if isinstance(start, datetime) else None
        end = end.timestamp() if isinstance(end, datetime) else None
    else:
        return False
    if (
        not isinstance(start, (int, float))
        or isinstance(start, bool)
        or not isinstance(end, (int, float))
        or isinstance(end, bool)
        or not math.isfinite(start)
        or not math.isfinite(end)
        or end <= start
    ):
        return False
    return any(
        isinstance(span, Mapping)
        and all(type(span.get(key)) in (int, float) and math.isfinite(span[key]) for key in ('start', 'end'))
        and span['start'] <= start + 1e-6
        and span['end'] >= end - 1e-6
        for span in receipt.get('spans') or []
    )
