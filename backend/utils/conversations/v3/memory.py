"""Memory extraction for v3-derived conversations, as its own stage.

A summary pass normally extracts the conversation's memories itself, inside ``process_conversation``.
For an account whose stages are split (utils/conversations/v3/handoff.py) the pass leaves that step out
and its settle arms ``v3_memory_pending`` on the row, with the hash of the content it read. This module
serves that marker the way ``created.py`` serves the created delivery: ``deliver`` looks at what the
owner owes after summaries settle and either enqueues one task per conversation to the memory queue or,
when the hand-off says so, extracts now. ``extract`` is the stage itself.

What keeps it correct without holding the conversation's summary lease (a summary rewrite never waits
for an extraction):

- a conversation whose summary is owed again is not claimed: that summary's settle arms the marker
  again for the final text;
- a summary that settles while an extraction runs re-arms the marker with a new hash, and the
  extraction's finish, fenced by hash and attempt, leaves that newer obligation owed.

So the last extraction always reads the text of the last settled summary; an earlier one may have read
older text, and replacing a conversation's memories is idempotent. One extraction per owner at a time is
a Redis lock, not a correctness fence: concurrent extractions for one owner lose each other's
compare-and-set on the owner's memory state and repeat their model calls.
"""

import logging
from datetime import datetime, timedelta, timezone
from functools import partial
from uuid import uuid4

from database import conversations_v3_processing as writers, redis_db
from models.conversation import Conversation
from utils import funded_processing
from utils.conversations.process_conversation import extract_memories
from utils.conversations.v3 import handoff, metrics, triggers
from utils.executors import db_executor, postprocess_executor, run_blocking

logger = logging.getLogger(__name__)

RETRY = timedelta(minutes=5)


def _extract(uid, row):
    # The same usage scope the summary pass runs its derived effects under.
    with funded_processing.processing_usage_scope(uid):
        extract_memories(uid, Conversation(**row))


async def extract(uid, cid):
    """The memory stage: extract one conversation's memories if it owes them.

    Returns ``busy`` when the owner is extracting another conversation or another worker has this one
    claimed (nothing was done; the caller retries), else ``done``. A failed extraction releases its
    claim and raises.
    """
    lock = uuid4().hex
    if not await run_blocking(db_executor, redis_db.try_acquire_v3_memory_extraction_lock, uid, lock):
        return 'busy'
    try:
        claim = await run_blocking(db_executor, writers.claim_memory, uid, cid)
        if claim is writers.CLAIMED:
            return 'busy'
        if claim is None:
            return 'done'
        attempt, content_hash, row = claim
        try:
            await run_blocking(postprocess_executor, _extract, uid, row)
        except Exception as error:
            # A cancelled task leaves its claim to expire (writers.MEMORY_CLAIM) instead of writing here.
            metrics.safe_metric(lambda: metrics.MEMORY_EXTRACTIONS.labels('retry').inc())
            logger.warning('event=v3_memory outcome=retry attempt=%d exception_type=%s', attempt, type(error).__name__)
            await run_blocking(db_executor, writers.finish_memory, uid, cid, attempt, content_hash, extracted=False)
            raise
        cleared = await run_blocking(
            db_executor, writers.finish_memory, uid, cid, attempt, content_hash, extracted=True
        )
        # Not cleared: a summary settled while this ran and owes the extraction again for its text.
        metrics.safe_metric(lambda: metrics.MEMORY_EXTRACTIONS.labels('extracted' if cleared else 'superseded').inc())
        return 'done'
    finally:
        await run_blocking(db_executor, redis_db.release_v3_memory_extraction_lock, uid, lock)


async def deliver(uid, lane=handoff.BACKGROUND):
    """Start every owed memory extraction for one owner; returns how many were started.

    Where each starts is the hand-off's decision: a task on the memory queue, or now in this task (the
    account's stages are no longer split, or the queue refused the task). An extraction that neither got
    its task nor finished here is tried again later by a task of its own on the builder queue, so it does
    not depend on the owner's next wake or on the rollout switch.
    """
    owed = await run_blocking(db_executor, writers.pending_memory, uid)
    started = 0
    for cid, content_hash, attempts in owed:
        try:
            outcome = await handoff.hand_off(
                uid,
                lane,
                handoff.MEMORY,
                enqueue=partial(triggers.enqueue_memory, uid, cid, content_hash, attempts),
                run=partial(extract, uid, cid),
            )
        except Exception:
            # extract() logged it and released the claim; the marker stays owed.
            outcome = 'failed'
        if outcome in ('busy', 'failed'):
            # A retry that cannot be scheduled fails the current task: Cloud Tasks retries it instead of
            # the obligation waiting for a wake nobody owes.
            retry_at = datetime.now(timezone.utc) + RETRY
            await run_blocking(
                db_executor, partial(triggers.enqueue_memory, uid, cid, content_hash, attempts, retry_at=retry_at)
            )
            continue
        started += 1
    if len(owed) >= writers.MEMORY_PAGE:
        # A full page may hide more owed rows; continue them on a later owner wake.
        await run_blocking(db_executor, triggers.enqueue, uid, at=datetime.now(timezone.utc) + RETRY)
    return started


async def run_task(uid, cid):
    """A task on the memory queue: ``extract`` for one conversation."""
    return await extract(uid, cid)
