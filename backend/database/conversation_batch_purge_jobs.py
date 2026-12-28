"""Durable per-conversation batch-purge obligations and their runner.

A conversation delete arms one obligation in the same write as its tombstone.
Only the reconciler dispatches obligations, each dispatch as a new generation
(a new task name, so a spent or reserved name never swallows the work).

A run owns the obligation through a unique ``run_token`` and a lease that every
checkpoint and every destructive unit renews in a transaction that also proves
ownership, so an expired, superseded or duplicate execution stops before its
next erasure. Progress (scan position plus the content-free segment ids found
before any erasure) is checkpointed under that same check; a run hands off
well before the Cloud Tasks deadline and the next generation resumes from it.
The obligation is removed only by its owning run after the last phase.

A delete accepted while a same-account delete held the account gate owes its
whole cascade erasure instead: one ``conversation_erasure_jobs`` obligation,
written with the tombstone, dispatched and leased the same way (so an older
consumer that cannot run it answers ``missing`` and it is redriven, never
dropped), and run serially under the account gate by ``run_erasure_job``.
"""

from __future__ import annotations

import hashlib
import logging
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from typing import Any, Callable, Iterable, Iterator
from uuid import uuid4

from google.api_core.exceptions import GoogleAPICallError, InvalidArgument, RetryError
from google.cloud import firestore
from prometheus_client import Gauge

from config.conversation_purge_switches import gate_peer_busy_enabled
from database.account_deletion_policy import ACCOUNT_DELETION_INVALID_STATUS
from database.account_deletion_projection_fence import read_account_deletion_projection_fence
from database.canonical_apply_errors import (
    CanonicalApplyAccountDeletionBlocked,
    CanonicalApplyStateUnavailable,
)
from database.privacy_check_metrics import (
    POST_WINDOW_SWEEPS,
    PURGE_COMPLETED,
    observe_erasure_scan_failure,
    observe_erasures_overdue,
    observe_post_window_pending,
    observe_session_audio_overdue,
    observe_session_audio_scan_failure,
)
from database._client import get_firestore_client, is_expired_transaction_error
from database import rpc_deadline, card_list_review
from database import legal_holds
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted

logger = logging.getLogger(__name__)

COLLECTION = 'conversation_batch_purge_jobs'
SOURCE_PREFIX = 'source-'
REVIEW_PREFIX = 'review-'
SOURCE_HOURLY = timedelta(hours=1)
SOURCE_DAILY = timedelta(days=1)
SOURCE_CENSUS_LIMIT = 1000
SOURCE_CHECKS_PER_PASS = 5
OLD_SOURCE_DEBTS = Gauge(
    'omi_sync_merged_sources_owed_over_thirty_days',
    'Outstanding source checks older than thirty days, capped at the census limit',
)
OLDEST_SOURCE_WAIT = Gauge(
    'omi_sync_merged_sources_oldest_wait_seconds',
    'Seconds since the oldest outstanding source check was first owed, zero when none remain',
)
# Accepted deletes owing their cascade erasure (a collection older code never reads).
ERASURE_COLLECTION = 'conversation_erasure_jobs'
# Deletes that keep the tasks, and the memories unless ``retract_memories``. Never in ERASURE_COLLECTION:
# an older runner erases everything for any row it finds there.
PARTIAL_ERASURE_COLLECTION = 'conversation_partial_erasure_jobs'
# A delete that runs inside its request owes itself this late: after the request's own limit of 600 s.
INTERRUPTED_DELETE_SECONDS = 900
# Audio-only obligations of deletes and playable-audio saves (``session_audio_purge_jobs``).
SESSION_AUDIO_COLLECTION = 'session_audio_purge_jobs'
SEGMENTS = 'segments'
TOMBSTONES = 'deleted_conversations'
# Renewed by every checkpoint/unit; a dead or wedged worker loses ownership after this.
LEASE_SECONDS = 300
# No unit or read batch starts past this; with bounded units and checkpointing that
# leaves minutes inside the 1500 s Cloud Tasks dispatch deadline / handler timeout.
RUN_BUDGET_SECONDS = 1200
# Every RPC of the run, inside or outside units, is bounded by budget + this margin (< 1500 s).
RUN_FINALIZE_SECONDS = 120
# A dispatched generation that never ran (lost task, old consumer, exhausted
# retries) is redriven after this, doubling per attempt up to the cap. A task
# still in its queue is re-checked after this instead of redriven.
REDRIVE_SECONDS = 600
MAX_REDRIVE_SECONDS = 6 * 60 * 60
HOLD_RECHECK_SECONDS = 60 * 60
# Each unit waits this long behind a same-kind holder (a user delete), and
# after releasing it sleeps past the foreground waiter's longest backoff (0.5 s).
UNIT_GATE_WAIT_SECONDS = 30.0
UNIT_YIELD_SECONDS = 0.6
GATE_KIND = 'explicit_memory_deletion'
# An accepted delete's erasure lost the account gate to a same-account erasure: retry soon.
BUSY_RETRY_SECONDS = 30
ARTIFACT_RETRY_SECONDS = 240
POST_WINDOW_DELAY = timedelta(minutes=10)
POST_WINDOW_LIMIT = timedelta(hours=24)  # latest the delayed pass may fall due after the delete
# A purge reads every batch row its owner has (tens of thousands for a heavy owner), so
# the delayed pass walks an owner once for all of that owner's due conversations.
OWNER_BATCH = 200
# One owner's obligations read at once (the most seen was 663, 2026-12-25). Beyond it the order inside one owner
# holds only among the rows read; what is left waits for a later batch.
OWNER_SCAN = 2000
# ``last_outcome`` of a delayed job between its dispatch and the end of its run: how the reconciler counts runs.
DISPATCHED = 'dispatched'
TRANSACTION_TOO_BIG = 'transaction_too_big'


def transaction_too_big(error: BaseException) -> bool:
    return isinstance(error, InvalidArgument) and 'transaction too big.' in str(error).lower()


class RunSuperseded(Exception):
    """This execution no longer owns the obligation; it must stop without writing."""


class OwnerBusy(Exception):
    """Another delayed run of this owner is live, or owes the rest of a saved traversal."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def clear_source_observations() -> None:
    OLD_SOURCE_DEBTS.set(0)
    OLDEST_SOURCE_WAIT.set(0)


def _source_debt_ref(client, uid, owner, source):
    key = hashlib.sha256(f'{uid}\x00{owner}\x00{source}'.encode()).hexdigest()
    return client.collection(COLLECTION).document(SOURCE_PREFIX + key)


def _widest(*values: str | None) -> str | None:
    from database.conversation_tombstones import DeleteScope

    return next((scope.value for scope in DeleteScope if scope.value in values), None)


def owed_source_scope(uid: str, owner: str, source: str):
    """What the owner's delete covers: its own erasure can be settled long before this source is."""
    from database.conversation_tombstones import DeleteScope, owner_scope

    client = get_firestore_client()
    debt = _source_debt_ref(client, uid, owner, source).get().to_dict() or {}
    now = owner_scope(uid, owner, firestore_client=client)
    widest = _widest(debt.get('source_scope'), now.value if now else None)
    return DeleteScope(widest) if widest else None


