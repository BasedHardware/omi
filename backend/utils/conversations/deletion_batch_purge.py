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

It also dispatches the audio-only erasures that deletes and Go playable-audio saves
owe for audio that lands late (``session_audio_purge_jobs``), from their own
allowance and after the other kinds, so that they never take an owner's delete's place.

It also dispatches the day summaries owed a rebuild after an owner's delete (``daily_summary_rebuild_jobs``),
one row per owner and pass, because one run takes all of an owner's rows.

All kinds run on the conversation-erasure queue, apart from account wipes. A
generation whose task is still in a queue is left to run: redriving it would only
add a duplicate behind it (prod 2026-11-14: a cleanup backlog waited past the
redrive delay and every waiting obligation was queued again).
"""

import logging
from contextlib import contextmanager
from typing import Any, Iterator, TypedDict

from google.api_core.exceptions import NotFound

from database import conversation_batch_purge_jobs as purge_jobs
from database import conversation_tombstones, daily_summary_rebuild_jobs
from database.conversation_batch_purge_jobs import SESSION_AUDIO_COLLECTION
from utils.observability.fallback import record_fallback
from utils.cloud_tasks import (
    conversation_batch_purge_consumer_ready,
    conversation_batch_purge_task_pending,
    conversation_erasure_queues,
    enqueue_conversation_batch_purge,
    is_conversation_batch_purge_dispatch_configured,
)

logger = logging.getLogger(__name__)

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
# kind at its limit a pass sends 234: 50 batch purges, 4 delayed ones, 50 erasures, 10 owners
# of day summaries and these.
MAX_SESSION_AUDIO_PER_PASS = 120
# Owners per pass. A run may call a model for minutes and shares its few workers, so this stays far below the rest.
# 2,800 deletes a day are 2 a minute, and a burst of one owner is one run.
MAX_SUMMARY_OWNERS_PER_PASS = 10
SUMMARY_SCAN_LIMIT = 100


class TaskKind(TypedDict, total=False):
    """How a collection marks its tasks; a batch purge carries no mark."""

    erasure: bool
    session_audio: bool
    daily_summary: bool


TASK_KIND: dict[str, TaskKind] = {
    purge_jobs.ERASURE_COLLECTION: {'erasure': True},
    SESSION_AUDIO_COLLECTION: {'session_audio': True},
    daily_summary_rebuild_jobs.COLLECTION: {'daily_summary': True},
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


def reconcile_conversation_batch_purges(limit: int = 50) -> dict[str, int]:
    """Dispatch due obligations: new deletes, lost tasks, exhausted retries, released holds."""
    if not is_conversation_batch_purge_dispatch_configured():
        return {}
    due = purge_jobs.due_jobs(limit=limit) + purge_jobs.due_jobs(limit=limit, post_window=True)
    erasures = purge_jobs.due_jobs(limit=limit * ERASURE_SCAN_FACTOR, collection=purge_jobs.ERASURE_COLLECTION)
    audio = purge_jobs.due_jobs(limit=MAX_SESSION_AUDIO_PER_PASS, collection=SESSION_AUDIO_COLLECTION)
    summaries = (
        purge_jobs.due_jobs(limit=SUMMARY_SCAN_LIMIT, collection=daily_summary_rebuild_jobs.COLLECTION)
        if daily_summary_rebuild_jobs.enabled()
        else []
    )
    if not due and not erasures and not audio and not summaries:
        return {}
    ready = conversation_batch_purge_consumer_ready()
    if ready is False:
        # Rollout or rollback: the serving consumer lacks the route. Obligations wait.
        held = len(due) + len(erasures) + len(audio) + len(summaries)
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
    delayed_owners: set[str] = set()
    for snapshot in due:
        row = snapshot.to_dict() or {}
        if row.get('post_window') is True:
            # One delayed run covers all of an owner's due jobs (conversation_batch_purge_jobs.owner_batch).
            if str(row.get('uid')) in delayed_owners:
                counts['skipped'] += 1
                continue
            delayed_owners.add(str(row.get('uid')))
        _dispatch(snapshot, purge_jobs.COLLECTION, counts)
    if erasures:
        counts.update({'erasures_due': len(erasures), 'erasures_dispatched': 0, 'erasures_spread': 0})
        per_account: dict[str, int] = {}
        for snapshot in erasures:
            uid = str((snapshot.to_dict() or {}).get('uid'))
            queued = per_account.get(uid, 0)
            per_account[uid] = queued + 1
            if queued >= MAX_ERASURES_PER_ACCOUNT:
                purge_jobs.defer(
                    snapshot.id,
                    ERASURE_SPREAD_SECONDS * (queued // MAX_ERASURES_PER_ACCOUNT),
                    collection=purge_jobs.ERASURE_COLLECTION,
                )
                counts['erasures_spread'] += 1
                continue
            if counts['erasures_dispatched'] >= limit:
                break
            if _dispatch(snapshot, purge_jobs.ERASURE_COLLECTION, counts):
                counts['erasures_dispatched'] += 1
    for snapshot in audio:
        _dispatch(snapshot, SESSION_AUDIO_COLLECTION, counts)
    _dispatch_summary_rebuilds(summaries, counts)
    return counts


def _dispatch_summary_rebuilds(summaries: list[Any], counts: dict[str, int]) -> None:
    owners: set[str] = set()
    for snapshot in summaries:
        uid = str((snapshot.to_dict() or {}).get('uid'))
        if uid in owners:
            # The run of this owner's first row takes this one too. Left due, it would start a second run.
            purge_jobs.defer(snapshot.id, purge_jobs.REDRIVE_SECONDS, collection=daily_summary_rebuild_jobs.COLLECTION)
        elif len(owners) < MAX_SUMMARY_OWNERS_PER_PASS:
            owners.add(uid)
            _dispatch(snapshot, daily_summary_rebuild_jobs.COLLECTION, counts)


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
    previous = int(row.get('generation') or 0)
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
