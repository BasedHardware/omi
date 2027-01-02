"""Conversation deletes arm batch-purge obligations; the reconciler dispatches them.

That purge scans every batch-pipeline row the owner has (prod 2026-11-11: a
6k-row owner held the account gate 53 s, a 34k-row owner 366 s), so the delete
request only arms a durable obligation next to its tombstone. Producers never
enqueue: dispatch belongs to this reconciler, which first proves the serving
consumer has the route, then sends each due obligation as a new generation.

It also dispatches accepted-delete erasures (``conversation_erasure_jobs``). One
account's erasures run one at a time behind its gate, so at most
``MAX_ERASURES_PER_ACCOUNT`` of them go out per pass and the rest are spread
over later passes: a 53-delete burst neither fills the queue with gate
waiters nor starves other accounts.

A delete that runs inside its request owes itself in the same commit as its deletion
record, due after the request's own time limit. The request retires that row when it
is done, so only an interrupted delete reaches this reconciler. A delete that keeps the
tasks owes a row in ``conversation_partial_erasure_jobs``.

It also dispatches the audio-only erasures that deletes and Go playable-audio saves
owe for audio that lands late (``session_audio_purge_jobs``), from their own
allowance and after the other kinds, so that they never take an owner's delete's place.

The delayed second pass of a delete goes last: few at once, one per owner, oldest delete first, and none while
a user's delete waits or reads are slow (``delayed_purges``).

All kinds run on the conversation-erasure queue, apart from account wipes. A
generation whose task is still in a queue is left to run: redriving it would only
add a duplicate behind it (prod 2026-11-14: a cleanup backlog waited past the
redrive delay and every waiting obligation was queued again).
"""

import logging
import os
import statistics
import time
from contextlib import contextmanager
from typing import Any, Iterator, TypedDict

from google.api_core.exceptions import NotFound

from database import conversation_batch_purge_jobs as purge_jobs
from database import conversation_tombstones
from database.conversation_batch_purge_jobs import PARTIAL_ERASURE_COLLECTION, SESSION_AUDIO_COLLECTION
from utils.observability.fallback import record_fallback
from utils.conversations import delayed_purges
from utils.cloud_tasks import (
    conversation_batch_purge_consumer_ready,
    conversation_batch_purge_task_pending,
    conversation_erasure_queues,
    enqueue_conversation_batch_purge,
    is_conversation_batch_purge_dispatch_configured,
)

logger = logging.getLogger(__name__)
_clock = time.monotonic

ENQUEUE_RETRY_SECONDS = 60
# Dispatches without progress (checkpoint hand-offs reset the count) log an error;
# the obligation is never dropped.
ALERT_AFTER_ATTEMPTS = 8
# A cascade takes ~5 s and one account's erasures serialize on its gate, so 6 per pass
# finish inside one erasure's 45 s gate wait without parking queue slots on that account.
MAX_ERASURES_PER_ACCOUNT = 6
ERASURE_SPREAD_SECONDS = 60
# Scan wider than one pass dispatches, so one account's backlog cannot hide everyone else's.
ERASURE_SCAN_FACTOR = 4
# Every delete owes two runs, an hour and a day later. The busiest hour had 1,641 deletes (11 days to
# 2026-12-23, an upper bound), so when both runs of such hours meet, 3,282 are due in an hour: 55 a minute.
# At one pass a minute this sends twice that, with a little over: 2 * 55 = 110.
# It leaves the other kinds their share of the queue, which starts 5 tasks a second, 300 a minute. With every
# kind at its limit a pass sends 236: 50 batch purges, 50 erasures, these and at most 16 delayed ones.
# Archive cleanups are scanned separately, with the same limit; they are few, so a pass stays near that figure.
MAX_SESSION_AUDIO_PER_PASS = 120


class TaskKind(TypedDict, total=False):
    """How a collection marks its tasks; a batch purge carries no mark."""

    erasure: bool
    partial_erasure: bool
    session_audio: bool


TASK_KIND: dict[str, TaskKind] = {
    purge_jobs.ERASURE_COLLECTION: {'erasure': True},
    PARTIAL_ERASURE_COLLECTION: {'partial_erasure': True},
    SESSION_AUDIO_COLLECTION: {'session_audio': True},
}


def accepts_conversation_deletes() -> bool:
    """A busy account gate may accept a delete only where its erasure obligation is dispatched."""
    return is_conversation_batch_purge_dispatch_configured() is True


@contextmanager
def deferred_batch_purges(uid: str) -> Iterator[None]:
    """Inside this scope ``record_deletion`` arms an obligation instead of purging inline.

    Without task dispatch configured (dev, local, tests) the purge stays inline.
    """
    if not is_conversation_batch_purge_dispatch_configured():
        yield
        return
    with conversation_tombstones.defer_batch_purges(uid):
        yield


