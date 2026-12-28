"""Uploads and jobs at Soniox that still have to be deleted, kept in Redis so that they outlive this server.

A sorted set of API paths, scored with the time from which any server may delete them. A path stays until Soniox
confirms the deletion. The ids are random and name no person, and nothing else about a recording is kept here.
"""

import time
from typing import Iterable

from database import redis_db

KEY = 'soniox:batch:leftovers'
IN_USE_SECONDS = 600  # Longer than any call: until then the call that made it deletes it.
RETRY_SECONDS = 60


def remember(path: str, seconds: int = IN_USE_SECONDS) -> None:
    redis_db.r.zadd(KEY, {path: time.time() + seconds})


def take(limit: int) -> list[str]:
    """Paths that are due. They come back after a minute, unless ``forget`` follows."""
    now = time.time()
    due = [
        path.decode() if isinstance(path, bytes) else path
        for path in redis_db.r.zrangebyscore(KEY, '-inf', now, start=0, num=limit)
    ]
    if due:
        redis_db.r.zadd(KEY, {path: now + RETRY_SECONDS for path in due}, xx=True)
    return due


def forget(paths: Iterable[str]) -> None:
    if paths := list(paths):
        redis_db.r.zrem(KEY, *paths)
