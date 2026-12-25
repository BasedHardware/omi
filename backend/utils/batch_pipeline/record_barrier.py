"""Shared retained-tail proof for record admission and exact-scope repair."""

from datetime import datetime, timezone
import math


def validate_record_tail(units, finished_at, *, require_finish=False):
    if not 1 <= len(units) <= 128:
        raise ValueError('retained capture unit budget exceeded')
    if finished_at is None:
        if require_finish:
            raise ValueError('retained capture finish missing')
        return
    finish = finished_at.timestamp()
    end = units[-1][0] + units[-1][1]
    if not math.isfinite(finish) or not math.isfinite(end) or end + 0.1 < finish:
        raise ValueError('retained capture tail not durable yet')


def precheck_fragment_tail(chunks, *finishes):
    """Refuse only when even the union of all fixed slices cannot reach Finish."""
    ceiling = -math.inf
    for chunk in chunks:
        # Ordinary encoded spans do not constrain decoded length. Only the
        # raw_offset_samples branch of retained_record_units enforces count.
        if chunk.get('raw_offset_samples') is None:
            return
        samples = (chunk.get('span') or {}).get('samples')
        start = chunk.get('timestamp')
        if type(samples) is not int or samples <= 0 or type(start) not in (int, float) or not math.isfinite(start):
            return
        ceiling = max(ceiling, start + samples / 16000)
    if math.isfinite(ceiling):
        # Allow for quantization to the first capture grid and frame rounding
        # during overlap trimming. Contained last slices cannot lower the bound.
        upper = ceiling + 2 / 16000 + 8 * math.ulp(ceiling)
        for finish in finishes:
            validate_record_tail([(upper, 0, [])], finish)


# On a recording an operator let in although a phone upload moved its end: the server's words only fill empty time.
KEEPS_UPLOAD_WORDS = 'record_keeps_upload_words'


def recorder_finish(row, finish):
    """The end a closed recording's own audio must reach.

    A phone upload can move ``finished_at`` past the last audio the server stored. The upload already brought the words
    for that time, so a marked recording is asked only for the stored end.
    """
    uploaded, stored = row.get('sync_recorded_end_at'), row.get('server_batch_audio_end')
    if (
        row.get(KEEPS_UPLOAD_WORDS) is True
        and row.get('record_audio_closed') is True
        and isinstance(finish, datetime)
        and isinstance(uploaded, datetime)
        and type(stored) in (int, float)
        and math.isfinite(stored)
        and stored < finish.timestamp() <= uploaded.timestamp() + 0.1
    ):
        return datetime.fromtimestamp(stored, timezone.utc)
    return finish
