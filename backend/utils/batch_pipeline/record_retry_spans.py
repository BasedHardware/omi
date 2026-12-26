"""Per-file sample proof on the retained recording's 16 kHz clock."""

import math

from config.record_gap_fill import PIECE_SECONDS
from utils.batch_pipeline.record_partial_audio import RATE
from utils.batch_pipeline.record_wal_handoff import MAX_FILES


def frame_start(capture, origin):
    # retained_record_units anchors each source to the earliest retained chunk.
    return round(origin * RATE) + round((capture - origin) * RATE)


def valid_spans(spans, start, end):
    if not isinstance(spans, list) or not 0 < len(spans) <= MAX_FILES:
        return False
    samples = 0
    previous = None
    for item in spans:
        if not isinstance(item, dict):
            return False
        capture, count = item.get('capture'), item.get('samples')
        if (
            not isinstance(capture, (float, int))
            or isinstance(capture, bool)
            or not 0 < capture < 1e11
            or not math.isfinite(capture)
            or type(count) is not int
            or count <= 0
        ):
            return False
        # Compare on the phone clock before quantizing to the worker grid.
        if (
            previous
            and (round(capture * 1e6) - round(previous['capture'] * 1e6)) * RATE < previous['samples'] * 1_000_000
        ):
            return False
        samples += count
        previous = item
    return bool(
        previous
        and samples <= PIECE_SECONDS * RATE
        and start == spans[0]['capture']
        and end == previous['capture'] + previous['samples'] / RATE
    )


def proven(claim, coverage, origin):
    spans = claim.get('audio_spans')
    if not valid_spans(spans, claim.get('audio_start'), claim.get('audio_end')):
        return False
    for item in spans:
        first = frame_start(item['capture'], origin)
        if not any(x['start'] <= first and first + item['samples'] <= x['end'] for x in coverage):
            return False
    return True