def owe_source(tx, client, uid, owner, source: str | Iterable[str], *, scope=None):
    """Return one debt reference for a string or a list in first-seen order for several sources.

    Call once before any writes. The caller must write the owner's delete mark in the same transaction
    and exclude these sources from the owner's audio schedule. A repeat can widen ``scope`` and never narrows it.
    """
    from database.session_audio_purge_jobs import guard_source_passes

    single = isinstance(source, str)
    sources = [source] if single else list(dict.fromkeys(source))
    debts = []
    for cid in sources:
        ref = _source_debt_ref(client, uid, owner, cid)
        debts.append((cid, ref, ref.get(transaction=tx)))

    if debts:
        guard_source_passes(tx, client, uid, owner, sources)
    now = _now()
    for cid, ref, debt in debts:
        widest = _widest((debt.to_dict() or {}).get('source_scope'), scope.value if scope else None)
        covers = {'source_scope': widest} if widest else {}
        if debt.exists:
            # Invalidate a concurrent runner's completion without resetting the schedule.
            tx.update(ref, {'last_outcome': 'listed', 'listed_at': firestore.SERVER_TIMESTAMP, **covers})
            continue
        tx.create(
            ref,
            {
                'source_owner': uid,
                'source_parent': owner,
                'owed_source': cid,
                'source_owed_at': now,
                'source_due': now + SOURCE_HOURLY,
                'last_outcome': 'listed',
                **covers,
            },
        )
    return debts[0][1] if single else [ref for _, ref, _ in debts]


def keep_review(writer, client, uid, cid, fields):
    """An older worker can retire the ordinary purge. Keep the same marks outside its clocks and owner scans."""
    ref = client.collection(COLLECTION).document(REVIEW_PREFIX + job_id(uid, cid))
    writer.set(
        ref,
        {'source_owner': uid, 'conversation_id': cid, 'source_due': _now(), **fields},
        merge=True,
    )


def run_review(job: str, generation: int) -> str:
    """Only settle the revision read. A repeat may have added more cards during publication."""
    client = get_firestore_client()
    ref = client.collection(COLLECTION).document(job)
    snapshot = ref.get()
    row = snapshot.to_dict() or {}
    if row.get('owed_source') or row.get('source_generation') != generation or not row.get('dispatched_at'):
        return 'superseded'
    rpc_deadline.bind_firestore_client(client)
    with rpc_deadline.rpc_deadline(rpc_deadline.now() + RUN_BUDGET_SECONDS):
        remaining = _publish_marks(client, {**row, 'uid': row['source_owner']})
    version = client.write_option(last_update_time=snapshot.update_time)
    if any(remaining.values()):
        ref.update(
            {
                **remaining,
                'source_due': _now() + timedelta(seconds=REDRIVE_SECONDS),
                'dispatched_at': firestore.DELETE_FIELD,
            },
            option=version,
        )
        return 'marks_owed'
    ref.delete(option=version)
    return 'published'


def run_source(job: str, generation: int, *, erase: Callable) -> str:
    """Only the dispatch of a recorded source can enter the full source cascade."""
    from database import conversation_tombstones, merged_sources

    client = get_firestore_client()
    ref = client.collection(COLLECTION).document(job)
    snapshot = ref.get()
    row = snapshot.to_dict() or {}
    if not row.get('dispatched_at') or row.get('source_generation') != generation:
        return 'superseded'
    uid, parent, source = row['source_owner'], row['source_parent'], row['owed_source']
    # Separate co-resident marks before a source decision can retire or postpone them.
    marks = {key: firestore.ArrayUnion(row[key]) for key in ('review_cards', 'review_sources') if row.get(key)}
    if marks:
        batch = client.batch()
        keep_review(batch, client, uid, row.get('conversation_id', source), marks)
        batch.update(
            ref,
            {key: firestore.DELETE_FIELD for key in marks},
            option=client.write_option(last_update_time=snapshot.update_time),
        )
        split_version = batch.commit()[-1].update_time
        snapshot = ref.get()
        if snapshot.update_time != split_version:
            return 'superseded'
    try:
        outcome = merged_sources.recheck(snapshot)
        if outcome == 'superseded':
            return outcome
        if outcome == 'erased':
            with legal_holds.destructive_operation_gate(uid, kind='explicit_memory_deletion', firestore_client=client):
                if ref.get().update_time != snapshot.update_time:
                    return 'superseded'
                with conversation_tombstones.defer_batch_purges(uid):
                    erase(uid, parent, source)
    except LegalHoldActive:
        outcome = 'held'
    except legal_holds.DestructiveOperationInProgress:
        outcome = 'busy'
    except conversation_tombstones.HeldMerge:
        outcome = 'held_merge'
    except conversation_tombstones.MergeDepthExceeded:
        outcome = 'hop_limit'
    except (
        conversation_tombstones.SourcesUndecided,
        conversation_tombstones.ConversationDeleteTargetChanged,
        legal_holds.LegalHoldAuthorityUnavailable,
        GoogleAPICallError,
        RetryError,
    ):
        outcome = 'undecided'

    now = _now()
    age = now - row['source_owed_at']
    version = client.write_option(last_update_time=snapshot.update_time)
    if outcome in ('erased', 'moved', 'living', 'wiped'):
        ref.delete(option=version)
    else:
        delay = SOURCE_HOURLY if age < SOURCE_DAILY else SOURCE_DAILY
        ref.update(
            {
                'source_due': now + delay,
                'last_outcome': outcome,
                'attempts': 0,
                'dispatched_at': firestore.DELETE_FIELD,
            },
            option=version,
        )
    logger.info('event=conversation_source_recheck outcome=%s age_seconds=%d', outcome, age.total_seconds())
    return outcome


def job_id(uid: str, conversation_id: str) -> str:
    return hashlib.sha256(f'{uid}\x00{conversation_id}'.encode()).hexdigest()[:40]


def job_ref(client: Any, uid: str, conversation_id: str) -> Any:
    return client.collection(COLLECTION).document(job_id(uid, conversation_id))


def erasure_job_id(uid: str, conversation_id: str) -> str:
    # Distinct from the batch-purge id, so no consumer can mistake one obligation for the other.
    return hashlib.sha256(f'erasure\x00{uid}\x00{conversation_id}'.encode()).hexdigest()[:40]


def erasure_job_ref(client: Any, uid: str, conversation_id: str, *, collection: str = ERASURE_COLLECTION) -> Any:
    return client.collection(collection).document(erasure_job_id(uid, conversation_id))


