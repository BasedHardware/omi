"""Beta client marker: which owners run a TestFlight app that calls the beta-only routes.

A beta app calls ``/v1/conversations/live`` and the retired ``/v1/episodes`` routes
at startup. Each call leaves a sticky Redis marker (``episodes:client_seen:{uid}``,
TTL ``CLIENT_SEEN_TTL_SECONDS``; the key predates the Episodes retirement and is
kept so existing markers stay valid). v3 beta-stage admission and the per-window
speaker evidence cohort read it.

The marker is rewritten at most once per ``CLIENT_SEEN_REFRESH_SECONDS`` per
uid: an in-process memo skips Redis entirely between refreshes, and on a memo
miss the marker's remaining TTL shows whether another replica already refreshed
it this hour. Reads fail closed (no marker); writes never raise.
"""

from __future__ import annotations

import threading
import time
from typing import Optional

from database import episodes_client_seen as marker_db

# A beta app calls the marker routes at startup and while a live surface is on
# screen; the marker it leaves lives this long without another call.
CLIENT_SEEN_TTL_SECONDS = 14 * 24 * 60 * 60
# The marker is rewritten at most this often per uid, so polling is not a write.
CLIENT_SEEN_REFRESH_SECONDS = 60 * 60

_MEMO_MAX = 50_000
_memo: dict[str, float] = {}
_memo_lock = threading.Lock()

# The answer changes rarely (an install, a 14-day expiry), so each process keeps it briefly
# instead of reading Redis each time; an app that just started calling is seen within this window.
SEEN_CACHE_SECONDS = 120
_seen_cache: dict[str, tuple[bool, float]] = {}


def _claim(uid: str, wall: float) -> bool:
    """True when this process should consider a refresh now; records the attempt."""
    with _memo_lock:
        last = _memo.get(uid)
        if last is not None and wall - last < CLIENT_SEEN_REFRESH_SECONDS:
            return False
        _memo[uid] = wall
        if len(_memo) > _MEMO_MAX:
            stale = [key for key, seen in _memo.items() if wall - seen >= CLIENT_SEEN_REFRESH_SECONDS]
            for key in stale:
                del _memo[key]
            if len(_memo) > _MEMO_MAX:
                _memo.clear()
                _memo[uid] = wall
        return True


def _release(uid: str) -> None:
    with _memo_lock:
        _memo.pop(uid, None)


def note_client_seen(uid: str, *, now: Optional[float] = None) -> bool:
    """Records that ``uid``'s beta app called a marker route. Returns True only when it wrote."""
    if not uid:
        return False
    wall = time.time() if now is None else now
    with _memo_lock:
        # This process just saw the app: its own live work need not wait out the read cache.
        _seen_cache[uid] = (True, wall)
    if not _claim(uid, wall):
        return False
    remaining = marker_db.get_client_seen_ttl(uid)
    if remaining is not None and remaining > CLIENT_SEEN_TTL_SECONDS - CLIENT_SEEN_REFRESH_SECONDS:
        return False
    if marker_db.set_client_seen(uid, CLIENT_SEEN_TTL_SECONDS):
        return True
    # The write did not land: let the next call retry instead of waiting out the memo.
    _release(uid)
    return False


def client_seen(uid: str) -> bool:
    """True when ``uid``'s beta app called a marker route within the marker TTL. Blocking (Redis)."""
    return bool(uid) and marker_db.has_client_seen(uid)


def client_seen_cached(uid: str, *, now: Optional[float] = None) -> bool:
    """``client_seen`` behind a short per-process cache. Blocking (Redis) on a miss."""
    if not uid:
        return False
    wall = time.time() if now is None else now
    with _memo_lock:
        cached = _seen_cache.get(uid)
    if cached is not None and wall - cached[1] < SEEN_CACHE_SECONDS:
        return cached[0]
    seen = client_seen(uid)
    with _memo_lock:
        _seen_cache[uid] = (seen, wall)
        if len(_seen_cache) > _MEMO_MAX:
            _seen_cache.clear()
            _seen_cache[uid] = (seen, wall)
    return seen


def reset_for_tests() -> None:
    with _memo_lock:
        _memo.clear()
        _seen_cache.clear()
