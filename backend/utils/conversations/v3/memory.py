"""Memory extraction for v3-derived conversations, as its own stage.

A summary pass normally extracts the conversation's memories itself, inside ``process_conversation``.
For an account whose stages are split (utils/conversations/v3/handoff.py) the pass leaves that step out
and its settle arms ``v3_memory_pending`` on the row, with the hash of the content it read. This module
serves that marker the way ``created.py`` serves the created delivery: ``deliver`` looks at what the
owner owes after summaries settle and either enqueues a task to drain the owner's work on the memory queue or,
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
"""

import logging
from datetime import datetime, timedelta, timezone
from functools import partial
from time import monotonic
from uuid import uuid4

from google.cloud.firestore_v1 import FieldFilter

from config import historical_tier
from database import conversations_v3_processing as writers
from database.conversation_effect_fence import ConversationEffectFenced, ConversationEffectSource
from database.conversation_revisions import firestore_revision_datetime
from models.conversation import Conversation
from models.finalization_owner import ENGINE_FIELD, EPOCH_FIELD, python_owns_finalization
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils import funded_processing
from utils.conversations.media_disclosure import CardUnreadable, text_is_whole
from utils.conversations.process_conversation import extract_memories
from utils.conversations.v3 import handoff, metrics, pass_budget, triggers
from utils.executors import db_executor, postprocess_executor, run_blocking
from utils.llm.background_flex import MAX_WORKER_SECONDS, MEMORY_FEATURES, background_flex

logger = logging.getLogger(__name__)

RETRY = timedelta(minutes=5)
# Gateway lane omi:auto:memory-l1 needs a 24s Standard reserve plus a 12s Flex attempt, and transport.
_FLEX_PASS_SECONDS = 42
# Leave the pass this long after the Flex budget ends.
_PASS_RESERVE_SECONDS = 3


class DeletedLineStored(CardUnreadable):
    """The row still holds a line the owner deleted. The memories are made once it is written without that line."""


def flex_scope(closed_at):
    """Memory extraction may try Flex first only while the pass can still wait out the Flex budget plus the
    Standard reserve: the budget is capped at what is left of the pass, so it never outlives the pass.
    With less than ``_FLEX_PASS_SECONDS`` left it stays on Standard, as before."""
    cap = {}
    deadline = pass_budget.deadline()
    if deadline is not None:
        remaining = deadline - monotonic()
        if remaining < _FLEX_PASS_SECONDS:
            closed_at = None
        cap['max_seconds'] = min(remaining - _PASS_RESERVE_SECONDS, MAX_WORKER_SECONDS)
    return background_flex(closed_at, features=MEMORY_FEATURES, after_deadline=True, **cap)


def _extract(uid, cid, row):
    if is_pre_pairing_quarantined(row) or historical_tier.is_historical(row):
        return
    writers.require_memory_source_active(uid, cid)
    if not text_is_whole(uid, cid, row):
        raise DeletedLineStored
    conversation = Conversation(**row)
    effect_source = ConversationEffectSource(
        cid, conversation.sync_content_revision, conversation.finalization_owner_epoch
    )
    # The same usage scope the summary pass runs its derived effects under.
    with funded_processing.processing_usage_scope(uid), flex_scope(conversation.finished_at):
        # A provider failure must leave the marker owed, not finish it as extracted.
        extract_memories(uid, conversation, effect_source=effect_source, raise_when_extractor_unavailable=True)


async def extract(uid, cid):
    """The memory stage: extract one conversation's memories if it owes them.

    Returns ``lock`` or ``claim`` when busy, ``waiting`` while the row stores a line the owner deleted, or
    ``done`` when handled. A failed extraction releases its claim and raises.
    """
    pass_budget.admit_expensive_work(30)
    lock = uuid4().hex
    if not await run_blocking(db_executor, writers.acquire_memory_lock, uid, lock):
        return 'lock'
    try:
        claim = await run_blocking(db_executor, writers.claim_memory, uid, cid)
        if claim is writers.CLAIMED:
            return 'claim'
        if claim is None:
            return 'done'
        attempt, content_hash, row = claim
        try:
            await run_blocking(postprocess_executor, _extract, uid, cid, row)
        except ConversationEffectFenced:
            fenced = await run_blocking(
                db_executor,
                writers.finish_memory,
                uid,
                cid,
                attempt,
                content_hash,
                extracted=False,
                fenced=True,
            )
            if fenced:
                metrics.safe_metric(lambda: metrics.MEMORY_EXTRACTIONS.labels('fenced').inc())
            return 'done'
        except DeletedLineStored:
            # The redrive sweep brings it back after the wait. Other conversations of this owner go on.
            finish = partial(writers.finish_memory, uid, cid, attempt, content_hash, extracted=False, waiting=True)
            await run_blocking(db_executor, finish)
            metrics.safe_metric(lambda: metrics.MEMORY_EXTRACTIONS.labels('waiting').inc())
            return 'waiting'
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