def accept_fields(
    uid: str, conversation_id: str, *, audio_source_ids: list[str] | None = None, now: datetime | None = None
) -> dict[str, Any]:
    """Fields an accepted delete writes (merge) next to its tombstone; generation/attempts survive re-accepts."""
    current = now or _now()
    return {
        'uid': uid,
        'conversation_id': conversation_id,
        'due_at': current,
        'accepted_at': current,
        'audio_source_ids': list(audio_source_ids or []),
    }


def arm_fields(uid: str, conversation_id: str, now: datetime | None = None) -> dict[str, Any]:
    """Fields a delete writes (merge) next to its tombstone; generation/attempts/progress survive re-arms."""
    current = now or _now()
    return {
        'uid': uid,
        'conversation_id': conversation_id,
        'due_at': current,
        'armed_at': current,
        'arm_revision': uuid4().hex,
    }


def _post_window_slot(uid: str, started: datetime) -> datetime:
    """When the delayed pass falls due: the owner's daily slot, so a day of deletes shares one traversal.

    A delete less than the upload window before the slot would wait past the limit,
    so those share a second instant, one upload window after that slot.
    """
    earliest = int((started + POST_WINDOW_DELAY).timestamp()) + 1  # whole seconds: one owner, one instant
    offset = int(hashlib.sha256(uid.encode()).hexdigest()[:8], 16) % 86400
    slot = datetime.fromtimestamp(earliest + (offset - earliest) % 86400, timezone.utc)
    if slot > started + POST_WINDOW_LIMIT:
        return slot - timedelta(days=1) + POST_WINDOW_DELAY
    return slot


def post_window_job(client: Any, uid: str, conversation_id: str) -> tuple[Any, dict[str, Any]]:
    """A separate obligation survives completion or rollback of the first pass."""
    current = _now()
    fields = arm_fields(uid, conversation_id, current)
    fields.update(
        post_window=True,
        due_at=firestore.DELETE_FIELD,
        post_window_due_at=_post_window_slot(uid, current),
        # Old coalescers only enroll jobs without progress, and do not check
        # due_at when adding siblings. Keep the delayed job out of those scans.
        progress={'ns': 0},
        post_window_started_at=firestore.SERVER_TIMESTAMP,
    )
    job = hashlib.sha256(f'post-window\x00{uid}\x00{conversation_id}'.encode()).hexdigest()[:40]
    return client.collection(COLLECTION).document(job), fields


def _arm(row: dict[str, Any]) -> dict[str, Any]:
    # armed_at also detects re-arms from producers predating arm_revision.
    return {'armed_at': row.get('armed_at'), 'arm_revision': row.get('arm_revision')}


def delayed_slot(row: dict) -> datetime | None:
    """When the delayed pass was planned. The schedule may have moved since; this never does."""
    started = row.get('post_window_started_at')
    if row.get('post_window') is True and isinstance(started, datetime):
        return _post_window_slot(str(row.get('uid')), started)
    return None


def _schedule(row: dict, at: datetime) -> dict[str, Any]:
    if 'source_due' in row:
        return {'source_due': at, **({'due_at': firestore.DELETE_FIELD} if 'due_at' in row else {})}
    if row.get('originals'):
        return {'original_due': at} if 'original_due' in row else {}
    if row.get('post_window') is True:
        return {'post_window_due_at': at, 'due_at': firestore.DELETE_FIELD}
    return {'due_at': at}


def _scheduled_at(row: dict) -> datetime | None:
    if 'source_due' in row:
        # A mixed-version writer can also have advanced the ordinary clock. Honor the earlier deadline.
        return min(row['source_due'], row.get('due_at', row['source_due']))
    if row.get('originals'):
        return row.get('original_due')
    if row.get('post_window') is True and 'post_window_due_at' in row:
        return row.get('post_window_due_at')
    return row.get('due_at')


def delayed_due(row: dict, now: datetime) -> bool:
    """A delayed job whose own slot has come and that nothing has postponed or leased."""
    slot, scheduled = delayed_slot(row), _scheduled_at(row)
    return (
        row.get('post_window') is True
        and (slot is None or slot <= now)
        and scheduled is not None
        and scheduled <= now
        and not lease_held(row, now=now)
    )


def unfinished(row: dict) -> bool:
    """A delayed job that saved a cursor for its current arm: its traversal is continued, not restarted."""
    return (
        row.get('post_window') is True
        and row.get('progress') not in (None, {}, {'ns': 0})
        and row.get('progress_arm') == _arm(row)
    )


def _in_transaction(client: Any, body: Callable[[Any], Any]) -> Any:
    @track_queue_transaction(firestore.transactional)
    def run(transaction):
        return body(transaction)

    return run(client.transaction())


def due_jobs(
    *,
    now: datetime | None = None,
    limit: int = 50,
    firestore_client: Any = None,
    collection: str = COLLECTION,
    post_window: bool = False,
) -> list[Any]:
    """Obligations due for dispatch, oldest first within each single-field schedule."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    queue = client.collection(collection)
    field = 'post_window_due_at' if post_window else 'due_at'
    session_audio = collection == SESSION_AUDIO_COLLECTION
    try:
        query = queue.where(filter=firestore.FieldFilter(field, '<=', now or _now())).order_by(field).limit(limit)
        rows = list(query.stream())
        if collection in (COLLECTION, SESSION_AUDIO_COLLECTION) and not post_window:
            sources = queue.where(filter=firestore.FieldFilter('source_due', '<=', now or _now()))
            allowance = limit if session_audio else min(limit, SOURCE_CHECKS_PER_PASS)
            rows.extend(sources.order_by('source_due').limit(allowance).stream())
        if session_audio:
            originals = queue.where(filter=firestore.FieldFilter('original_due', '<=', now or _now()))
            rows.extend(originals.order_by('original_due').limit(limit).stream())
    except Exception:
        if session_audio:
            observe_session_audio_scan_failure()
        if collection in (ERASURE_COLLECTION, PARTIAL_ERASURE_COLLECTION):
            observe_erasure_scan_failure()
        raise
    if collection == COLLECTION and not post_window:
        observe_post_window_pending(queue, 'post_window_due_at', 'conversation_execution')
        try:
            current = now or _now()
            cutoff = current - timedelta(days=30)
            old = queue.where(filter=firestore.FieldFilter('source_owed_at', '<', cutoff)).limit(SOURCE_CENSUS_LIMIT)
            OLD_SOURCE_DEBTS.set(old.count().get(timeout=5, retry=None)[0][0].value)
            first = queue.order_by('source_owed_at').select(['source_owed_at']).limit(1)
            oldest = next(iter(first.stream(timeout=5, retry=None)), None)
            age = (current - oldest.get('source_owed_at')).total_seconds() if oldest else 0
            OLDEST_SOURCE_WAIT.set(max(0, age))
        except Exception as error:
            logger.warning('event=conversation_source_census error_type=%s', type(error).__name__)
    if session_audio:
        observe_session_audio_overdue(queue, now or _now())
    if collection in (ERASURE_COLLECTION, PARTIAL_ERASURE_COLLECTION):
        observe_erasures_overdue(queue, now or _now())
    return rows


def segment_records(
    job: str, namespace: str, *, limit: int | None = None, firestore_client: Any = None
) -> list[dict[str, Any]]:
    """Persisted (content-free) segment ids still owed erasure for one namespace."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = (
        client.collection(COLLECTION)
        .document(job)
        .collection(SEGMENTS)
        .where(filter=firestore.FieldFilter('namespace', '==', namespace))
    )
    if limit is not None:
        query = query.limit(limit)
    return [snapshot.to_dict() or {} for snapshot in query.stream()]


