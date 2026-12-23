"""Relay audio that waits in memory while a deletion temporarily blocks storage (SCA-10569).

A deletion takes an account-wide gate, so deleting one other conversation refuses this
session's uploads for a short time. The private cloud sync loop in ``routers/pusher.py``
then keeps its batches, still charged to the socket's audio budget, and retries the oldest.
Listen's ``utils/other/live_audio_hold.py`` owns the retry pace and the rule that separates
a temporary refusal from a deletion of this audio.
"""

import time
from typing import Any

from prometheus_client import Counter

from utils.other.live_audio_hold import RETRY_FIRST_SECONDS, RETRY_MAX_SECONDS

# After the socket ends the worker has 30 s (BG_DRAIN_TIMEOUT) before it is cancelled.
# Stop a little earlier, so the audio that is given up is recorded as such.
CLOSE_HOLD_SECONDS = 25.0

DROP_REASONS = (
    'user_deleted',  # The owner deleted this recording, or the account for good.
    'hold_expired',  # The gate outlasted the time a closed socket may wait.
    'memory_limit',  # New audio arrived while held audio filled the socket's budget. Never held.
    'upload_failed',  # The gate opened, then ordinary upload retries ran out.
    'interrupted',  # The worker was cancelled first.
)
HOLD_SECONDS = Counter(
    'omi_pusher_audio_hold_seconds_total',
    'Relay audio seconds that waited for a deletion gate: held equals stored plus dropped, except memory_limit',
    ['outcome', 'reason'],
)
for _outcome in ('held', 'stored'):
    HOLD_SECONDS.labels(_outcome, 'none').inc(0)
for _reason in DROP_REASONS:
    HOLD_SECONDS.labels('dropped', _reason).inc(0)


class RelayAudioHold:
    """Retry clock and accounting for one socket. The upload loop owns the batches."""

    def __init__(self, sample_rate: int):
        self.active = False  # A gate refused the last attempt; nothing else may upload before a retry passes.
        self._bytes_per_second = sample_rate * 2
        self._retry_at = 0.0
        self._delay = RETRY_FIRST_SECONDS
        self._outstanding = 0

    def _count(self, size: int, outcome: str, reason: str = 'none') -> None:
        HOLD_SECONDS.labels(outcome, reason).inc(size / self._bytes_per_second)

    def refused(self) -> None:
        self.active = True
        self._retry_at = time.monotonic() + self._delay
        self._delay = min(self._delay * 2, RETRY_MAX_SECONDS)

    def wait_seconds(self) -> float:
        return max(0.0, self._retry_at - time.monotonic()) if self.active else 0.0

    def keep(self, batch: dict[str, Any]) -> None:
        if not batch.get('held'):
            batch['held'] = True
            self._outstanding += len(batch['data'])
            self._count(len(batch['data']), 'held')

    def stored(self, batch: dict[str, Any], size: int) -> None:
        self.active, self._delay = False, RETRY_FIRST_SECONDS
        if batch.get('held'):
            self._outstanding -= size
            self._count(size, 'stored')

    def dropped(self, batch: dict[str, Any], size: int, reason: str) -> None:
        if batch.get('held'):
            self._outstanding -= size
            self._count(size, 'dropped', reason)

    def overflow(self, size: int) -> None:
        self._count(size, 'dropped', 'memory_limit')

    def interrupted(self) -> None:
        self._count(self._outstanding, 'dropped', 'interrupted')
        self._outstanding = 0
