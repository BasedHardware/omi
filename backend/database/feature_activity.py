"""Per-owner activity markers in Redis: one key per (uid, feature) with a TTL.

``users:{uid}:active:{feature}`` lives for the activity window after the last
mark. ``feature_activity:markers_since`` holds the epoch second of the first
mark ever written and never expires; a gate trusts a missing marker only once
markers have been written for a whole window. Errors propagate to the caller.
"""

from __future__ import annotations

import time
from typing import Any, Iterable, Optional

import database.redis_db as redis_db

MARKERS_SINCE_KEY = 'feature_activity:markers_since'


def _key(uid: str, feature: str) -> str:
    return f'users:{uid}:active:{feature}'


def mark(uid: str, feature: str, ttl_seconds: int, *, client: Any = None) -> None:
    pipe = (client or redis_db.r).pipeline(transaction=False)
    pipe.set(_key(uid, feature), '1', ex=ttl_seconds)
    pipe.set(MARKERS_SINCE_KEY, str(int(time.time())), nx=True)
    pipe.execute()


def read(uid: str, features: Iterable[str], *, client: Any = None) -> tuple[Optional[int], bool]:
    """Return (markers_since epoch or None, whether any feature is marked) in one round trip."""
    keys = [MARKERS_SINCE_KEY, *(_key(uid, feature) for feature in features)]
    values = (client or redis_db.r).mget(keys)
    if not isinstance(values, (list, tuple)) or len(values) != len(keys):
        raise ValueError('malformed MGET reply')
    since_raw = values[0]
    since = int(since_raw) if since_raw is not None else None
    return since, any(value is not None for value in values[1:])
