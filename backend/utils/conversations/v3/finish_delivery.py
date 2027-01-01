"""Small shared transport for Finish route markers. No dependency on notes generation."""

import hashlib
from functools import lru_cache

from prometheus_client import Counter

from config.refactor_modes import default_on
from utils.sync.stage import redis_key

TTL = 3600
EVENTS = Counter('omi_conversations_v3_finish_stream_events', 'Finish subscription outcomes', ['outcome'])


def enabled():
    return default_on('OMI_FINISH_STREAM')


@lru_cache(maxsize=1)
def client():
    from database.redis_connection import create_bounded_redis_client

    return create_bounded_redis_client(0.3)


def key(uid, value):
    digest = hashlib.sha256(f'{uid}:{value}'.encode()).hexdigest()
    return redis_key('finish_stream:' + digest)


def mark_route(uid, recording_id, route):
    if enabled():
        try:
            client().set(key(uid, 'route:' + recording_id), route, ex=TTL)
        except Exception:
            EVENTS.labels('route_error').inc()
