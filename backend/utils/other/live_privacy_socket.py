"""Per-socket, in-memory state of the live privacy lease (SCA-3508 L1).

A live listen or pusher socket owns one ``SocketLease`` and opens ``operation(...)`` around each
storage operation. This module holds only process memory and the mode switches. The one durable
read per operation (``certify``) and the check itself (``consult``) live in
``database.live_privacy_lease``, which documents the full contract.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

from config.policy.batch import cohort_bucket
from config.refactor_modes import default_off

logger = logging.getLogger(__name__)

KILL_SWITCH_ENV = 'LIVE_PRIVACY_LEASE'
SERVE_PERCENT_ENV = 'LIVE_PRIVACY_LEASE_SERVE_PERCENT'
TOMBSTONES_ENV = 'LIVE_PRIVACY_LEASE_TOMBSTONES'
# David, 2026-12-03 (SCA-3508 D2): the live lease age cap is 300 s.
MAX_AGE_SECONDS = 300.0
# A lease-served check must start within this many seconds of the operation's token read.
CERTIFICATE_REUSE_SECONDS = 5.0
_COHORT_SALT = 'live-privacy-lease'
_MODES = frozenset({'off', 'shadow', 'on'})

OPERATIONS = frozenset({'listen_archive_pack', 'pusher_pcm_window', 'pusher_upload_batch'})


def _warn_once(raw: str, _seen: set[str] = set()) -> None:
    if raw not in _seen:
        _seen.add(raw)
        logger.warning('event=config_value_unrecognized name=%s', KILL_SWITCH_ENV)


def lease_mode() -> str:
    """off|shadow|on. Unset and unknown values are off."""
    raw = os.environ.get(KILL_SWITCH_ENV, '').strip().lower()
    if raw in _MODES:
        return raw
    if raw:
        _warn_once(raw)
    return 'off'


def _serve_percent() -> float:
    try:
        return min(100.0, max(0.0, float(os.environ.get(SERVE_PERCENT_ENV, '0'))))
    except ValueError:
        return 0.0


def _serves(uid: str) -> bool:
    percent = _serve_percent()
    return percent >= 100.0 or (percent > 0.0 and cohort_bucket(uid, _COHORT_SALT) < percent)


def tombstones_serve() -> bool:
    return default_off(TOMBSTONES_ENV)


def clock() -> float:
    return time.monotonic()


class _Entry:
    __slots__ = ('certificate', 'started', 'keys')

    def __init__(self, certificate: tuple, started: float):
        self.certificate = certificate
        self.started = started
        self.keys: set[str] = set()


class SocketLease:
    """Owned by one socket for one owner. Never shared across sockets or owners."""

    def __init__(self, uid: str):
        self.uid = uid
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}  # plane -> entry

    @contextmanager
    def operation(self, operation: str) -> Iterator[None]:
        """Scope one live operation. Blocking calls made inside inherit it through run_blocking."""
        mode = lease_mode()
        if mode == 'off' or operation not in OPERATIONS:
            yield
            return
        token = _ACTIVE.set(_Operation(self, operation, mode == 'on' and _serves(self.uid)))
        try:
            yield
        finally:
            _ACTIVE.reset(token)

    def lookup(self, plane: str, certificate: tuple | None, key: str, now: float) -> str:
        with self._lock:
            entry = self._entries.get(plane)
            if certificate is None:
                return 'miss_unavailable'
            if entry is None:
                return 'miss_empty'
            if entry.certificate != certificate:
                return 'miss_token'
            if now - entry.started > MAX_AGE_SECONDS:
                return 'miss_expired'
            if key not in entry.keys:
                return 'miss_scope'
            return 'lease_allow'

    def mint(self, plane: str, certificate: tuple, started: float, key: str, now: float) -> None:
        with self._lock:
            entry = self._entries.get(plane)
            if entry is None or entry.certificate != certificate or now - entry.started > MAX_AGE_SECONDS:
                # A new entry ages from this operation's token read, which preceded the live read.
                entry = _Entry(certificate, started)
                self._entries[plane] = entry
            if len(entry.keys) < 256:
                entry.keys.add(key)


class _Operation:
    def __init__(self, lease: SocketLease, operation: str, serve: bool):
        self.lease = lease
        self.operation = operation
        self.serve = serve
        self._lock = threading.Lock()
        self._certificates: dict[str, tuple[tuple | None, float]] = {}

    def certificate(self, client: Any, plane: str) -> tuple[tuple | None, float]:
        # One token read per operation, reusable for CERTIFICATE_REUSE_SECONDS from the start of
        # that read. A check later than that (a slow upload, a retry loop) reads the token again,
        # so every lease-served check is at most that far behind a token read.
        with self._lock:
            cached = self._certificates.get(plane)
            if cached is None or clock() - cached[1] > CERTIFICATE_REUSE_SECONDS:
                from database.live_privacy_lease import certify

                cached = certify(self.lease.uid, client, plane, self.operation)
                if cached[0] is not None and clock() - cached[1] > CERTIFICATE_REUSE_SECONDS:
                    # A token read slower than the reuse window may predate a revocation that
                    # committed while it was in flight: no accept and no mint (panel F1).
                    cached = (None, cached[1])
                self._certificates[plane] = cached
            return cached


_ACTIVE: ContextVar[_Operation | None] = ContextVar('live_privacy_lease_operation', default=None)
_BEFORE_WRITE: ContextVar[bool] = ContextVar('live_privacy_lease_before_write', default=False)


@contextmanager
def before_write() -> Iterator[None]:
    """Mark a tombstone check that runs before its write, so the lease may answer it."""
    token = _BEFORE_WRITE.set(True)
    try:
        yield
    finally:
        _BEFORE_WRITE.reset(token)


def before_write_active() -> bool:
    return _BEFORE_WRITE.get()


def active_operation() -> _Operation | None:
    return _ACTIVE.get()
