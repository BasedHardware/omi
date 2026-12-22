"""Derive a missing playback index when its conversation is opened; never build audio here."""

from collections import OrderedDict, deque
from concurrent.futures import Future, TimeoutError
from dataclasses import dataclass
import logging
import random
import threading
import time

from fastapi import HTTPException

from config.sync_playback_audio_files import read_derive_enabled
from database.record_projection_rebuild import ERASED_AUDIO_FIELDS
from utils.executors import playback_metadata_executor, submit_with_context, ExecutorSaturatedError

OPEN_TIMEOUT_SECONDS = 8.0
MAX_ACTIVE = 2
MAX_USER_ACTIVE = 1
ATTEMPT_WINDOW_SECONDS = 60.0
MAX_USER_ATTEMPTS = 4
MAX_PROCESS_ATTEMPTS = 32
COOLDOWN_SECONDS = 30.0
EMPTY_COOLDOWN_SECONDS = 900.0  # nothing stored: do not relist on every reopen
MAX_HISTORY = 1024
MAX_TARGETS_PER_OPEN = 8  # a card claims up to 175 recordings; later opens sample the rest

logger = logging.getLogger(__name__)


def derivable(row) -> bool:
    """A finished, visible row with no player, whose user still allows its stored audio."""
    return (
        not row.get('audio_files')
        and row.get('status') not in ('in_progress', 'processing')
        and row.get('private_cloud_sync_enabled') is not False
        and not any(row.get(field) for field in ('deleted', 'discarded', 'is_locked', *ERASED_AUDIO_FIELDS))
    )


class MetadataPending(TimeoutError):
    def __init__(self, reason: str):
        super().__init__('Playback metadata pending')
        self.reason = reason


@dataclass(frozen=True)
class _PendingMetadata:
    reason: str


class DemandCoordinator:
    """Bound single-flight, retries and negative history across request threads."""

    def __init__(self):
        self.lock = threading.RLock()
        self.active: dict[tuple[str, str], Future] = {}
        self.cooldown: OrderedDict[tuple[str, str], tuple[float, int | None]] = OrderedDict()
        self.attempts: deque[tuple[float, str]] = deque()

    def get(self, uid: str, cid: str) -> Future:
        key, now = (uid, cid), time.monotonic()
        with self.lock:
            while self.attempts and self.attempts[0][0] <= now - ATTEMPT_WINDOW_SECONDS:
                self.attempts.popleft()
            while self.cooldown and next(iter(self.cooldown.values()))[0] <= now:
                self.cooldown.popitem(last=False)
            if key in self.active:
                return self.active[key]
            if key in self.cooldown and self.cooldown[key][0] > now:
                _, status = self.cooldown[key]
                if status is not None:
                    raise HTTPException(status, 'Playback metadata access refused')
                raise MetadataPending('circuit_open')
            if (
                len(self.active) >= MAX_ACTIVE
                or sum(owner == uid for owner, _ in self.active) >= MAX_USER_ACTIVE
                or sum(owner == uid for _, owner in self.attempts) >= MAX_USER_ATTEMPTS
                or len(self.attempts) >= MAX_PROCESS_ATTEMPTS
                or len(self.cooldown) + len(self.active) >= MAX_HISTORY
            ):
                raise MetadataPending('capacity_full')
            self.attempts.append((now, uid))
            try:
                future = submit_with_context(playback_metadata_executor, _refresh_safely, uid, cid)
            except ExecutorSaturatedError:
                self.cooldown[key] = now + COOLDOWN_SECONDS, None
                raise MetadataPending('capacity_full') from None
            self.active[key] = future
            future.add_done_callback(lambda done: self.complete(key, done))
            return future

    def complete(self, key: tuple[str, str], future: Future) -> None:
        with self.lock:
            if self.active.get(key) is not future:
                return
            self.active.pop(key)
            self.cooldown.pop(key, None)
            seconds = COOLDOWN_SECONDS
            try:
                row = future.result()
            except HTTPException as error:
                status = error.status_code if error.status_code in {402, 404} else None
            except Exception:
                status = None
            else:
                if not isinstance(row, _PendingMetadata) and row.get('audio_files'):
                    return
                status = None
                if isinstance(row, _PendingMetadata) and row.reason == 'input_missing':
                    seconds = EMPTY_COOLDOWN_SECONDS
            self.cooldown[key] = time.monotonic() + seconds, status


_coordinator = DemandCoordinator()


