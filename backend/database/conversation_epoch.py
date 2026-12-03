"""Redis epoch hint for a live conversation row (SCA-6366). Never authoritative.

A writer that can change a row a listen socket may hold (existence, ``status``,
closed flags, the producer token, the calendar window) wraps its commit in
:func:`bump_conversation_epoch`. The bump runs twice and never inside a retried
transaction function:

- pre: add this commit's token to the pending set (``PX`` 60 s) and increment the epoch counter;
- post (``finally``, committed or not): increment the counter and remove only this commit's token;
- mark: a row the writer learns only from its commit gets a counter increment.

Pending is a set of per-commit tokens, not a count, so overlapping writers cannot
release each other: a writer whose pre-bump was lost, or whose commit outlived the
pending TTL, removes nothing but its own token.

The epoch value is ``"{nonce}:{counter}"``. A Lua script creates a missing key
with a fresh nonce, so eviction, flush or restore shows up as a different value.
The socket (:func:`observe`) reads both keys in one pipelined round trip
(``GET`` and ``SCARD``) before its Firestore read and treats any difference, a missing key, a pending writer or an
error as "re-read". Every failure is caught and counted; a bump never fails the
write it wraps, and the epoch never gates a write.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Iterable, Iterator

from prometheus_client import Counter, Histogram

from config import listen_lifecycle_epoch as config
from database.redis_connection import create_bounded_redis_client
from utils.metric_collectors import reuse_or_create
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)


class EpochWriter(StrEnum):
    """Closed label set: one member per reviewed writer family (scripts/check_listen_epoch_writers.py)."""

    FINALIZATION_ADMISSION = 'finalization_admission'
    FINALIZATION_JOB = 'finalization_job'
    STATUS_TRANSITION = 'status_transition'
    SERVER_BATCH_CAPTURE = 'server_batch_capture'
    SERVER_BATCH_AUDIO_CLOSE = 'server_batch_audio_close'
    PRODUCER_CLAIM = 'producer_claim'
    PRODUCER_DISCONNECT = 'producer_disconnect'
    PRODUCER_END_HOLD = 'producer_end_hold'
    USER_DELETE = 'user_delete'
    EMPTY_DELETE = 'empty_delete'
    DISCARD = 'discard'
    TERMINAL_REPAIR = 'terminal_repair'
    V3_PROJECTION = 'v3_projection'
    SYNC = 'sync'
    MERGE = 'merge'
    CALENDAR_CONTEXT = 'calendar_context'


BUMP_TOTAL = reuse_or_create(
    Counter,
    'omi_listen_epoch_bump_total',
    'Listen conversation epoch bumps by writer family, phase (pre/post) and outcome',
    ['writer', 'phase', 'outcome'],
)
COMMIT_SECONDS = reuse_or_create(
    Histogram,
    'omi_listen_epoch_commit_seconds',
    'Seconds from a writer pre-bump to its post-bump (must stay well under the pending TTL)',
    ['writer'],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60, 120),
)
PROBE_TOTAL = reuse_or_create(
    Counter,
    'omi_listen_epoch_probe_total',
    'Per-pod Redis write probe outcomes; a failure returns the pod to the 5 s poll',
    ['outcome'],
)

_BUMP_SCRIPT = """
local value = redis.call('GET', KEYS[1])
local nonce, counter = nil, nil
if value then nonce, counter = string.match(value, '^(%w+):(%d+)$') end
if not nonce then
  nonce = ARGV[1]
  counter = 0
end
counter = tonumber(counter) + 1
redis.call('SET', KEYS[1], nonce .. ':' .. counter, 'EX', tonumber(ARGV[2]))
if ARGV[3] == 'pre' then
  redis.call('SADD', KEYS[2], ARGV[5])
  redis.call('PEXPIRE', KEYS[2], tonumber(ARGV[4]))
elseif ARGV[3] == 'post' then
  redis.call('SREM', KEYS[2], ARGV[5])
