"""Limits, error policy and accounting for live audio that waits for storage.

A deletion takes an account-wide gate that refuses every storage write for the
owner, usually for seconds. The refusal says nothing about the audio itself, so
``LiveAudioArchive`` keeps the pack, keeps receiving and retries. Any other fault
may belong to this pod. On a second fault, only a stored pack waiting for
recording metadata gets one last bounded attempt before the client moves.
This module names each refusal, limits how much may wait and for how long, and
accounts for every received second when a session settles.
"""

import asyncio
import logging
import time
from collections import Counter as Tally
from collections.abc import Callable

from prometheus_client import Counter, Gauge

from config import audio_outbox
from database.account_deletion_marker import get_user_deletion_wipe_status
from database.account_deletion_policy import (
    ACCOUNT_DELETION_INVALID_STATUS,
    account_deletion_blocks_access,
    account_deletion_restorable,
)
from database import conversation_tombstones
from database._client import is_retryable_firestore_transaction_error
from database.legal_holds import DestructiveOperationInProgress, LegalHoldAuthorityUnavailable
from utils.executors import db_executor, run_blocking
from utils.observability.transcription import bounded_client_platform
from utils.other.audio_packs import CaptureDeleted
from utils.other.raw_audio import MAX_PACK_BYTES
from utils.stt.pod_drain import drain_elapsed
from utils.sync.live_cap_upload import transient

logger = logging.getLogger(__name__)

# Most gates are released within seconds; the cap keeps a long one cheap to watch.
RETRY_FIRST_SECONDS = 0.5
RETRY_MAX_SECONDS = 5.0
LINK_RETRY_SECONDS = 5.0  # No extra wait on the receive loop or the shutdown deadline.
# How long a finished session's audio keeps retrying, including a write that never returns.
# A connected session has no time limit, only the byte limits below. Process shutdown cuts
# this short (drain_held_audio), and so does a full process (SETTLE_WAIT_SECONDS instead).
HOLD_SECONDS = audio_outbox.HOLD_SECONDS
# How long a caller that needs proof of storage waits before it is told "still pending".
SETTLE_WAIT_SECONDS = 15.0
# One session may already have four MAX_PACK_BYTES commits in memory; waiting uses half of that.
SESSION_HELD_BYTES = 2 * MAX_PACK_BYTES
# Shared by every session in the process, so a storage outage cannot exhaust the pod.
# Open packs count too, so it must stay well above what a crowded pod holds with healthy storage.
PROCESS_HELD_BYTES = 512 * 1024 * 1024
# Python objects kept beside each frame. Small Opus frames cost more here than in payload.
FRAME_OVERHEAD_BYTES = 512
# The listen chart allows 360 s from the start of preStop, whose drain call ends within 220 s.
# That leaves 140 s after SIGTERM. Held audio keeps retrying for the first 85 s of them,
# through uvicorn's graceful shutdown (up to 60 s) and then the shutdown hook. The steps after
# it need up to 53 s when each of them runs to its limit. When uvicorn takes longer, the hook
# still gets the floor: one last real attempt. Without held audio or unsettled writers it does not wait.
DRAIN_SECONDS_AFTER_SIGTERM = 85.0
DRAIN_FLOOR_SECONDS = 8.0
WRITER_DRAIN_FLOOR_SECONDS = 2.0

# 'muted' is always zero here: clients stop sending while muted, so that audio is never
# received. The label exists so a future server-side mute cannot be reported as loss.
DISCARD_REASONS = (
    'muted',
    'consent_off',
    'user_deleted',
    'hold_expired',  # The client has no receipt protocol: assume this audio is lost.
    'hold_expired_client_copy',  # The client got no receipt, so it still keeps its copy.
    'merged_away',  # A merge deleted the recording before its held audio was stored: lost.
    'storage_refused',  # LIVE_AUDIO_HOLD_ENABLED is off and teardown's one retry failed.
    'interrupted',  # The session was cancelled before the frame entered a pack.
)
_PLATFORMS = ('android', 'desktop', 'ios', 'linux', 'macos', 'mobile', 'web', 'windows', 'unknown')

SESSION_SECONDS = Counter(
    'omi_listen_session_audio_seconds_total',
    'Live audio seconds of settled sessions; received equals committed plus discarded',
    ['client_platform', 'outcome', 'reason'],
)
HOLD_EVENTS = Counter(
    'omi_listen_audio_hold_total',
    'Live audio packs that waited for storage, by event',
    ['event'],
)
HELD_BYTES = Gauge('omi_listen_audio_held_bytes', 'Uncommitted live audio kept in memory, with frame overhead')

for _platform in _PLATFORMS:
    for _outcome in ('received', 'committed'):
        SESSION_SECONDS.labels(_platform, _outcome, 'none').inc(0)
    for _reason in DISCARD_REASONS:
        SESSION_SECONDS.labels(_platform, 'discarded', _reason).inc(0)
for _event in (
    'refused_gate',
    'refused_storage',
    'refused_other',
    'recovered',
    'deleted',
    'merged',
    'expired',
    'close_wait_warning',
    'limit',
):
    HOLD_EVENTS.labels(_event).inc(0)


CLOSE_WARNING_SECONDS = 180.0
# A timer per disconnected queue, never a reference to the archive or its frames.
_closing: dict[asyncio.TimerHandle, float] = {}
CLOSE_AGE = Gauge(
    'omi_listen_audio_hold_after_close_oldest_seconds',
    'Age of the oldest unfinished Listen audio queue since its receiver left',
)