def settle_interrupted_delete(uid: str, conversation_id: str, scope: conversation_tombstones.DeleteScope) -> None:
    """This request erased everything it owed. If its obligation stays, the runner repeats finished steps."""
    if not accepts_conversation_deletes():
        return
    try:
        conversation_tombstones.settle_partial_erasure(uid, conversation_id, scope=scope)
    except Exception as error:  # noqa: BLE001 - the delete is done, only its obligation is left
        logger.warning('event=conversation_delete action=settle outcome=error exc=%s', type(error).__name__)


def run_session_audio(job: str, generation: int) -> str:
    # Keep batch_pipeline/storage imports deferred so routers importing deletion_batch_purge stay lightweight.
    from database import session_audio_purge_jobs
    from utils.batch_pipeline.go_session_audio import erase_cut_generation, erase_saved_audio
    from utils.other.storage import sweep_originals

    return session_audio_purge_jobs.run(
        job,
        generation,
        erase=erase_saved_audio,
        erase_cut=erase_cut_generation,
        sweep_originals=sweep_originals,
    )


def run_source(job: str, generation: int) -> str:
    return purge_jobs.run_source(job, generation, erase=_erase_owed_source)


def _erase_owed_source(uid: str, parent: str, source: str) -> None:
    """Resume just the claimed donor, leaving the former parent's other sources alone."""
    from database import conversations_v3_backfill_runs
    from utils.conversations.merge_conversations import erase_claimed_source
    from utils.other import lake_wipe
    from utils.other.storage import audio_packs, get_canonical_audio_bucket
    from utils.speech_profile_deletion import delete_voice_samples_taught_from

    scope = purge_jobs.owed_source_scope(uid, parent, source)
    lake_wipe.purge_conversation_lake_objects(uid, source)
    if os.getenv('BUCKET_CANONICAL_AUDIO'):
        audio_packs.delete_conversation(get_canonical_audio_bucket(), uid, source)
    conversations_v3_backfill_runs.purge_conversation_priors(uid, [source], 'deleted')
    voices = conversation_tombstones.erases_voice_samples(uid, parent)
    erase_claimed_source(uid, source, voices, scope=scope, source_of=parent)
    if voices:
        delete_voice_samples_taught_from(uid, [source])


