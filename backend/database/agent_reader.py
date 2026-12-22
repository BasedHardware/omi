"""Which accounts read conversations through an agent (MCP, OAuth or developer credentials).

Only positive answers are safe to cache. An account can create a credential between closes.
Hosted MCP authentication and credential lookups both stamp the reader key.
"""

import logging

from database import redis_db

logger = logging.getLogger(__name__)
READER_SECONDS = 30 * 24 * 60 * 60


def key(uid: str) -> str:
    return f'v3:agent_reader:{uid}'


def note(uid: str) -> None:
    """Stamp an authenticated agent request. Never raises."""
    try:
        redis_db.request_deadline_redis_client().set(key(uid), '1', ex=READER_SECONDS)
    except Exception as error:
        logger.warning('event=agent_reader_note outcome=error exception_type=%s', type(error).__name__)


def cached(redis, uid: str) -> bool:
    # Ignore legacy negative entries even before their TTL expires.
    return redis.get(key(uid)) in ('1', b'1')