def _oldest_close_age() -> float:
    # Scrapes can run on another thread.
    started = min(_closing.copy().values(), default=None)
    return max(0.0, time.monotonic() - started) if started is not None else 0.0


CLOSE_AGE.set_function(_oldest_close_age)


def watch_close() -> asyncio.TimerHandle:
    started = time.monotonic()

    def warn() -> None:
        HOLD_EVENTS.labels('close_wait_warning').inc()
        logger.warning('event=live_audio_hold outcome=waiting_after_close age_seconds=%.1f', time.monotonic() - started)

    timer = asyncio.get_running_loop().call_later(CLOSE_WARNING_SECONDS, warn)
    _closing[timer] = started
    return timer


def finish_close(timer: asyncio.TimerHandle) -> None:
    _closing.pop(timer, None)
    timer.cancel()


def refusal_kind(error: BaseException) -> str:
    """An account gate applies on every pod. Other refusals use the pack's bounded retry policy."""
    if isinstance(error, DestructiveOperationInProgress):
        return 'gate'
    if (
        isinstance(error, (LegalHoldAuthorityUnavailable, TimeoutError, ConnectionError))
        or transient(error)
        or is_retryable_firestore_transaction_error(error)
    ):
        return 'storage'
    return 'other'


def _authority_says_deleted(uid: str, conversation_id: str | None, gated: bool) -> bool:
    if conversation_id and conversation_tombstones.is_deleted(uid, conversation_id):
        return True
    if not gated:
        return False
    status = get_user_deletion_wipe_status(uid, fresh=True)
    # The owner can still cancel a deletion in its grace window, so that audio waits.
    return (
        account_deletion_blocks_access(status)
        and status != ACCOUNT_DELETION_INVALID_STATUS
        and not account_deletion_restorable(status)
    )


async def deleted_by_user(uid: str, conversation_id: str | None, error: BaseException) -> bool:
    """Whether a refused pack belongs to data its owner deleted, read after the refusal.

    An unreadable authority is never proof of deletion: the audio keeps waiting and
    the next attempt goes through the storage fences again.
    """
    if isinstance(error, CaptureDeleted):
        return True
    gated = isinstance(error, DestructiveOperationInProgress)
    try:
        return await run_blocking(db_executor, _authority_says_deleted, uid, conversation_id, gated)
    except Exception as failure:
        logger.warning('event=live_audio_hold outcome=deletion_unreadable type=%s', type(failure).__name__)
        return False


class SessionAudio:
    """Samples of one listen session. ``settle`` reports once, and always balances."""

    def __init__(self):
        self.received = 0
        self.committed = 0
        self.discarded: Tally[str] = Tally()
        self.settled = False

    def discard(self, samples: int, reason: str) -> None:
        self.discarded[reason] += samples

    def settle(self, sample_rate: int, platform: str | None) -> None:
        if self.settled:
            return
        self.settled = True
        if not self.received:
            return
        # A frame cancelled on its way into a pack is neither stored nor held.
        self.discard(self.received - self.committed - sum(self.discarded.values()), 'interrupted')
        platform = bounded_client_platform(platform)
        SESSION_SECONDS.labels(platform, 'received', 'none').inc(self.received / sample_rate)
        SESSION_SECONDS.labels(platform, 'committed', 'none').inc(self.committed / sample_rate)
        for reason, samples in self.discarded.items():
            SESSION_SECONDS.labels(platform, 'discarded', reason).inc(max(0, samples) / sample_rate)


_held_bytes = 0
_holding: dict[asyncio.Task[None], Callable[[], None]] = {}
_settlements: set[asyncio.Task[None]] = set()


def charge(size: int) -> None:
    global _held_bytes
    _held_bytes += size
    HELD_BYTES.set(_held_bytes)


def process_full() -> bool:
    return _held_bytes > PROCESS_HELD_BYTES


def track(task: asyncio.Task[None], *, on_timeout: Callable[[], None]) -> None:
    """Make process shutdown wait for this session's held audio."""
    _holding[task] = on_timeout
    task.add_done_callback(_holding.pop)


def track_settlement(task: asyncio.Task[None]) -> None:
    """Keep a reference until the writer has waited for storage and released its token."""
    _settlements.add(task)
    task.add_done_callback(_settlements.discard)


async def drain_held_audio() -> None:
    """Drain packs, then the settlements they can start, before generic task cancellation."""
    timeout = max(DRAIN_FLOOR_SECONDS, DRAIN_SECONDS_AFTER_SIGTERM - drain_elapsed())
    deadline = time.monotonic() + timeout
    if _holding:
        await _drain_packs(timeout)
    await drain_writer_settlements(deadline - time.monotonic())


async def drain_writer_settlements(remaining: float = 0) -> None:
    """Also join late completions just before clients close. Never cancel or infer success on timeout."""
    if _settlements:
        timeout = max(WRITER_DRAIN_FLOOR_SECONDS, remaining)
        _, pending = await asyncio.wait(tuple(_settlements), timeout=timeout)
        if pending:
            logger.warning('event=listen_audio_writer outcome=drain_timeout pending=%d', len(pending))


async def _drain_packs(timeout: float) -> None:
    """Account for each straggler's remaining audio before cancelling it."""
    started = time.monotonic()
    done, late = await asyncio.wait(tuple(_holding), timeout=timeout)
    for task in late:
        _holding[task]()
        task.cancel()
    if late:
        await asyncio.wait(late, timeout=1.0)
    logger.info(
        'event=live_audio_hold outcome=process_drain settled=%d cut=%d seconds=%.1f',
        len(done),
        len(late),
        time.monotonic() - started,
    )
