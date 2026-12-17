"""Which accounts read conversations through an agent (MCP, OAuth or developer credentials).

One Redis key per account: ``'1'`` reader, ``'0'`` not a reader, missing means unknown. Hosted MCP
auth stamps ``'1'`` on every request, so an active MCP account is known without a Firestore read.
V3 unopened admission fills a missing key from one credential lookup and caches the answer:
a reader for ``READER_SECONDS``, a non-reader for ``NON_READER_SECONDS`` so a new credential
holder is found again within a day even before their first hosted MCP call.
"""

import logging

from database import redis_db

logger = logging.getLogger(__name__)
READER_SECONDS = 30 * 24 * 60 * 60
NON_READER_SECONDS = 24 * 60 * 60


def key(uid: str) -> str:
    return f'v3:agent_reader:{uid}'


def note(uid: str) -> None:
    """Stamp an authenticated agent request. Never raises."""
    try:
        redis_db.request_deadline_redis_client().set(key(uid), '1', ex=READER_SECONDS)
    except Exception as error:
        logger.warning('event=agent_reader_note outcome=error exception_type=%s', type(error).__name__)


def cached(redis, uid: str):
    """True, False, or None when unknown. Redis errors propagate to the caller's fallback."""
    value = redis.get(key(uid))
    if value is None:
        return None
    return value in ('1', b'1')


def remember(redis, uid: str, reader: bool) -> None:
    # NX: a stamp written while the credential lookup ran wins over a stale "not a reader".
    redis.set(key(uid), '1' if reader else '0', ex=READER_SECONDS if reader else NON_READER_SECONDS, nx=True)