def _derive(uid: str, cid: str):
    """Index the row's stored audio; a v3 card owns windows, so index its recordings.

    Listing, privacy checks and the compare-and-swap are cold repair's ``rebuild``.
    """
    from database import conversations, record_projection_rebuild as jobs
    from utils.batch_pipeline.record_projection_rebuild import _wake_v3, rebuild

    row = conversations.get_conversation_raw_snapshot(
        uid,
        cid,
        field_paths=['deleted', 'is_locked', 'recording', 'v3_recording_ids', *ERASED_AUDIO_FIELDS],
        timeout=1,
    )
    if row is None or row.get('deleted'):
        return False
    if any(row.get(field) for field in ('is_locked', *ERASED_AUDIO_FIELDS)):
        return None
    recordings = [rid for rid in row.get('v3_recording_ids') or () if rid != cid]
    targets = recordings or [cid]
    batch = random.sample(targets, min(len(targets), MAX_TARGETS_PER_OPEN))
    results = []
    for target in batch:
        indexed = recordings and conversations.get_conversation_raw_snapshot(
            uid, target, field_paths=['audio_files'], timeout=1
        )
        if indexed and indexed.get('audio_files'):
            # Nothing to list: the card only lacks the planner's pieces.
            result = 'wake_pending' if jobs.preflight_projection(uid, target) else None
        else:
            result = rebuild(uid, target, hold_erased=True)
        # The planner hands a recording's new index to its cards.
        if result in (True, 'wake_pending') and (recordings or row.get('recording')):
            _wake_v3(uid, target)
        results.append(result)
    remaining = len(targets) - len(batch)
    logger.info(
        'event=playback_index_on_read card=%s results=%s remaining=%d',
        bool(recordings),
        [str(result) for result in results],
        remaining,
    )
    if not recordings:
        return results[0]
    return 'no_objects' if not remaining and all(result == 'no_objects' for result in results) else None


def _refresh(uid: str, cid: str):
    from database import conversations, record_projection_rebuild as debt
    from utils.batch_pipeline.record_projection_rebuild import rebuild

    derive = read_derive_enabled()
    version = debt.pending_version(uid, cid)
    # Reuse cold repair's strict discovery, deletion/privacy transaction and CAS.
    # This is metadata only. Existing /urls demand handling builds real artifacts.
    if derive:
        applied = _derive(uid, cid)
    elif version is None:
        applied = None
    elif debt.preflight_projection(uid, cid):
        applied = rebuild(uid, cid)
    else:
        applied = False
    if applied is False:
        raise HTTPException(404, 'Conversation not found')
    row = conversations.get_conversation_raw_snapshot(
        uid, cid, field_paths=['audio_files', 'deleted', 'is_locked'], timeout=1
    )
    if row is None or row.get('deleted'):
        raise HTTPException(404, 'Conversation not found')
    if row.get('is_locked'):
        raise HTTPException(402, 'A paid plan is required to access this conversation.')
    # A background refresh may publish and retire debt after the route's first
    # empty read. Always read back metadata, even if its marker is already gone.
    if not row.get('audio_files') and (derive or version is not None):
        raise MetadataPending('input_missing' if applied == 'no_objects' else 'unavailable')
    if applied is True and version is not None:
        try:
            debt.retire_observed(uid, cid, observed_update_time=version)
        except Exception:
            from utils.observability.fallback import record_fallback

            record_fallback(
                component='audio_merge',
                from_mode='playback_metadata_debt',
                to_mode='durable_repair',
                reason='other',
                outcome='degraded',
            )
    # Incomplete or empty discovery retains debt. Newer marker versions always
    # survive the conditional delete; neither result has producer-token authority.
    return row


def _refresh_safely(uid: str, cid: str):
    try:
        return _refresh(uid, cid)
    except MetadataPending as pending:
        # A pending refresh is an expected route outcome. Return it as a value
        # so submit_with_context does not report it as a failed background task.
        return _PendingMetadata(pending.reason)
    except HTTPException:
        raise
    except Exception:
        # The Future's shared callback must not log private SDK payloads.
        raise HTTPException(503, 'Playback metadata repair is unavailable') from None


def index_in_background(uid: str, conversation: dict) -> Future | None:
    """Start indexing a row that has no player, for its next read. No read waits or fails for this."""
    if not read_derive_enabled() or not derivable(conversation):
        return None
    try:
        return _coordinator.get(uid, conversation['id'])
    except (TimeoutError, HTTPException):
        return None


def refresh_on_open(uid: str, cid: str):
    """Request budget bounds the wait; two workers/zero queue bound late work."""
    future = _coordinator.get(uid, cid)
    try:
        result = future.result(timeout=OPEN_TIMEOUT_SECONDS)
        if isinstance(result, _PendingMetadata):
            raise MetadataPending(result.reason)
        return result
    except MetadataPending:
        raise
    except TimeoutError:
        # Cancellation can stop an unstarted task only. A running leaf retains
        # its single-flight/user/process slot until completion, never a queue.
        future.cancel()
        raise MetadataPending('timeout') from None
    except HTTPException as error:
        if error.status_code in {402, 404}:
            raise
        raise MetadataPending('unavailable') from None
    except Exception:
        raise MetadataPending('unavailable') from None
