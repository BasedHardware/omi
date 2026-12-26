"""Bounded counters for recovery work, without account or job identifiers."""

from contextlib import suppress

from prometheus_client import Counter

AUDIO_HANDOFFS = Counter(
    'omi_finalization_dead_letter_audio_handoffs_total',
    'New native recording obligations committed on finalization exhaustion',
)
_PARTIAL = Counter(
    'omi_conversation_partial_erasure_total',
    'Interrupted delete worker attempts by outcome',
    ['outcome'],
)
_DONE = _PARTIAL.labels('done')
_HELD = _PARTIAL.labels('held')
_RETRY = _PARTIAL.labels('retry')
_OUTCOMES = {
    'erased': _DONE,
    'no_tombstone': _DONE,
    'held': _HELD,
    'busy': _RETRY,
    'expired_transaction': _RETRY,
    'retry': _RETRY,
}


def record_partial_erasure(outcome: str) -> None:
    # A missing, superseded or already running claim did no work.
    with suppress(Exception):
        if counter := _OUTCOMES.get(outcome):
            counter.inc()
