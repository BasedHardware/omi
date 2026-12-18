"""Serialize Stripe subscription price and discount changes across backend workers."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from database import redis_db

logger = logging.getLogger(__name__)

# Allow for several sequential Stripe requests. A crashed worker must not block future changes.
LOCK_SECONDS = 600
RETRY = 'Could not update your subscription. Please try again.'


class Unavailable(Exception):
    pass


@contextmanager
def exclusive(subscription_id: str) -> Iterator[None]:
    """Acquire before reading Stripe. Never use a stale snapshot after another writer."""
    try:
        client = redis_db.request_deadline_redis_client()
        lock = client.lock(f'stripe:subscription:{subscription_id}:mutation', timeout=LOCK_SECONDS)
        acquired = lock.acquire(blocking=False)
    except Exception as error:
        logger.warning('Subscription lock unavailable: %s', type(error).__name__)
        raise Unavailable(RETRY) from error
    if not acquired:
        raise Unavailable(RETRY)
    try:
        yield
    finally:
        try:
            # redis-py checks the owner's token before deleting the key.
            lock.release()
        except Exception as error:
            logger.warning('Subscription lock release failed: %s', type(error).__name__)