def reconcile_conversation_batch_purges(limit: int = 50) -> dict[str, int]:
    """Dispatch due obligations: new deletes, lost tasks, exhausted retries, released holds."""
    if not is_conversation_batch_purge_dispatch_configured():
        return {}
    marks = [_clock()]
    # These scans drive the overdue alerts even if another queue cannot be read.
    audio = purge_jobs.due_jobs(limit=MAX_SESSION_AUDIO_PER_PASS, collection=SESSION_AUDIO_COLLECTION)
    marks.append(_clock())
    accepted = purge_jobs.due_jobs(limit=limit * ERASURE_SCAN_FACTOR, collection=purge_jobs.ERASURE_COLLECTION)
    marks.append(_clock())
    try:
        due = purge_jobs.due_jobs(limit=limit)
    finally:
        marks.append(_clock())
        # Check interrupted deletes even on a failed batch read, outside the three timed reads.
        partial = purge_jobs.due_jobs(limit=limit * ERASURE_SCAN_FACTOR, collection=PARTIAL_ERASURE_COLLECTION)
    read_seconds = [end - start for start, end in zip(marks, marks[1:])]
    delayed, delayed_counts = _choose_delayed(due, accepted + partial, limit, read_seconds)
    # Accepted deletes first, then deletes whose request did not finish.
    erasures = [(purge_jobs.ERASURE_COLLECTION, snapshot) for snapshot in accepted]
    erasures.extend((PARTIAL_ERASURE_COLLECTION, snapshot) for snapshot in partial)
    if not due and not erasures and not audio and not delayed:
        return delayed_counts if delayed_counts.get('delayed_running') or delayed_counts.get('delayed_braked') else {}
    ready = conversation_batch_purge_consumer_ready()
    if ready is False:
        # Rollout or rollback: the serving consumer lacks the route. Obligations wait.
        held = len(due) + len(erasures) + len(audio) + len(delayed)
        logger.warning('conversation batch purge consumer not serving the route; holding %d due', held)
        return {'due': held, 'held_for_consumer': held}
    if ready is None:
        # Fail-open: the probe could not answer, so dispatch is unverified. A task
        # that reaches an old consumer is lost only until the redrive.
        record_fallback(
            component='other',
            from_mode='verified_consumer_dispatch',
            to_mode='unverified_dispatch',
            reason='other',
            outcome='degraded',
            log=logger,
        )
    counts = {'due': len(due), 'dispatched': 0, 'queued': 0, 'skipped': 0, 'enqueue_failed': 0}
    for snapshot in due:
        _dispatch(snapshot, purge_jobs.COLLECTION, counts)
    if erasures:
        counts.update({'erasures_due': len(erasures), 'erasures_dispatched': 0, 'erasures_spread': 0})
        per_account: dict[str, int] = {}
        for collection, snapshot in erasures:
            uid = str((snapshot.to_dict() or {}).get('uid'))
            queued = per_account.get(uid, 0)
            per_account[uid] = queued + 1
            if queued >= MAX_ERASURES_PER_ACCOUNT:
                purge_jobs.defer(
                    snapshot.id,
                    ERASURE_SPREAD_SECONDS * (queued // MAX_ERASURES_PER_ACCOUNT),
                    collection=collection,
                )
                counts['erasures_spread'] += 1
                continue
            if counts['erasures_dispatched'] >= limit:
                break
            if _dispatch(snapshot, collection, counts):
                counts['erasures_dispatched'] += 1
    for snapshot in audio:
        _dispatch(snapshot, SESSION_AUDIO_COLLECTION, counts)
    counts.update(delayed_counts)
    for snapshot in delayed:
        counts['delayed_dispatched'] = counts.get('delayed_dispatched', 0) + _dispatch(
            snapshot, purge_jobs.COLLECTION, counts
        )
    return counts


def _choose_delayed(
    due: list[Any], erasures: list[Any], limit: int, read_seconds: list[float]
) -> tuple[list[Any], dict[str, int]]:
    now = purge_jobs._now()  # pyright: ignore[reportPrivateUsage]  # one clock with the jobs
    try:
        waiting = delayed_purges.deletes_are_waiting(due, erasures, page=limit, now=now)
        slow = delayed_purges.reads_are_slow(read_seconds)
        chosen, counts = delayed_purges.choose(now, braked=waiting or slow)
        read_ms = round(1000 * statistics.median(read_seconds))
        if counts['delayed_braked']:
            cause = 'deletes_waiting' if waiting else 'slow_reads' if slow else 'slow_step'
            logger.info('delayed erasure braked cause=%s read_ms=%d', cause, read_ms)
        return chosen, {**counts, 'delayed_read_ms': read_ms}
    except Exception as error:  # noqa: BLE001 - the delayed pass must never stop a user's delete
        # Nothing is lost: its jobs stay due, and the alert on their age also fires when it is not measured.
        logger.error('delayed erasure pass skipped error_type=%s', type(error).__name__)
        return [], {}


def _task_pending(job: str, generation: int, kind: TaskKind, counts: dict[str, int]) -> bool:
    if counts.get('probe_failed'):
        return False  # one unanswered probe per pass: the rest redrive without waiting on the same outage
    try:
        return conversation_batch_purge_task_pending(job, generation, **kind)
    except Exception as error:  # noqa: BLE001 - unknown custody must not strand the obligation
        counts['probe_failed'] = 1
        logger.warning('conversation batch purge task probe failed job=%s exception_type=%s', job, type(error).__name__)
        record_fallback(
            component='other',
            from_mode='probed_redrive',
            to_mode='blind_redrive',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False


def _enqueue(job: str, generation: int, kind: TaskKind) -> None:
    try:
        enqueue_conversation_batch_purge(job, generation, **kind)
    except NotFound:
        queues = conversation_erasure_queues()
        if len(queues) < 2:
            raise
        # The dedicated queue does not exist (not provisioned yet, or removed): stay on the shared one.
        record_fallback(
            component='other',
            from_mode='conversation_erasure_queue',
            to_mode='account_deletion_queue',
            reason='unconfigured',
            outcome='degraded',
            log=logger,
        )
        enqueue_conversation_batch_purge(job, generation, queue=queues[-1], **kind)


def _dispatch(snapshot: Any, collection: str, counts: dict[str, int]) -> bool:
    job = snapshot.id
    kind = TASK_KIND.get(collection, {})
    row = snapshot.to_dict() or {}
    if purge_jobs.lease_held(row):
        counts['skipped'] += 1  # a run owns it; claim_dispatch would refuse too
        return False
    previous = purge_jobs.dispatch_generation(row)
    if previous and _task_pending(job, previous, kind, counts):
        # That task will run this generation; a new one would only queue behind it.
        purge_jobs.defer(
            job,
            purge_jobs.REDRIVE_SECONDS,
            collection=collection,
            generation=previous,
            observed=None if kind else row,
        )
        counts['queued'] += 1
        return False
    claim = purge_jobs.claim_dispatch(job, collection=collection)
    if claim is None:
        counts['skipped'] += 1
        return False
    generation, attempts = claim
    if attempts > ALERT_AFTER_ATTEMPTS:
        logger.error(
            'conversation %s obligation still pending job=%s generation=%d attempts=%d',
            next(iter(kind), 'batch purge'),
            job,
            generation,
            attempts,
        )
    try:
        _enqueue(job, generation, kind)
    except Exception as error:
        counts['enqueue_failed'] += 1
        logger.warning('conversation batch purge enqueue failed job=%s exception_type=%s', job, type(error).__name__)
        if kind:
            purge_jobs.defer(job, ENQUEUE_RETRY_SECONDS, collection=collection)
        else:
            purge_jobs.defer(job, ENQUEUE_RETRY_SECONDS, generation=generation, observed=row)
        return False
    counts['dispatched'] += 1
    return True