def segment_ref(client: Any, job: str, namespace: str, segment_id: str) -> Any:
    digest = hashlib.sha256(f'{namespace}\x00{segment_id}'.encode()).hexdigest()[:40]
    return client.collection(COLLECTION).document(job).collection(SEGMENTS).document(digest)


def lease_held(row: dict[str, Any], *, now: datetime | None = None) -> bool:
    """Whether a run or a committed throttle cooldown bars another claim."""
    lease_until = row.get('lease_until')
    return lease_until is not None and lease_until > (now or _now())


def _generation_field(row):
    # Earlier handlers must see generation zero for a task that only a newer worker understands.
    if 'source_due' in row:
        return 'source_generation'
    return 'original_generation' if row.get('originals') else 'generation'


def dispatch_generation(row):
    return int(row.get(_generation_field(row)) or 0)


def next_purge_generation(snapshot: Any, row: dict[str, Any]) -> int:
    # A completed obligation can be recreated at the same path while Tasks still
    # reserves its name. Use the server version, including for sealed followers.
    elapsed = snapshot.update_time - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return max(dispatch_generation(row) + 1, elapsed // timedelta(microseconds=1))


def _redrive_delay(attempts: int) -> timedelta:
    return timedelta(seconds=min(REDRIVE_SECONDS * 2 ** min(attempts - 1, 16), MAX_REDRIVE_SECONDS))


def claim_dispatch(
    job: str, *, now: datetime | None = None, firestore_client: Any = None, collection: str = COLLECTION
) -> tuple[int, int] | None:
    """Advance to a new generation and schedule its redrive: (generation, attempts) or None."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    current = now or _now()
    ref = client.collection(collection).document(job)

    def body(transaction):
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            return None
        row = snapshot.to_dict() or {}
        due = _scheduled_at(row)
        post_window_due = delayed_slot(row)
        if post_window_due is not None and post_window_due > current:
            transaction.update(ref, _schedule(row, post_window_due))
            return None
        lease_until = row.get('lease_until')
        if due is None or due > current or (lease_until is not None and lease_until > current):
            return None
        generation = (
            next_purge_generation(snapshot, row)
            if collection == COLLECTION or row.get('originals') or 'source_due' in row
            else int(row.get('generation') or 0) + 1
        )
        attempts = int(row.get('attempts') or 0) + 1
        transaction.update(
            ref,
            {
                _generation_field(row): generation,
                'attempts': attempts,
                **_schedule(row, current + _redrive_delay(attempts)),
                'dispatched_at': current,
                **({'last_outcome': DISPATCHED} if row.get('post_window') is True else {}),
            },
        )
        return generation, attempts

    return _in_transaction(client, body)


def defer(
    job: str,
    seconds: float,
    *,
    now: datetime | None = None,
    firestore_client: Any = None,
    collection: str = COLLECTION,
    generation: int | None = None,
    observed: dict[str, Any] | None = None,
) -> None:
    """Make an obligation due after ``seconds`` (e.g. its dispatch could not be enqueued).

    A queue response can race a re-arm, a lease or even a finished delivery.
    Only replace the schedule seen before probing or written by our claim.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection(collection).document(job)

    def body(transaction):
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            return
        row = snapshot.to_dict() or {}
        if generation is not None and dispatch_generation(row) != generation:
            return
        if observed is not None:
            if _arm(row) != _arm(observed) or lease_held(row, now=now):
                return
            expected, outcome = _scheduled_at(observed), observed.get('last_outcome')
            if generation != dispatch_generation(observed):
                expected = row['dispatched_at'] + _redrive_delay(row['attempts'])
                outcome = DISPATCHED if row.get('post_window') is True else outcome
            if _scheduled_at(row) != expected or row.get('last_outcome') != outcome:
                return
        if row.get('originals') and ('original_due' not in row or not row.get('dispatched_at')):
            return
        transaction.update(ref, _schedule(row, (now or _now()) + timedelta(seconds=seconds)))

    _in_transaction(client, body)


def begin_run(
    job: str,
    generation: int,
    *,
    now: datetime | None = None,
    firestore_client: Any = None,
    collection: str = COLLECTION,
) -> tuple[str, dict[str, Any] | None, str | None]:
    """Take ownership of ``generation``: (run|missing|superseded|in_progress, row, run_token)."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    current = now or _now()
    ref = client.collection(collection).document(job)
    token = uuid4().hex

    def body(transaction):
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            return 'missing', None, None
        row = snapshot.to_dict() or {}
        if int(row.get('generation') or 0) != generation:
            return 'superseded', row, None
        if collection == COLLECTION and row.get('last_outcome') == TRANSACTION_TOO_BIG and _scheduled_at(row) is None:
            return TRANSACTION_TOO_BIG, row, None
        post_window_due = delayed_slot(row)
        if post_window_due is not None and post_window_due > current:
            return 'superseded', row, None
        lease_until = row.get('lease_until')
        if lease_until is not None and lease_until > current:
            return 'in_progress', row, None
        lease_until = current + timedelta(seconds=LEASE_SECONDS)
        due = _scheduled_at(row)
        progress_fields = {}
        if collection == COLLECTION:
            arm = _arm(row)
            # An unversioned legacy cursor cannot prove which arm it covered.
            # Rewind discovery once; segment journals remain owed and untouched.
            stale_batch = row.get('progress_arm') != arm and row.pop('owner_batch', None) is not None
            if row.get('progress_arm') != arm:
                row['progress'] = {}
            row['progress_arm'] = arm
            progress_fields = {'progress': row.get('progress') or {}, 'progress_arm': arm}
            if stale_batch:  # Deleted again: the batch belonged to the traversal that is rewound here.
                progress_fields['owner_batch'] = firestore.DELETE_FIELD
        transaction.update(
            ref,
            {
                'run_token': token,
                'lease_generation': generation,
                'lease_until': lease_until,
                **_schedule(row, max(lease_until, due or lease_until)),
                **progress_fields,
            },
        )
        return 'run', row, token

    return _in_transaction(client, body)


def _owner_transaction(client: Any, body: Callable[[Any, int], Any], limit: int) -> Any:
    """A rejected owner batch committed nothing. Retry a strictly smaller prefix."""
    while True:
        try:
            return _in_transaction(client, lambda tx: body(tx, limit))
        except InvalidArgument as error:
            if not transaction_too_big(error) or not limit:
                raise
            limit //= 2


def _publish_marks(client, row):
    try:
        user = client.collection('users').document(row['uid'])
        return card_list_review.resume(client, user, row)
    except Exception:
        logger.warning('conversation list publication deferred')
        return {key: row.get(key, []) for key in ('review_sources', 'review_cards')}


def finish_run(
    job: str,
    generation: int,
    token: str,
    outcome: str,
    *,
    now: datetime | None = None,
    firestore_client: Any = None,
    collection: str = COLLECTION,
    erased_audio_source_ids: list[str] | None = None,
    release_batch: bool = False,
) -> bool | None:
    """True for a committed completion or terminal failure. None when marks remain owed.

    ``release_batch`` completes the job alone: its batch was not covered, so those jobs fall due again.
    """
    if outcome not in {
        'completed',
        'held',
        'held_merge',
        'hop_limit',
        'failed',
        'checkpointed',
        'busy',
        'artifact_pending',
    }:
        if collection != COLLECTION or outcome != TRANSACTION_TOO_BIG:
            raise ValueError('invalid purge outcome')
    client = firestore_client if firestore_client is not None else get_firestore_client()
    current = now or _now()
    ref = client.collection(collection).document(job)

    reviewed = None
    limit: int | None = None

    def body(transaction):
        nonlocal limit
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            return False
        row = snapshot.to_dict() or {}
        if int(row.get('generation') or 0) != generation or row.get('run_token') != token:
            return False
        if collection == COLLECTION and row.get('progress_arm') != _arm(row):
            # The owner still owes the new arm. Never let an obsolete run
            # complete it or publish a cursor beyond newly added rows.
            transaction.update(
                ref,
                {
                    'progress': {},
                    'progress_arm': _arm(row),
                    'run_token': None,
                    'lease_generation': None,
                    'lease_until': None,
                    **_schedule(row, max(current, delayed_slot(row) or current)),
                    'attempts': 0,
                    'last_outcome': 'rearmed',
                    **({'owner_batch': firestore.DELETE_FIELD} if 'owner_batch' in row else {}),
                },
            )
            return False
        release = {'run_token': None, 'lease_generation': None, 'lease_until': None, 'last_outcome': outcome}
        queue = 'conversation_batch_purge' if collection == COLLECTION else 'conversation_erasure'
        if outcome == TRANSACTION_TOO_BIG:
            # Retain the obligation, journal and sealed scope for investigation. Fence even
            # deliveries to old workers, and prevent enrollment as a fresh scan sibling.
            # A delayed cursor would block every other delete for this owner on rollback.
            progress = {'ns': 0} if row.get('post_window') else row.get('progress') or {'ns': 0}
            transaction.update(
                ref,
                {
                    **release,
                    'generation': next_purge_generation(snapshot, row),
                    'progress': progress,
                    'due_at': firestore.DELETE_FIELD,
                    'post_window_due_at': firestore.DELETE_FIELD,
                },
            )
            return True
        if outcome == 'completed' and (row.get('review_sources') or row.get('review_cards')):
            if reviewed is None:
                return row
            if any(reviewed.values()):
                transaction.update(
                    ref,
                    {
                        **release,
                        **reviewed,
                        **_schedule(row, current + timedelta(seconds=REDRIVE_SECONDS)),
                        'last_outcome': 'failed',
                    },
                )
                return 'marks_owed'
            transaction.update(ref, reviewed)
            return None
        if outcome == 'completed':
            batch = row.get('owner_batch') or {}
            keys = list(batch)
            limit = len(keys) if limit is None else min(limit, len(keys))
            members = [client.collection(collection).document(key).get(transaction=transaction) for key in keys[:limit]]
            if erased_audio_source_ids is not None and (row.get('audio_source_ids') or []) != erased_audio_source_ids:
                # A late hold recorded more merge donors after this run claimed the job.
                transaction.update(ref, {**release, 'due_at': current, 'last_outcome': 'rearmed'})
                return False
            if collection in (ERASURE_COLLECTION, PARTIAL_ERASURE_COLLECTION):
                # A released hold must stop protecting this source only when its cascade actually finishes.
                user = client.collection('users').document(row['uid'])
                marker = user.collection(TOMBSTONES).document(row['conversation_id'])
                state = marker.get(transaction=transaction).to_dict() or {}
                if state.get('voice_pending'):
                    due = current + _redrive_delay(max(1, int(row.get('attempts') or 0)))
                    transaction.update(ref, {**release, **_schedule(row, due), 'last_outcome': 'rearmed'})
                    return False
                if (
                    erased_audio_source_ids is not None
                    and state.get('legal_hold_deferred') is True
                    and state.get('erasure_armed') is True
                ):
                    legal_holds.assert_legal_hold_inactive_transaction(transaction, client, uid=row['uid'])
                    conversation = user.collection('conversations').document(row['conversation_id'])
                    wider = collection == PARTIAL_ERASURE_COLLECTION and (
                        client.collection(ERASURE_COLLECTION).document(job).get(transaction=transaction).exists
                    )
                    if not wider and not conversation.get(transaction=transaction, field_paths=['deleted']).exists:
                        transaction.update(marker, {'legal_hold_deferred': False})
            if not row.get('post_window'):
                stage_queue_rows(
                    transaction,
                    queue,
                    'done',
                    accepted_at=getattr(snapshot, 'create_time', None),
                    disposition='deleted',
                )
            for member in members:
                if not member.exists:
                    continue
                other = member.to_dict() or {}
                covered = {name: batch[member.id].get(name) for name in ('armed_at', 'arm_revision')}
                if (
                    _arm(other) == covered
                    and not release_batch
                    and not (other.get('review_sources') or other.get('review_cards'))
                ):
                    transaction.delete(member.reference)
                else:  # Not covered, or deleted again while this pass ran: it still owes its own.
                    transaction.update(member.reference, _schedule(other, current))
            if len(keys) > limit:
                # Commit the remaining membership with each prefix so a crash cannot
                # lose the rest of the batch. Only the final prefix releases the leader.
                transaction.update(ref, {'owner_batch': {key: batch[key] for key in keys[limit:]}})
                return None
            transaction.delete(ref)
            return True
        if outcome == 'checkpointed':
            # Progress was made: hand off at once and restart the lost-task backoff.
            transaction.update(ref, {**release, **_schedule(row, current), 'attempts': 0})
            return False
        if not row.get('post_window'):
            stage_queue_rows(transaction, queue, 'noop')
        if outcome in {'busy', 'artifact_pending'}:
            wait = BUSY_RETRY_SECONDS if outcome == 'busy' else ARTIFACT_RETRY_SECONDS
            transaction.update(ref, {**release, **_schedule(row, current + timedelta(seconds=wait)), 'attempts': 0})
            return False
        wait = timedelta(seconds=HOLD_RECHECK_SECONDS if outcome == 'held' else REDRIVE_SECONDS)
        if outcome == 'failed' and row.get('post_window') is True:
            # Few delayed runs go at once: one that keeps failing must not hold a place every ten minutes.
            wait = _redrive_delay(max(1, int(row.get('attempts') or 0)))
        transaction.update(ref, {**release, **_schedule(row, current + wait)})
        return False

    while True:
        try:
            result = _in_transaction(client, body)
        except InvalidArgument as error:
            if collection != COLLECTION or not transaction_too_big(error) or limit is None or limit < 2:
                raise
            limit //= 2
        else:
            if isinstance(result, dict):
                reviewed = _publish_marks(client, result)
                continue
            if result == 'marks_owed':
                return None
            if result is not None:
                return result


class RunProgress:
    """The purge's view of one owned run: fenced checkpoints, segment records, units."""

    def __init__(
        self,
        client: Any,
        job: str,
        generation: int,
        token: str,
        uid: str,
        position: dict[str, Any] | None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        budget_seconds: float = RUN_BUDGET_SECONDS,
        started: float | None = None,
    ):
        self.client, self.job, self.generation, self.token, self.uid = client, job, generation, token, uid
        self.position = dict(position or {})
        self._clock, self._sleep = clock, sleep
        self._started = clock() if started is None else started  # the run's entry, admission included
        self._budget = budget_seconds
        self._checkpointed = False  # every run saves at least one step before honouring its budget

    def _ref(self) -> Any:
        return self.client.collection(COLLECTION).document(self.job)

    def _owned(self, transaction: Any) -> None:
        snapshot = self._ref().get(transaction=transaction)
        row = (snapshot.to_dict() or {}) if snapshot.exists else {}
        if int(row.get('generation') or 0) != self.generation or row.get('run_token') != self.token:
            raise RunSuperseded()
        if row.get('progress_arm') != _arm(row):
            raise RunSuperseded()

    @staticmethod
    def _renewal() -> dict[str, Any]:
        return {'lease_until': _now() + timedelta(seconds=LEASE_SECONDS)}

    def checkpoint(self, position: dict[str, Any], *, add_segments: tuple[str, Iterable[str]] | None = None) -> None:
        namespace, found = add_segments or ('', ())
        segment_ids = list(dict.fromkeys(found))

        def body(transaction):
            self._owned(transaction)
            for segment_id in segment_ids:
                transaction.set(
                    segment_ref(self.client, self.job, namespace, segment_id),
                    {'namespace': namespace, 'segment_id': segment_id},
                )
            transaction.update(self._ref(), {**self._renewal(), 'progress': position})

        try:
            _in_transaction(self.client, body)
        except InvalidArgument as error:
            if not transaction_too_big(error) or len(segment_ids) < 2:
                raise
            # Only the final subpage advances discovery. A crash replays idempotent
            # segment sets from the old cursor, including under a rollback worker.
            mid = len(segment_ids) // 2
            self.checkpoint(self.position, add_segments=(namespace, segment_ids[:mid]))
            self.checkpoint(position, add_segments=(namespace, segment_ids[mid:]))
            return
        self.position = dict(position)
        self._checkpointed = True

    def segments(self, namespace: str) -> set[str]:
        records = segment_records(self.job, namespace, firestore_client=self.client)
        return {str(record['segment_id']) for record in records if record.get('segment_id')}

    def pending_segments(self, namespace: str, limit: int) -> list[str]:
        records = segment_records(self.job, namespace, limit=limit, firestore_client=self.client)
        return [str(record['segment_id']) for record in records if record.get('segment_id')]

    def segments_done(self, namespace: str, segment_ids: Iterable[str]) -> None:
        done = list(segment_ids)

        def body(transaction):
            self._owned(transaction)
            for segment_id in done:
                transaction.delete(segment_ref(self.client, self.job, namespace, segment_id))
            transaction.update(self._ref(), self._renewal())

        try:
            _in_transaction(self.client, body)
        except InvalidArgument as error:
            if not transaction_too_big(error) or len(done) < 2:
                raise
            # Every binding in done was already erased under this unit's gate.
            mid = len(done) // 2
            self.segments_done(namespace, done[:mid])
            self.segments_done(namespace, done[mid:])

    @contextmanager
    def unit(self) -> Iterator[legal_holds.UnitAuthority]:
        # Erasures under the unit are fenced by its authority; see bounded_destructive_unit.
        with legal_holds.bounded_destructive_unit(
            self.uid, kind=GATE_KIND, wait_seconds=UNIT_GATE_WAIT_SECONDS
        ) as authority:

            def renew(transaction):
                self._owned(transaction)
                transaction.update(self._ref(), self._renewal())

            _in_transaction(self.client, renew)
            yield authority
        self._sleep(UNIT_YIELD_SECONDS)

    def settle_stuck(self, resolve: Callable[[str], bool]) -> None:
        """Settle a unit gate left held by an unknown remote outcome, under that gate's own token."""
        client = legal_holds.account_deletion_firestore_client()
        stuck = legal_holds.stuck_remote_erasure(self.uid, kind=GATE_KIND, firestore_client=client)
        if stuck is None:
            return
        token, target = stuck
        # Re-issuing the same generation-pinned delete: a definitive answer settles the old request too.
        if resolve(target):
            legal_holds.settle_stuck_remote_erasure(self.uid, kind=GATE_KIND, token=token, firestore_client=client)

    def expired(self) -> bool:
        return self._checkpointed and self._clock() - self._started >= self._budget


def _owes_segments(client: Any, job: str) -> bool:
    from database.batch_pipeline_purge import NAMESPACES

    return any(segment_records(job, namespace, limit=1, firestore_client=client) for namespace in NAMESPACES)


def _drop_segment_records(client: Any, job: str) -> None:
    from database.batch_pipeline_purge import NAMESPACES

    for namespace in NAMESPACES:
        while True:
            records = segment_records(job, namespace, limit=200, firestore_client=client)
            if not records:
                break
            batch = client.batch()
            for record in records:
                batch.delete(segment_ref(client, job, namespace, str(record.get('segment_id'))))
            batch.commit()


def owner_rows(uid: str, *, firestore_client: Any = None) -> list[Any]:
    """One owner's obligations. First-pass jobs share the single-field ``uid`` query; callers filter them."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = client.collection(COLLECTION).where(filter=firestore.FieldFilter('uid', '==', uid))
    return list(query.limit(OWNER_SCAN).stream())


def delayed_order(row: dict[str, Any]) -> datetime:
    """Oldest delete first: its 30th day comes first. Never moves, unlike the schedule."""
    started = row.get('post_window_started_at')
    return started if isinstance(started, datetime) else _scheduled_at(row) or _now()


def owner_batch(job: str, token: str, row: dict[str, Any], *, firestore_client: Any) -> dict[str, dict[str, Any]]:
    """The owner's oldest other due delayed jobs, which this run's traversal also covers.

    One traversal per owner at a time: the run gives way (``OwnerBusy``) to a live one,
    and a job without a cursor also to one that owes the rest of a saved traversal.

    Saved on the leading job, so a resumed cursor covers the same set. Followers
    get a new generation and a far schedule: if the leader dies they run on their
    own, and until then no other batch takes them. Every pass is idempotent, so a
    duplicate only repeats finished work.
    """
    queue = firestore_client.collection(COLLECTION)
    current = _now()
    resuming = unfinished(row)
    others = {
        snapshot.id: snapshot.to_dict() or {}
        for snapshot in owner_rows(row['uid'], firestore_client=firestore_client)
        if snapshot.id != job
    }
    cursors = [key for key, other in others.items() if unfinished(other)]
    if any(other.get('post_window') is True and lease_held(other, now=current) for other in others.values()):
        raise OwnerBusy()
    if cursors and not resuming:
        raise OwnerBusy()

    def owned(transaction: Any) -> None:
        if (queue.document(job).get(transaction=transaction).to_dict() or {}).get('run_token') != token:
            raise RunSuperseded()

    if cursors:
        # Traversals that were started side by side before there was one per owner. This one goes on; the
        # others become ordinary jobs again, because the next batch covers all of them in one traversal.
        def fold(transaction, limit):
            owned(transaction)
            snapshots = [queue.document(key).get(transaction=transaction) for key in cursors[:limit]]
            folded = []
            for snapshot in snapshots:
                other = snapshot.to_dict() or {}
                if unfinished(other) and not lease_held(other, now=current):
                    transaction.update(
                        snapshot.reference, {'progress': {'ns': 0}, 'owner_batch': firestore.DELETE_FIELD}
                    )
                    folded.append(snapshot.id)
            return folded

        for key in _owner_transaction(firestore_client, fold, min(len(cursors), OWNER_BATCH)):
            # Safe only after the rewind: a new traversal finds the same segments while their bindings exist.
            _drop_segment_records(firestore_client, key)
    saved = row.get('owner_batch')
    if saved is not None:
        return saved
    if resuming:
        return {}  # A partial cursor has already passed rows a new member might own.
    found = sorted((delayed_order(other), key) for key, other in others.items() if delayed_due(other, current))

    def body(transaction, limit):
        owned(transaction)
        snapshots = [queue.document(key).get(transaction=transaction) for _, key in found[:limit]]
        members: dict[str, dict[str, Any]] = {}
        for snapshot in snapshots:
            other = snapshot.to_dict() or {}
            if not delayed_due(other, current):
                continue
            members[snapshot.id] = {'conversation_id': other['conversation_id'], **_arm(other)}
            transaction.update(
                snapshot.reference,
                {
                    'generation': next_purge_generation(snapshot, other),
                    'attempts': 0,
                    **_schedule(other, current + timedelta(seconds=MAX_REDRIVE_SECONDS)),
                },
            )
        transaction.update(queue.document(job), {'owner_batch': members})
        return members

    return _owner_transaction(firestore_client, body, min(len(found), OWNER_BATCH))


class _SharedJournal:
    """A batch member's found segments go into the leader's journal without moving its cursor."""

    position: dict[str, Any] = {}

    def __init__(self, leader: RunProgress):
        self._leader = leader

    def checkpoint(self, position: dict[str, Any], *, add_segments: tuple[str, Iterable[str]] | None = None) -> None:
        self._leader.checkpoint(self._leader.position, add_segments=add_segments)


def run_job(
    job: str,
    generation: int,
    *,
    firestore_client: Any = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    budget_seconds: float = RUN_BUDGET_SECONDS,
) -> str:
    """Execute (or resume) one dispatched generation. Raises on a retryable failure."""
    from database.batch_go_privacy import push_conversation_deletion
    from database.batch_pipeline_conversation_purge import (
        ArtifactUploadPending,
        PurgeCheckpointed,
        purge_conversation,
        purge_conversations,
    )

    # The run's budget and its absolute RPC deadline start at entry: admission is debited too.
    started = clock()
    client = firestore_client if firestore_client is not None else get_firestore_client()
    # Units hold the gate; their ownership checks on this client honour the unit's RPC deadline.
    rpc_deadline.bind_firestore_client(client)
    with rpc_deadline.rpc_deadline(rpc_deadline.now() + budget_seconds + RUN_FINALIZE_SECONDS):
        claim, row, token = begin_run(job, generation, firestore_client=client)
        if claim != 'run' or row is None or token is None:
            return claim
        uid, conversation_id = str(row['uid']), str(row['conversation_id'])
        if row.get('review_sources') or row.get('review_cards'):
            # Only publish monotonic flags here. The fenced finish repeats discovery and settles the debt.
            with rpc_deadline.rpc_deadline(rpc_deadline.now() + min(5, budget_seconds / 4)):
                _publish_marks(client, row)
        post_window = row.get('post_window') is True
        progress = RunProgress(
            client,
            job,
            generation,
            token,
            uid,
            row.get('progress'),
            clock=clock,
            sleep=sleep,
            budget_seconds=budget_seconds,
            started=started,
        )

        def finish(outcome: str, **options: Any) -> bool | None:
            return finish_run(job, generation, token, outcome, firestore_client=client, **options)

        try:
            tombstone = client.collection('users').document(uid).collection(TOMBSTONES).document(conversation_id)
            if not tombstone.get().exists:
                # Account wipe removed the subtree after erasing every batch row it owned.
                # A saved batch was only partly covered: those jobs run on their own.
                _drop_segment_records(client, job)
                completed = finish('completed', release_batch=True)
                if completed is None:
                    return 'marks_owed'
                return 'no_tombstone' if completed else 'superseded'
            # Cheap preflight so a held obligation does not rescan; every unit re-checks under the gate.
            assert_account_deletion_permitted(uid)
            members: dict[str, Any] = {conversation_id: progress}
            if post_window:
                for member in owner_batch(job, token, row, firestore_client=client).values():
                    cid = member['conversation_id']
                    if client.collection('users').document(uid).collection(TOMBSTONES).document(cid).get().exists:
                        members[cid] = _SharedJournal(progress)
                purge_conversations(uid, members, progress, clock=clock, post_window=True)
            else:
                purge_conversation(uid, conversation_id, progress, clock=clock)
            if _owes_segments(client, job):
                raise RuntimeError('batch purge finished with segment erasure still recorded')
            # Every covered conversation owes its own notice; one failure keeps all the jobs.
            for cid in members:
                if not push_conversation_deletion(uid, cid):
                    raise RuntimeError('Go session purge notice unavailable')
            completed = finish('completed')
        except RunSuperseded:
            finish('checkpointed')  # re-arms rewind and redrive; another owner remains untouched
            return 'superseded'
        except LegalHoldActive:
            finish('held')
            return 'held'
        except OwnerBusy:
            finish('busy')
            return 'busy'
        except ArtifactUploadPending:
            finish('artifact_pending')
            return 'artifact_pending'
        except PurgeCheckpointed:
            finish('checkpointed')
            return 'checkpointed'
        except Exception as error:
            if transaction_too_big(error):
                if not finish(TRANSACTION_TOO_BIG):
                    return 'superseded'
                logger.error(
                    'conversation batch purge requires intervention job=%s outcome=%s', job, TRANSACTION_TOO_BIG
                )
                return TRANSACTION_TOO_BIG
            # Units acquire before erasing, so a unit that lost its gate wait erased nothing; progress is saved.
            if lost_gate_to_peer(error, uid):
                logger.info('conversation batch purge waiting for the account gate job=%s', job)
                finish('busy')
                return 'busy'
            _finish_failed(finish)
            raise
        except BaseException:
            _finish_failed(finish)
            raise
        if completed is None:
            return 'marks_owed'
        if not completed:
            return 'superseded'
        if post_window:
            POST_WINDOW_SWEEPS.labels('conversation_deleted').inc()
        else:
            PURGE_COMPLETED.labels('conversation_job').inc()
        return 'purged'


def _finish_failed(finish: Callable[[str], bool | None]) -> None:
    try:
        finish('failed')
    except Exception:
        pass  # The lease expires; the original failure is what the queue must see.


# SCA-7987: a foreground delete's audio erasure or a retention sweep holds the gate only for a short
# operation, exactly like a same-kind delete. Losing to one is a busy hand-off (durable due_at, HTTP 200),
# not a failure the queue retries as a 500. An account wipe or an unreadable gate stays a failure.
TRANSIENT_PEER_GATE_KINDS = frozenset({'audio_conversation_deletion', 'retention_cleanup'})


def lost_gate_to_peer(error: BaseException, uid: str) -> bool:
    if type(error).__name__ == 'HTTPException' and getattr(error, 'status_code', None) == 409:
        return True  # the cascade's nested gate mapped a same-account peer to account_gate_busy
    peers = TRANSIENT_PEER_GATE_KINDS if gate_peer_busy_enabled() else frozenset()
    try:
        return legal_holds.gate_busy_with_peer(error, uid, kind=GATE_KIND, peer_kinds=peers) is True
    except Exception:  # noqa: BLE001 - an unreadable gate is a plain failure (redriven)
        return False


def _erasure_transaction_expired(error: BaseException) -> bool:
    """Memory cleanup and exhausted retries can wrap the original Firestore error."""
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        if is_expired_transaction_error(current):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def run_erasure_job(
    job: str,
    generation: int,
    *,
    erase: Callable[..., None],
    hide: Callable[[str, str], None] | None = None,
    firestore_client: Any = None,
    collection: str = ERASURE_COLLECTION,
) -> str:
    """Erase one accepted or interrupted delete as its request would, serially under the account gate.

    ``erase(uid, conversation_id, audio_source_ids)`` acquires the gate (its
    acquisition re-checks the hold and refuses an account wipe's gate) and raises
    when it cannot. The cascade is idempotent, so a duplicate or superseded run
    only repeats finished steps behind the same gate. Raises on a retryable failure.

    ``hide(uid, conversation_id)`` runs when a legal hold keeps the delete from erasing. The hold can be newer
    than the accepted delete, or the request could not hide everything itself. It repeats at every check of the hold.
    """
    from database.conversation_tombstones import HeldMerge, MergeDepthExceeded, source_list

    client = firestore_client if firestore_client is not None else get_firestore_client()
    claim, row, token = begin_run(job, generation, firestore_client=client, collection=collection)
    if claim != 'run' or row is None or token is None:
        return claim
    uid, conversation_id = str(row['uid']), str(row['conversation_id'])
    audio_source_ids = []
    options = {'retract_memories': True} if row.get('retract_memories') is True else {}

    def finish(outcome: str, *, erased_audio_source_ids: list[str] | None = None) -> bool | None:
        return finish_run(
            job,
            generation,
            token,
            outcome,
            firestore_client=client,
            collection=collection,
            erased_audio_source_ids=erased_audio_source_ids,
        )

    try:
        audio_source_ids = source_list(row.get('audio_source_ids'))
        tombstone = client.collection('users').document(uid).collection(TOMBSTONES).document(conversation_id)
        if not tombstone.get().exists:
            # Account deletion supersedes: the wipe removed the subtree, tombstone included.
            return 'no_tombstone' if finish('completed') else 'superseded'
        assert_account_deletion_permitted(uid)
        fence = read_account_deletion_projection_fence(uid, db_client=client)
        if fence.status == ACCOUNT_DELETION_INVALID_STATUS:
            raise CanonicalApplyStateUnavailable('canonical apply account deletion marker is malformed')
        if fence.blocks_projection_writes:
            finish('held')
            return 'held'
        try:
            erase(uid, conversation_id, [str(source) for source in audio_source_ids], **options)
        except (LegalHoldActive, CanonicalApplyAccountDeletionBlocked):
            raise
        except Exception as error:
            # An expired read can also look like peer contention. Keep the same
            # durable handoff but let Cloud Tasks retry this generation too.
            if _erasure_transaction_expired(error):
                finish('busy')
                return 'expired_transaction'
            if not lost_gate_to_peer(error, uid):
                raise
            logger.info('conversation erasure waiting for the account gate job=%s', job)
            finish('busy')
            return 'busy'
    except (LegalHoldActive, CanonicalApplyAccountDeletionBlocked) as refusal:
        # Stays hidden (tombstone + deleted row) and retained; rechecked hourly.
        if hide is not None and isinstance(refusal, LegalHoldActive):
            try:
                hide(uid, conversation_id)
            except BaseException:
                _finish_failed(finish)
                raise
        finish('held')
        return 'held'
    except MergeDepthExceeded:
        finish('hop_limit')
        raise
    except HeldMerge:
        finish('held_merge')
        raise
    except BaseException:
        _finish_failed(finish)
        raise
    try:
        return 'erased' if finish('completed', erased_audio_source_ids=audio_source_ids) else 'superseded'
    except LegalHoldActive:
        finish('held')
        return 'held'


__all__ = [
    'COLLECTION',
    'DISPATCHED',
    'ERASURE_COLLECTION',
    'INTERRUPTED_DELETE_SECONDS',
    'PARTIAL_ERASURE_COLLECTION',
    'SESSION_AUDIO_COLLECTION',
    'RunProgress',
    'RunSuperseded',
    'accept_fields',
    'arm_fields',
    'begin_run',
    'claim_dispatch',
    'defer',
    'delayed_due',
    'delayed_order',
    'delayed_slot',
    'due_jobs',
    'erasure_job_id',
    'erasure_job_ref',
    'finish_run',
    'job_id',
    'job_ref',
    'lease_held',
    'owner_rows',
    'post_window_job',
    'run_erasure_job',
    'run_job',
    'segment_records',
    'unfinished',
]
