"""Serialize Stripe subscription price and discount changes across backend workers."""

import logging
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager

from config import rollout_cohorts
from database import redis_db
from utils.executors import db_executor, run_blocking

logger = logging.getLogger(__name__)

# Allow for several sequential Stripe requests. A crashed worker must not block future changes.
LOCK_SECONDS = 600
RETRY = 'Could not update your subscription. Please try again.'


class Unavailable(Exception):
    pass


def _acquire(subscription_id: str, wait: float = 0):
    try:
        client = redis_db.request_deadline_redis_client()
        lock = client.lock(
            f'stripe:subscription:{subscription_id}:mutation',
            timeout=LOCK_SECONDS,
            thread_local=False,
            blocking_timeout=wait,
        )
        acquired = lock.acquire(blocking=wait > 0)
    except Exception as error:
        logger.warning('Subscription lock unavailable: %s', type(error).__name__)
        raise Unavailable(RETRY) from error
    if not acquired:
        raise Unavailable(RETRY)
    return lock


def _release(lock):
    try:
        # Each acquisition owns a distinct Lock instance and redis-py checks its token.
        lock.release()
    except Exception as error:
        logger.warning('Subscription lock release failed: %s', type(error).__name__)


@contextmanager
def exclusive(subscription_id: str, wait: float = 0) -> Iterator[None]:
    """Acquire before reading Stripe. Never use a stale snapshot after another writer."""
    lock = _acquire(subscription_id, wait)
    try:
        yield
    finally:
        _release(lock)


@asynccontextmanager
async def exclusive_async(subscription_id: str):
    """Use inside a shielded mutation. Acquisition and release may use different DB threads."""
    lock = await run_blocking(db_executor, _acquire, subscription_id)
    try:
        yield
    finally:
        await run_blocking(db_executor, _release, lock)


def trial_overlap_enabled(uid: str) -> bool:
    return rollout_cohorts.in_rollout_cohort(uid, rollout_cohorts.PREPAID_TRIAL_OVERLAP_FLAG_KEY)


def account_key(uid: str) -> str:
    return f'prepaid-{uid}'


def claim_lock(uid: str, wait: float = 0):
    # A card checkout, a code, a gift link and an auto-claim can race on the same account.
    return exclusive(account_key(uid), wait)