async def _deliver_inline(uid, owed):
    started = 0
    retry_scheduled = False
    for cid, _, _ in owed:
        pass_budget.checkpoint()
        try:
            outcome = await extract(uid, cid)
        except pass_budget.PassBudgetSpent:
            raise
        except Exception:
            # The claim was released and the marker stays owed.
            outcome = 'failed'
        if outcome in ('lock', 'claim', 'failed'):
            # A failure to arm the builder retry propagates to the current Cloud Task.
            if not retry_scheduled:
                retry_at = datetime.now(timezone.utc) + RETRY
                await run_blocking(db_executor, partial(triggers.enqueue_memory, uid, retry_at=retry_at))
                retry_scheduled = True
        elif outcome == 'done':
            started += 1
    return started


async def deliver(uid, lane=handoff.BACKGROUND):
    """Start the owner's owed work through the stage handoff or its inline fallback."""
    pass_budget.checkpoint()
    owed = await run_blocking(db_executor, writers.pending_memory, uid)
    if not owed:
        return 0
    outcome = await handoff.hand_off(
        uid,
        lane,
        handoff.MEMORY,
        enqueue=partial(triggers.enqueue_memory, uid),
        run=partial(_deliver_inline, uid, owed),
    )
    return len(owed) if outcome == handoff.ENQUEUE else outcome


async def run_task(uid, cid=None):
    """Drain one owner, or handle a conversation task from an older revision."""
    if cid is not None:
        return await extract(uid, cid)
    with pass_budget.limit():
        while True:
            pass_budget.checkpoint()
            owed = await run_blocking(db_executor, partial(writers.pending_memory, uid, include_claimed=True))
            if not owed:
                return 'done'
            for cid, _, _ in owed:
                outcome = await extract(uid, cid)
                if outcome in ('lock', 'claim'):
                    return outcome


async def redrive_pending(client, now):
    """Re-enqueue old, unclaimed markers for active sources, with the builder queue as a fallback."""
    stale_before = now - 2 * RETRY
    page_size = 1000
    query = (
        client.collection_group('conversations')
        .where(filter=FieldFilter(writers.MEMORY_PENDING_FIELD, '==', True))
        .select(
            (
                'v3_process_pending',
                'v3_memory_claim_until',
                ENGINE_FIELD,
                EPOCH_FIELD,
            )
        )
        .order_by('__name__')
        .limit(page_size)
    )
    page = query
    scanned = 0
    dispatched = set()
    while True:
        rows = await run_blocking(
            db_executor,
            lambda: [
                (snapshot, firestore_revision_datetime(getattr(snapshot, 'update_time', None)))
                for snapshot in page.stream()
            ],
        )
        scanned += len(rows)
        for snapshot, updated_at in rows:
            # A fresh marker or recent attempt belongs to the normal task and its retries.
            if updated_at is not None and updated_at > stale_before:
                continue
            row = snapshot.to_dict() or {}
            claim_until = row.get('v3_memory_claim_until')
            if not python_owns_finalization(row) or (isinstance(claim_until, datetime) and claim_until > now):
                continue
            parts = snapshot.reference.path.split('/')
            if len(parts) != 4 or parts[0] != 'users':
                continue
            uid, cid = parts[1], parts[3]
            try:
                try:
                    await run_blocking(
                        db_executor, writers.require_memory_source_active, uid, cid, firestore_client=client
                    )
                except ConversationEffectFenced:
                    if await run_blocking(
                        db_executor, writers.clear_memory_if_fenced, uid, cid, firestore_client=client
                    ):
                        metrics.safe_metric(lambda: metrics.MEMORY_EXTRACTIONS.labels('fenced').inc())
                        logger.info('event=v3_memory_redrive outcome=fenced')
                    continue
                if uid in dispatched or row.get('v3_process_pending'):
                    continue
                await run_blocking(
                    db_executor,
                    triggers.enqueue_memory,
                    uid,
                    redrive=True,
                )
                dispatched.add(uid)
            except Exception as error:
                metrics.safe_metric(lambda: metrics.MEMORY_EXTRACTIONS.labels('redrive_failed').inc())
                logger.warning('event=v3_memory_redrive outcome=failed exception_type=%s', type(error).__name__)
        if len(rows) < page_size:
            logger.info('event=v3_memory_redrive rows_scanned=%d', scanned)
            return
        page = query.start_after(rows[-1][0])
