"""Bounded disclosure Redis access shared by readers and post-Commit eviction."""

from functools import lru_cache
import os
import time

import redis

from config.firestore_read_levers import lever_percent
from database.redis_connection import create_bounded_redis_client

_retry_at = 0.0


@lru_cache(maxsize=1)
def client():
    return create_bounded_redis_client(0.05)


def available():
    return bool(os.getenv('REDIS_DB_HOST')) and time.monotonic() >= _retry_at


def backoff(error):
    global _retry_at
    if isinstance(error, (redis.RedisError, TimeoutError)):
        _retry_at = time.monotonic() + 5


def key(database, owner):
    return f'disclosure-memo:v1:{database}:{owner}'


def invalidate_disclosure_memo(paths):
    """An eviction can be lost or reordered. Every read still checks the durable revision."""
    if not (lever_percent('disclosure_memo') or lever_percent('disclosure_memo_shadow')):
        return
    if not available() or len(os.getenv('ENCRYPTION_SECRET', '').encode()) < 32:
        return
    try:
        keys = [key(*path.split('/documents/batch_pipeline_privacy/', 1)) for path in paths]
        client().delete(*keys)
    except Exception as error:
        backoff(error)
        raise
