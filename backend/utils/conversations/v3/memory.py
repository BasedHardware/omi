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
compare-and-set on the owner's memory state and repeat their model calls
(``writers.acquire_memory_lock``).

A marker whose task is gone (it used every delivery, or was never created) would otherwise wait for the
same owner's next summary, and for an owner who stops recording that never comes. ``sweep`` offers such
a marker a task again, on the clock ``v3_memory_due_at`` that the settle and every claim move forward.
"""

import logging
from datetime import datetime, timedelta, timezone
from functools import partial
from uuid import uuid4

from database import conversations_v3_processing as writers
from models.conversation import Conversation
from models.finalization_owner import python_owns_finalization
from utils import funded_processing
from utils.conversations.process_conversation import extract_memories
from utils.conversations.v3 import handoff, metrics, triggers
from utils.executors import db_executor, postprocess_executor, run_blocking
from utils.observability.fallback import record_fallback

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
    if not await run_blocking(db_executor, writers.acquire_memory_lock, uid, lock):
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
        await run_blocking(db_executor, writers.release_memory_lock, uid, lock)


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


def _offer(uid, cid, row, now):
    """Offer one swept marker a task again; returns the outcome counted by ``sweep``.

    The task has the name ``deliver`` gave it, so one that is only slow, in a backlog on the memory
    queue, refuses the duplicate (``waiting``) and no conversation gets a second task. The price: a task
    that was created and then lost without claiming (it used its deliveries on refusals, or the queue was
    purged) keeps its name taken, and the marker gets its new task on the first sweep after the name's
    clock slot ends (``triggers.STAGE_NAME_SLOT_SECONDS``, an hour). A task that claimed before it was
    lost, or was never created, is replaced by the first sweep. The task goes to the memory queue for an
    owner whose stages are split and to the builder queue otherwise (the owner left the rollout with an
    extraction owed) or when the memory queue refuses it. A marker that cannot be served now is only moved
    on: a rewrite's settle arms it again, a claim is a worker extracting it.
    """
    claimed = row.get('v3_memory_claim_until')
    content_hash, attempts = row.get('v3_memory_hash'), int(row.get('v3_memory_attempts') or 0)
    if not python_owns_finalization(row):
        outcome = 'not_owned'
    elif row.get('v3_process_pending'):
        outcome = 'summary_owed'
    elif isinstance(claimed, datetime) and claimed > now:
        outcome = 'claimed'
    else:
        created = None
        if handoff.step(uid, handoff.BACKGROUND, handoff.MEMORY) == handoff.ENQUEUE:
            try:
                created = triggers.enqueue_memory(uid, cid, content_hash, attempts)
            except Exception as error:
                logger.warning('event=v3_memory_sweep outcome=queue_refused exception_type=%s', type(error).__name__)
        if created is None:
            # Raises when the builder queue refuses it too: the marker keeps its due time for the next sweep.
            created = triggers.enqueue_memory(uid, cid, content_hash, attempts, retry_at=now)
        outcome = 'enqueued' if created else 'waiting'
    if writers.defer_memory(uid, cid, content_hash, row.get('v3_memory_sweeps'), now) == 'retired':
        # The last visit: the marker leaves the sweep's range and waits for the owner's next summary.
        metrics.safe_metric(lambda: metrics.MEMORY_SWEEPS.labels('retired').inc())
    return outcome


async def sweep():
    """Offer a task to every owed extraction past its due time; returns the owners that got a new task.

    Part of the builder's periodic sweep (``service.sweep``), which must not fail because of this step:
    an unreadable index or queue is logged and counted, and the markers stay due.
    Cost: one query of at most ``writers.MEMORY_SWEEP_PAGE`` rows a sweep (none when nothing is overdue),
    and one more read, one write and one task creation for each row it returns; a marker is read at most
    ``writers.MEMORY_MAX_SWEEPS`` times.
    """
    now = datetime.now(timezone.utc)
    try:
        due = await run_blocking(db_executor, writers.due_memory, now)
    except Exception as error:
        logger.warning('event=v3_memory_sweep outcome=unavailable exception_type=%s', type(error).__name__)
        record_fallback(
            component='conversations_v3',
            from_mode='memory_sweep',
            to_mode='next_summary',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return set()
    owners = set()
    for uid, cid, row in due:
        try:
            outcome = await run_blocking(db_executor, _offer, uid, cid, row, now)
        except Exception as error:
            outcome = 'failed'
            logger.warning('event=v3_memory_sweep outcome=failed exception_type=%s', type(error).__name__)
        metrics.safe_metric(lambda outcome=outcome: metrics.MEMORY_SWEEPS.labels(outcome).inc())
        if outcome == 'enqueued':
            owners.add(uid)
    return owners
