"""A short-lived, write-fenced, process-local cache of one conversation's prepared read (Margin 50 W2D).

Opening a conversation fans out into several display GETs (detail, photos, transcripts, recording, share
recipients, analytics) that each re-read and re-decrypt the same ``users/{uid}/conversations/{cid}`` document
(plus its photos query) within a second or two. ``database.conversations.get_conversation(..., cache=True)`` serves
those repeats from here. Only read-only display routes opt in; every validation before a write, every status poll
and every non-route caller reads Firestore as before.

Correctness rules:

* Never a shared mutable: the stored value is a deep copy, and every hit returns a fresh deep copy.
* Fenced by this process's own writes: ``database.firestore_write_probe`` calls ``fence_writes`` with every Commit
  and BatchWrite request before the RPC is sent and again after it returns (or raises), for any document at or under
  ``users/{uid}/conversations/{cid}``. A read that started before a fence never stores its result, so a read that
  raced a local write cannot repopulate the entry with the old document.
* Bounded staleness for writes made by other processes: ``CONVERSATIONS_V1_READ_CACHE_TTL_SECONDS`` (default 5,
  clamped to 0..15; 0 turns the cache off), and at most ``MAX_ENTRIES`` entries, least recently used evicted first.
* ``CONVERSATIONS_V1_READ_CACHE`` is the kill switch (on unless off), read per call. Without the write probe
  installed (``FIRESTORE_WRITE_PROBE_ENABLED=false``) there is no fence, so the cache is off too.

The detail open (``GET /v1/conversations/{id}``) only fills: it always reads Firestore, because it may enrich or
hand off recovery from the row, and leaves a fresh entry for the sub-resource GETs the app sends next.

``omi_conversation_read_cache_total{result}`` counts ``hit``, ``miss`` (read Firestore and stored), ``fenced`` (read
Firestore, a write raced it, nothing stored) and ``off`` (an opted-in read with the cache disabled).
"""

from __future__ import annotations

import copy
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Iterable, Optional

from prometheus_client import Counter

ENV = 'CONVERSATIONS_V1_READ_CACHE'
TTL_ENV = 'CONVERSATIONS_V1_READ_CACHE_TTL_SECONDS'
DEFAULT_TTL_SECONDS = 5.0
MAX_TTL_SECONDS = 15.0
MAX_ENTRIES = 4096
# Keys fenced recently, so a read that began before a fence on its key never stores. Older fences fold into
# ``_fence_floor``, which then refuses every read that began before them (conservative, never stale).
MAX_FENCES = 8192

READS = Counter(
    'omi_conversation_read_cache_total',
    'Opted-in display reads of one conversation by whether the process-local read cache served them: hit, miss '
    '(read and stored), fenced (a local write raced the read; not stored) or off (cache disabled).',
    ['result'],
)

Key = tuple[str, str]

_lock = threading.Lock()
_entries: 'OrderedDict[Key, tuple[float, dict]]' = OrderedDict()
_fences: 'OrderedDict[Key, int]' = OrderedDict()
_fence_floor = 0
_sequence = 0


def ttl_seconds() -> float:
    try:
        value = float(os.getenv(TTL_ENV, DEFAULT_TTL_SECONDS))
    except ValueError:
        return DEFAULT_TTL_SECONDS
    if value != value:  # NaN
        return DEFAULT_TTL_SECONDS
    return max(0.0, min(MAX_TTL_SECONDS, value))


def enabled() -> bool:
    if os.getenv(ENV, 'on').strip().lower() in {'off', 'false', '0', 'no'} or ttl_seconds() <= 0:
        return False
    from database.firestore_write_probe import probe_installed

    return probe_installed()


def _count(result: str) -> None:
    try:
        READS.labels(result).inc()
    except Exception:
        pass


def begin(uid: str, conversation_id: str, *, consume: bool = True) -> tuple[Optional[dict], Optional[int]]:
    """``(copy, None)`` on a hit. ``(None, token)`` on a miss: pass the token to ``store`` after reading.
    ``(None, None)`` when the cache is off: read and do not store. ``consume=False`` (a fill-only reader, such as
    the detail open, which must act on a fresh row) never hits: it reads Firestore and refreshes the entry."""
    if not enabled():
        _count('off')
        return None, None
    key = (uid, conversation_id)
    now = time.monotonic()
    with _lock:
        if not consume:
            return None, _sequence
        entry = _entries.get(key)
        if entry is not None:
            if entry[0] > now:
                _entries.move_to_end(key)
                value = entry[1]
            else:
                del _entries[key]
                value = None
        else:
            value = None
        token = _sequence
    if value is not None:
        _count('hit')
        return copy.deepcopy(value), None
    return None, token


def store(uid: str, conversation_id: str, token: Optional[int], value: Any) -> None:
    """Keep a deep copy of ``value`` unless a write to this conversation was fenced after ``token``."""
    if token is None:
        return
    if not isinstance(value, dict):
        return  # a missing conversation is never cached: it may be created a moment later
    key = (uid, conversation_id)
    snapshot = copy.deepcopy(value)
    expires = time.monotonic() + ttl_seconds()
    with _lock:
        fenced_at = _fences.get(key, _fence_floor)
        if fenced_at > token:
            fenced = True
        else:
            fenced = False
            _entries[key] = (expires, snapshot)
            _entries.move_to_end(key)
            while len(_entries) > MAX_ENTRIES:
                _entries.popitem(last=False)
    _count('fenced' if fenced else 'miss')


def _conversation_key(parts: tuple[str, ...]) -> Optional[Key]:
    if len(parts) >= 4 and parts[0] == 'users' and parts[2] == 'conversations' and parts[1] and parts[3]:
        return parts[1], parts[3]
    return None


def fence(keys: Iterable[Key], *, everything: bool = False) -> None:
    """Drop the entries for ``keys`` (all entries with ``everything``) and refuse any read that began earlier."""
    global _sequence, _fence_floor
    with _lock:
        _sequence += 1
        if everything:
            _entries.clear()
            _fences.clear()
            _fence_floor = _sequence
            return
        for key in keys:
            _entries.pop(key, None)
            _fences[key] = _sequence
            _fences.move_to_end(key)
        while len(_fences) > MAX_FENCES:
            _, sequence = _fences.popitem(last=False)
            _fence_floor = max(_fence_floor, sequence)


def fence_writes(writes: Iterable[Any]) -> None:
    """Fence every conversation a Commit or BatchWrite request touches. Never raises; on any doubt, fence all."""
    try:
        if not _entries and not _fences and _sequence == 0 and not enabled():
            return  # a process that never enabled the cache pays nothing per commit
        from database.firestore_write_probe import write_op

        keys = []
        for write in writes:
            op, _, parts = write_op(write)
            if op == 'unknown' or not parts:
                fence((), everything=True)
                return
            key = _conversation_key(parts)
            if key is not None:
                keys.append(key)
        if keys:
            fence(keys)
    except Exception:
        try:
            fence((), everything=True)
        except Exception:
            pass


def clear() -> None:
    """Tests: forget every entry and fence."""
    global _sequence, _fence_floor
    with _lock:
        _entries.clear()
        _fences.clear()
        _sequence = 0
        _fence_floor = 0
