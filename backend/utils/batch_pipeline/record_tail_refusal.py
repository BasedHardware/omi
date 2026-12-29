"""Closed labels for a refused record tail. Counts only; never an admission input.

Each label answers one question about a ``retained capture tail not durable
yet`` refusal: whose capture, how its producer closed, how much is missing, and
whether Finish itself still matches the last audio the server committed.
"""

import math
from collections.abc import Mapping

from config.listen_reconnect import producer

UNKNOWN = 'unknown'
SOURCES = frozenset({'omi', 'limitless', 'phone', 'desktop'})
# What the client said (routers/listen/receiver.py accepts exactly these).
CLIENT_CLOSE_REASONS = frozenset(
    {
        'user_stop',
        'finish_and_continue',
        'meeting_started',
        'meeting_ended',
        'max_duration_rotation',
        'crash_recovery',
        'retry',
    }
)
# Otherwise the last durable phase of the socket that owned the capture. ``active``
# means the recording closed while its producer never reported a drain.
PRODUCER_CLOSE_REASONS = {
    'active': 'producer_active',
    'disconnected': 'producer_disconnected',
    'ended': 'producer_ended',
}
# validate_record_tail's own slack.
TOLERANCE_SECONDS = 0.1

TailLabels = tuple[str, str, str, str]
UNKNOWN_LABELS: TailLabels = (UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN)


def listed_end(chunks) -> float | None:
    """The retained end the listing claims, or None when any object has no span.

    Used where admission refuses without decoding. An encoded object can decode
    shorter than its span, so this can only understate a shortfall.
    """
    try:
        return max(
            chunk['timestamp'] + chunk['span']['samples'] / (chunk['span'].get('sample_rate') or 16000)
            for chunk in chunks
        )
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None


def shortfall_bucket(seconds: float) -> str:
    """Boundaries are (0, 10), [10, 60), [60, 600], (600, infinity) seconds."""
    if not math.isfinite(seconds) or seconds <= 0:
        return UNKNOWN
    if seconds < 10:
        return '<10s'
    if seconds < 60:
        return '10s_60s'
    return '1m_10m' if seconds <= 600 else '>10m'


def _close_reason(row) -> str:
    external = row.get('external_data')
    reason = external.get('conversation_finalization_reason') if isinstance(external, Mapping) else None
    if isinstance(reason, str) and reason in CLIENT_CLOSE_REASONS:
        return reason
    if row.get('v3_native_manual_stop'):
        return 'native_stop'
    return PRODUCER_CLOSE_REASONS.get(str(producer(row).get('phase')), UNKNOWN)


def _finish_clock(row, finish: float) -> str:
    """Compare Finish with the last live window the server committed.

    ``committed_audio``: the server stored live audio up to Finish, so retained
    storage lost or cannot list it. ``past_committed_audio``: another writer
    moved Finish later than any stored live audio. ``no_committed_end``: a
    streaming capture, whose Finish is a transcript-write wall clock.
    """
    end = row.get('server_batch_audio_end')
    if isinstance(end, bool) or not isinstance(end, (int, float)) or not math.isfinite(end):
        return 'no_committed_end'
    return 'committed_audio' if finish <= end + TOLERANCE_SECONDS else 'past_committed_audio'


def tail_labels(row, end: float | None, *finishes) -> TailLabels:
    """(source, close_reason, shortfall, finish_clock). Never raises."""
    try:
        source = str(getattr(row.get('source'), 'value', row.get('source')))
        finish = max(value.timestamp() for value in finishes if value is not None)
        return (
            source if source in SOURCES else UNKNOWN,
            _close_reason(row),
            UNKNOWN if end is None else shortfall_bucket(finish - end),
            _finish_clock(row, finish),
        )
    except Exception:
        return UNKNOWN_LABELS  # Observability never changes a refusal.
