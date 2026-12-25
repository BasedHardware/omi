"""A recording with an unreadable pack is transcribed without that pack, as a partial recording.

The frames of such a pack are stored but have no trustworthy place in the recording: their positions contradict
each other, or the manifest with the positions is missing. One of them used to refuse the whole recording. Now the
rest passes every check of a full admission and goes on as a partial recording. That never counts as complete, names
the parts it left out, keeps looking for new audio and adds what becomes readable, once.
"""

from datetime import datetime

from prometheus_client import Counter

from config.record_drain import RAW_GAP_NOT_SETTLED
from utils.batch_pipeline.record_partial_audio import digest, inventory_digest

QUIET_SECONDS = 2 * 3600
MAX_RECORDED = 256

ATTEMPTS = Counter(
    'omi_batch_record_raw_gap_attempts_total',
    'Admissions of a recording with an unreadable pack, by outcome',
    ['outcome'],
)
SECONDS = Counter(
    'omi_batch_record_raw_gap_seconds_total',
    'Seconds of unreadable packs left out of recordings that were admitted without them',
    ['code'],
)


def refusal(gaps, code=None):
    """The refusal of a strict listing, naming the first pack's fault for the job, or ``code``, why it was refused."""
    ATTEMPTS.labels('refused').inc()
    error = ValueError(gaps[0]['reason'])
    setattr(error, 'refusal_code', code or gaps[0]['code'])
    return error


def recorded(gaps):
    return [{'start': gap['timestamp'], 'end': gap['raw_end'], 'code': gap['code']} for gap in gaps[:MAX_RECORDED]]


def require_settled(pending, finishes, chunks, gaps, *, now):
    """Raise unless some audio is readable and nothing has changed for two hours since the recording ended."""
    ends = [finish.timestamp() for finish in finishes if isinstance(finish, datetime) and finish.tzinfo is not None]
    if not chunks or len(ends) != len(finishes):
        raise refusal(gaps)
    seen = digest([inventory_digest(chunks), len(gaps), recorded(gaps)])
    kept = pending.get('record_raw_gap') or {}
    since = kept['since'] if kept.get('digest') == seen else now
    if now < max(since, *ends) + QUIET_SECONDS:
        ATTEMPTS.labels('waiting').inc()
        error = ValueError(RAW_GAP_NOT_SETTLED)
        # The drain stores this on the job, so the next attempt knows how long nothing has changed.
        setattr(error, 'raw_gap', {'digest': seen, 'since': since})
        raise error


def proven_to(units, gaps):
    """The units as the tail check reads them: a pack left out at the end is a named gap, not a missing tail."""
    if not units or not gaps:
        return units
    start, length, refs = units[-1]
    return [*units[:-1], (start, max(start + length, *(gap['raw_end'] for gap in gaps)) - start, refs)]


def admitted(gaps):
    ATTEMPTS.labels('admitted').inc()
    for gap in gaps:
        SECONDS.labels(gap['code']).inc(gap['raw_end'] - gap['timestamp'])