end
return counter
"""

_client_lock = threading.Lock()
_client: Any = None
_script: Any = None


def _redis() -> Any:
    global _client, _script
    if _client is None:
        with _client_lock:
            if _client is None:
                client = create_bounded_redis_client(config.REDIS_TIMEOUT_SECONDS)
                _script = client.register_script(_BUMP_SCRIPT)
                _client = client
    return _client


def _bump_script() -> Any:
    _redis()
    return _script


def epoch_key(uid: str, conversation_id: str) -> str:
    return f'listen:conv_epoch:{uid}:{conversation_id}'


def pending_key(uid: str, conversation_id: str) -> str:
    return f'listen:conv_epoch_pending:{uid}:{conversation_id}'


def _nonce() -> str:
    return uuid.uuid4().hex


def _decode(value: Any) -> str | None:
    if value is None:
        return None
    return value.decode() if isinstance(value, bytes) else str(value)


def _bump(uid: str, conversation_id: str, writer: EpochWriter, phase: str, token: str) -> None:
    try:
        _bump_script()(
            keys=[epoch_key(uid, conversation_id), pending_key(uid, conversation_id)],
            args=[_nonce(), config.EPOCH_TTL_SECONDS, phase, config.PENDING_MILLISECONDS, token],
        )
        bumped = True
    except Exception:  # noqa: BLE001 - a hint must never fail the write it wraps
        bumped = False
        # The write proceeds unhinted; the socket's 30 s fallback read bounds the delay.
        record_fallback(
            component='firestore_read',
            from_mode='listen_epoch_bump',
            to_mode='listen_epoch_fallback_read',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
    BUMP_TOTAL.labels(writer=writer.value, phase=phase, outcome='ok' if bumped else 'error').inc()


class EpochBump:
    """Rows known only once the commit returns join the post-bump through :meth:`add`."""

    def __init__(self, uid: str | None, conversation_ids: Iterable[str | None]) -> None:
        self.uid = uid
        self.token = _nonce()  # this commit's pending-set member
        self.pre: list[str] = _ids(conversation_ids)
        self.post: list[str] = list(self.pre)

    def add(self, *conversation_ids: str | None) -> None:
        for cid in _ids(conversation_ids):
            if cid not in self.post:
                self.post.append(cid)

    def bind_uid(self, uid: str | None) -> None:
        """For writers that learn the owner inside the commit (it is immutable on the row)."""
        if not self.uid and uid:
            self.uid = uid


def _ids(conversation_ids: Iterable[str | None]) -> list[str]:
    return [cid for cid in dict.fromkeys(conversation_ids) if isinstance(cid, str) and cid]


@contextmanager
def bump_conversation_epochs(
    uid: str | None, conversation_ids: Iterable[str | None], *, writer: EpochWriter
) -> Iterator[EpochBump]:
    """Wrap one commit that can change live rows. Keep it outside the transaction function."""
    handle = EpochBump(uid, conversation_ids)
    if not config.writers_bump():
        yield handle
        return
    started = time.monotonic()
    if handle.uid:
        for cid in handle.pre:
            _bump(handle.uid, cid, writer, 'pre', handle.token)
    try:
        yield handle
    finally:
        if handle.uid:
            for cid in handle.post:
                # A row first known after the commit had no pending mark to release.
                _bump(handle.uid, cid, writer, 'post' if cid in handle.pre else 'mark', handle.token)
        if handle.pre:
            COMMIT_SECONDS.labels(writer=writer.value).observe(time.monotonic() - started)


@contextmanager
def bump_conversation_epoch(
    uid: str | None, conversation_id: str | None, *, writer: EpochWriter
) -> Iterator[EpochBump]:
    """Wrap one commit that can change a live row; see the module docstring."""
    with bump_conversation_epochs(uid, [conversation_id], writer=writer) as handle:
        yield handle


@dataclass(frozen=True)
class EpochObservation:
    """One socket-side read of the epoch. ``value`` is what the next read compares against."""

    value: str | None
    pending: bool = False
    missing: bool = False
    error: bool = False
    pod_degraded: bool = False


def observe(uid: str, conversation_id: str) -> EpochObservation:
    """``GET`` epoch and ``SCARD`` pending in one round trip; recreate a missing epoch (``SET NX``)."""
    key = epoch_key(uid, conversation_id)
    try:
        client = _redis()
        pipe = client.pipeline(transaction=False)
        pipe.get(key)
        pipe.scard(pending_key(uid, conversation_id))
        value, pending = pipe.execute()
        missing = value is None
        if missing:
            pipe = client.pipeline(transaction=False)
            pipe.set(key, f'{_nonce()}:0', ex=config.EPOCH_TTL_SECONDS, nx=True)
            pipe.get(key)
            _, value = pipe.execute()
        return EpochObservation(value=_decode(value), pending=bool(pending), missing=missing)
    except Exception as error:  # noqa: BLE001 - an unreadable hint means "re-read"
        # Counted per socket as omi_listen_epoch_reread_total{reason="error"}; the pod probe records the fallback.
        logger.debug('event=listen_epoch_observe outcome=error type=%s', type(error).__name__)
        return EpochObservation(value=None, error=True)


class _PodProbe:
    """Process-wide write probe; a Redis that serves reads but refuses writes must not look quiet."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._checked_at = float('-inf')
        self._degraded_until = float('-inf')

    def reset(self) -> None:
        with self._lock:
            self._checked_at = float('-inf')
            self._degraded_until = float('-inf')

    def degraded(self, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            due = now - self._checked_at >= config.POLL_SECONDS
            if due:
                self._checked_at = now
        if due:
            try:
                _redis().set(f'listen:epoch_probe:{_pod_name()}', '1', ex=config.PROBE_TTL_SECONDS)
                PROBE_TOTAL.labels(outcome='ok').inc()
            except Exception:  # noqa: BLE001
                PROBE_TOTAL.labels(outcome='error').inc()
                record_fallback(
                    component='firestore_read',
                    from_mode='listen_epoch',
                    to_mode='listen_lifecycle_poll',
                    reason='unavailable',
                    outcome='degraded',
                    log=logger,
                )
                with self._lock:
                    self._degraded_until = now + config.DEGRADE_SECONDS
        with self._lock:
            return now < self._degraded_until


POD_PROBE = _PodProbe()


def _pod_name() -> str:
    return os.getenv('HOSTNAME') or socket.gethostname() or 'unknown'


def tick(uid: str, conversation_id: str) -> EpochObservation:
    """One executor hop per lifecycle iteration: the pod probe, then the observation."""
    degraded = POD_PROBE.degraded()
    observation = observe(uid, conversation_id)
    if not degraded:
        return observation
    return EpochObservation(
        value=observation.value,
        pending=observation.pending,
        missing=observation.missing,
        error=observation.error,
        pod_degraded=True,
    )
