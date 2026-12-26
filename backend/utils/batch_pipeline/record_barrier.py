"""Shared retained-tail proof for record admission and exact-scope repair."""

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
