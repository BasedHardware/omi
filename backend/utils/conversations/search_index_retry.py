"""Retry failed conversation search-index writes, slowly.

``utils.conversations.typesense_index`` records one row per conversation when an index write fails.
Each retry reads the current conversation again, so a retry is safe to repeat and to run in any order.

The index host is a single node, and it is usually the reason a write failed. One tick starts per
``SLOT_SECONDS`` across the fleet, starts at most one attempt a second, and stops after
``MAX_CONSECUTIVE_FAILURES``. The slot is a Redis key: while Redis is unreachable nothing is retried and
the rows wait. Rows are kept until the index confirms them, so waits are capped but attempts are not.
"""

import asyncio
import logging
import random
import time
from typing import Any, Iterator

from config.conversation_search_index_retry import conversation_search_index_retry_enabled
from database import conversation_search_index_jobs as store
from database import redis_db
from database.firestore_read_origin import read_origin
from utils.conversations import typesense_index
from utils.durable_queue_policy import ProcessOutcome, QueuePolicy, backoff_seconds, drain_isolated
from utils.executors import db_executor, run_blocking

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 60
# Admissions stop early enough for the last attempt to end inside the slot: the index client bounds a
# call at four tries of 5 s with a 1 s pause after each.
SLOT_KEY = 'conversation_search_index_retry:slot'
SLOT_SECONDS = 55
ADMIT_SECONDS = 25
BATCH = 25
ATTEMPT_SPACING_SECONDS = 1.0
MAX_CONSECUTIVE_FAILURES = 3
LEASE_SECONDS = 300
BACKOFF = QueuePolicy(base_backoff_seconds=120, max_backoff_seconds=3600)


def retry_wait(attempts: int) -> float:
    """Half to all of the exponential wait, so rows that failed together do not come due together."""
    return backoff_seconds(BACKOFF, attempts) * random.uniform(0.5, 1.0)


class _Tick:
    def __init__(self) -> None:
        self.converged = 0
        self.failures_in_a_row = 0

    def admitted(self, rows: list) -> Iterator[Any]:
        started = time.monotonic()
        for index, row in enumerate(rows):
            if index:
                time.sleep(ATTEMPT_SPACING_SECONDS)
            if self.failures_in_a_row >= MAX_CONSECUTIVE_FAILURES or time.monotonic() - started > ADMIT_SECONDS:
                return
            yield row

    def process(self, snapshot: Any) -> ProcessOutcome:
        row = snapshot.to_dict() or {}
        uid, conversation_id = row.get('uid'), row.get('conversation_id')
        if not uid or not conversation_id:
            logger.error('conversation search index retry dropped a malformed row')
            store.finish(snapshot, snapshot.update_time)
            return ProcessOutcome.reject('malformed row', reason='malformed')
        attempts = int(row.get('attempts') or 0) + 1
        self.failures_in_a_row += 1  # until this row is answered, so a claim that raises counts too
        version = store.claim(snapshot, attempts=attempts, lease_until=time.time() + LEASE_SECONDS)
        if version is None:
            self.failures_in_a_row = 0
            return ProcessOutcome.ack()  # changed or taken since the query; its own due time stands
        try:
            typesense_index.repair_conversation_index(uid, conversation_id)
        except typesense_index.IndexRepairDeferred as error:
            self.failures_in_a_row -= 1  # says nothing about the index's health
            typesense_index.count_index_event('retry_deferred')
            # A changed conversation may have just been overwritten with its older version: do not back off.
            changed = isinstance(error, typesense_index.ConversationChanged)
            store.defer(snapshot, version, due_at=time.time() + retry_wait(1 if changed else attempts))
            return ProcessOutcome.retry(type(error).__name__)
        except Exception as error:  # noqa: BLE001 - the row stays and is tried again
            reason = type(error).__name__
            typesense_index.count_index_event('retry_failed')
            logger.warning('conversation search index retry failed attempts=%d error=%s', attempts, reason)
            store.defer(snapshot, version, due_at=time.time() + retry_wait(attempts))
            return ProcessOutcome.retry(reason)
        self.failures_in_a_row = 0
        self.converged += 1
        typesense_index.count_index_event('retry_converged')
        store.finish(snapshot, version)
        return ProcessOutcome.ack()


def drain() -> int:
    """Run one tick if this process wins the fleet's slot. Returns how many entries converged."""
    if not conversation_search_index_retry_enabled() or not typesense_index.typesense_configured():
        return 0
    if not redis_db.r.set(SLOT_KEY, '1', nx=True, ex=SLOT_SECONDS):
        return 0
    with read_origin('job:conversation_search_index_retry'):
        tick = _Tick()
        results = drain_isolated(tick.admitted(store.due(time.time(), BATCH)), tick.process)
    if store_errors := sum(result.raised for result in results):
        logger.warning('conversation search index retry could not update %d rows', store_errors)
    if tick.converged:
        logger.info('conversation search index retry converged=%d', tick.converged)
    return tick.converged


async def drain_forever(interval_seconds: float = INTERVAL_SECONDS) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await run_blocking(db_executor, drain)
        except Exception as error:  # noqa: BLE001 - the timer outlives a failed tick
            logger.warning('conversation search index retry tick failed error=%s', type(error).__name__)
