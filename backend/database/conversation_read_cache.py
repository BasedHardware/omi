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
* Fenced across instances by the conversation's Redis epoch (``database.conversation_epoch``, SCA-6366), which
  every reviewed existence/status writer bumps (user delete, discard, status transition, merge, sync, v3
  projection, finalization): the epoch is read before the Firestore fill and again on every hit, and a hit is
  served only when it is unchanged with no writer pending. Any Redis doubt reads Firestore and stores nothing.
* Bounded staleness for any other writer in another process: ``CONVERSATIONS_V1_READ_CACHE_TTL_SECONDS`` (default
  5, clamped to 0..15; 0 turns the cache off), and at most ``MAX_ENTRIES`` entries, least recently used first.
* ``CONVERSATIONS_V1_READ_CACHE`` is the kill switch (on unless off), read per call. Without the write probe
  installed (``FIRESTORE_WRITE_PROBE_ENABLED=false``) there is no fence, so the cache is off too.

The detail open (``GET /v1/conversations/{id}``) only fills: it always reads Firestore, because it may enrich or
hand off recovery from the row, and leaves a fresh entry for the sub-resource GETs the app sends next.

``omi_conversation_read_cache_total{result}`` counts ``hit``, ``miss`` (read Firestore and stored), ``fenced`` (read
Firestore, a write raced it, nothing stored), ``unfenced`` (the epoch was unreadable or a writer pending: read
Firestore, nothing stored) and ``off`` (an opted-in read with the cache disabled). A hit's epoch check costs one
Redis round trip in place of a Firestore document read and its photos query.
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
    '(read and stored), fenced (a local write raced the read; not stored), unfenced (epoch unreadable or a writer '
    'pending; not stored) or off (cache disabled).',
    ['result'],
)

Key = tuple[str, str]

_lock = threading.Lock()
_entries: 'OrderedDict[Key, tuple[float, str, dict]]' = OrderedDict()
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


Token = tuple[int, str]


def _epoch(uid: str, conversation_id: str) -> Optional[str]:
    """The conversation's cross-instance epoch (``database.conversation_epoch``, SCA-6366): one Redis round trip.
    ``None`` when a writer is pending or Redis failed: never cacheable. A missing key is recreated by ``observe``
    with a fresh nonce, which is a valid baseline: every later bump or eviction changes the value."""
    try:
        from database.conversation_epoch import observe

        seen = observe(uid, conversation_id)
    except Exception:
        return None
    if seen.error or seen.pending or not seen.value:
        return None
    return seen.value


def begin(uid: str, conversation_id: str, *, consume: bool = True) -> tuple[Optional[dict], Optional[Token]]:
    """``(copy, None)`` on a hit. ``(None, token)`` on a miss: pass the token to ``store`` after reading.
    ``(None, None)`` when the cache is off or the epoch is unreadable: read and do not store. ``consume=False`` (a
    fill-only reader, such as the detail open, which must act on a fresh row) never hits: it reads Firestore and
    refreshes the entry. A hit is served only while the conversation's epoch still equals the one read before its
    fill, so a delete, discard, status transition, merge, sync or v3 projection on any instance ends it."""
    if not enabled():
        _count('off')
        return None, None
    key = (uid, conversation_id)
    with _lock:
        sequence = _sequence
    epoch = _epoch(uid, conversation_id)
    if epoch is None:
        _count('unfenced')
        return None, None
    if not consume:
        return None, (sequence, epoch)
    now = time.monotonic()
    value = None
    with _lock:
        entry = _entries.get(key)
        if entry is not None:
            expires, stored_epoch, stored = entry
            if expires > now and stored_epoch == epoch:
                _entries.move_to_end(key)
                value = stored
            else:
                del _entries[key]
    if value is not None:
        _count('hit')
        return copy.deepcopy(value), None
    return None, (sequence, epoch)


def store(uid: str, conversation_id: str, token: Optional[Token], value: Any) -> None:
    """Keep a deep copy of ``value`` unless a write to this conversation was fenced after ``token``."""
    if token is None:
        return
    if not isinstance(value, dict):
        return  # a missing conversation is never cached: it may be created a moment later
    sequence, epoch = token
    key = (uid, conversation_id)
    snapshot = copy.deepcopy(value)
    expires = time.monotonic() + ttl_seconds()
    with _lock:
        fenced_at = _fences.get(key, _fence_floor)
        if fenced_at > sequence:
            fenced = True
        else:
            fenced = False
            _entries[key] = (expires, epoch, snapshot)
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
