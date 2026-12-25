"""Process-cached global privacy epoch (SCA-3508).

``batch_pipeline_privacy_global/epoch`` holds ``{value: <random uuid4 hex>, frozen: bool}``.
Operations rotate ``value`` (and set ``frozen``) around any privacy edit that bypasses the
fenced writer: a Firebase console or gcloud edit, an import, or a PITR restore. A reuse
certificate stamped with an older value is dead once a process sees the new one.

- Each process caches what it read for at most ``CACHE_SECONDS``.
- A missing document, a wrong type or ``frozen: true`` means no reuse: ``current`` returns None.
- An unreadable document means no reuse for ``UNREADABLE_SECONDS``, then a retry. A
  last-known value is never served past its cache window.

Runbook: freeze (new value + ``frozen: true``), wait ``CACHE_SECONDS`` for convergence, edit,
then write another new value with ``frozen: false``.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from prometheus_client import Gauge

EPOCH_COLLECTION = 'batch_pipeline_privacy_global'
EPOCH_DOCUMENT = 'epoch'
CACHE_SECONDS = 60.0
UNREADABLE_SECONDS = 5.0

# Wall-clock second until which this process may still accept or mint reuse under an epoch value
# it has read (0 once it has read a frozen, missing or unreadable epoch). Freeze runbook: proceed
# with an unfenced edit only once now > max over every serving pod + CERTIFICATE_REUSE_SECONDS,
# and the pods reporting the series match the serving pod count.
REUSE_ALLOWED_UNTIL = Gauge(
    'privacy_global_epoch_reuse_allowed_until_seconds',
    'Unix time until which this process may reuse privacy authority under the global epoch',
    multiprocess_mode='livemax',
)
_lock = threading.Lock()
_seq = 0
# plane -> (value or None, valid_until monotonic, read sequence)
_cache: dict[str, tuple[str | None, float, int]] = {}
# Wall-clock bounds the gauge publishes: reads still in flight, and cached allowing values.
_inflight: dict[int, float] = {}
_allowed: dict[str, float] = {}


def _clock() -> float:
    return time.monotonic()


def _publish_locked() -> None:
    try:
        REUSE_ALLOWED_UNTIL.set(max([0.0, *_inflight.values(), *_allowed.values()]))
    except Exception:
        pass  # Instrumentation cannot change the decision.


def _parse(snapshot: Any) -> str | None:
    if not getattr(snapshot, 'exists', False):
        return None
    data = snapshot.to_dict() or {}
    value, frozen = data.get('value'), data.get('frozen')
    if not isinstance(value, str) or not value or type(frozen) is not bool or frozen:
        return None
    return value


def read_epoch(client: Any) -> str | None:
    """One durable read of the epoch document; None when reuse is not allowed."""
    return _parse(client.collection(EPOCH_COLLECTION).document(EPOCH_DOCUMENT).get())


def current(client: Any, plane: str) -> str | None:
    """The epoch value reuse may be stamped with, or None (no accept, no mint).

    Refreshes are sequence-fenced: a read that started earlier never replaces a result from a
    read that started later (a stalled pre-freeze read cannot overwrite a frozen one). While a
    read is in flight, the gauge already covers the validity it could grant, and a reply that
    lands after its own window never authorizes.
    """
    global _seq
    with _lock:
        cached = _cache.get(plane)
        if cached is not None and _clock() < cached[1]:
            return cached[0]
        _seq += 1
        seq = _seq
        started = _clock()
        _inflight[seq] = time.time() + CACHE_SECONDS
        _publish_locked()
    try:
        value = read_epoch(client)
        # The window starts before the read, so a slow reply cannot extend it.
        until = started + CACHE_SECONDS
    except Exception:
        value, until = None, _clock() + UNREADABLE_SECONDS
    with _lock:
        _inflight.pop(seq, None)
        if value is not None and _clock() >= until:
            value = None  # Landed after its own window.
        newer = _cache.get(plane)
        if newer is not None and newer[2] > seq:
            _publish_locked()
            return newer[0] if _clock() < newer[1] else None
        if len(_cache) >= 8:
            _cache.clear()
            _allowed.clear()
        _cache[plane] = (value, until, seq)
        if value is not None:
            _allowed[plane] = time.time() + (until - _clock())
        else:
            _allowed.pop(plane, None)
        _publish_locked()
    return value


def reset_for_tests() -> None:
    with _lock:
        _cache.clear()
        _inflight.clear()
        _allowed.clear()
