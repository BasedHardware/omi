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

The batch purge of an emptied recording needs a consumer that knows which units
other recordings share. A consumer from before that check must not run it, so
its rows carry ``recording``: their schedule and lease are in fields of their
own, and ``lease_until`` is far away. To an older reader such a row is never due
and always leased.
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

from google.cloud import firestore

from config.conversation_purge_switches import gate_peer_busy_enabled
from config.refactor_modes import default_off
from database.account_deletion_policy import ACCOUNT_DELETION_INVALID_STATUS
from database.account_deletion_projection_fence import read_account_deletion_projection_fence
from database.canonical_apply_errors import (
    CanonicalApplyAccountDeletionBlocked,
    CanonicalApplyStateUnavailable,
)
from database.privacy_check_metrics import (
    POST_WINDOW_SWEEPS,
    PURGE_COMPLETED,
    observe_post_window_pending,
    observe_session_audio_overdue,
    observe_session_audio_scan_failure,
)
from database._client import get_firestore_client
from database import rpc_deadline
from database import legal_holds
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted

logger = logging.getLogger(__name__)

COLLECTION = 'conversation_batch_purge_jobs'
# Accepted deletes owing their cascade erasure (a collection older code never reads).
ERASURE_COLLECTION = 'conversation_erasure_jobs'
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
# Off, no recording is emptied and the purges that emptied ones owe wait.
TEXT_ERASURE_ENV = 'DELETED_RECORDING_TEXT_ERASURE_ENABLED'
RECORDING_FIELD = 'recording'
NEVER = datetime(9999, 1, 1, tzinfo=timezone.utc)
# A purge reads every batch row its owner has (tens of thousands for a heavy owner), so
# the delayed pass walks an owner once for all of that owner's due conversations.
OWNER_BATCH = 200


class RunSuperseded(Exception):
    """This execution no longer owns the obligation; it must stop without writing."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def job_id(uid: str, conversation_id: str) -> str:
    return hashlib.sha256(f'{uid}\x00{conversation_id}'.encode()).hexdigest()[:40]


def job_ref(client: Any, uid: str, conversation_id: str) -> Any:
    return client.collection(COLLECTION).document(job_id(uid, conversation_id))


def erasure_job_id(uid: str, conversation_id: str) -> str:
    # Distinct from the batch-purge id, so no consumer can mistake one obligation for the other.
    return hashlib.sha256(f'erasure\x00{uid}\x00{conversation_id}'.encode()).hexdigest()[:40]


def erasure_job_ref(client: Any, uid: str, conversation_id: str) -> Any:
    return client.collection(ERASURE_COLLECTION).document(erasure_job_id(uid, conversation_id))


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


def recording_job_refs(client: Any, uid: str, conversation_id: str) -> tuple[Any, Any]:
    """The first and the delayed pass that an emptied recording owes."""
    keys = [f'{name}\x00{uid}\x00{conversation_id}' for name in ('recording', 'recording-post-window')]
    first, delayed = (hashlib.sha256(key.encode()).hexdigest()[:40] for key in keys)
    return client.collection(COLLECTION).document(first), client.collection(COLLECTION).document(delayed)


def recording_jobs(client: Any, uid: str, conversation_id: str) -> list[tuple[Any, dict[str, Any]]]:
    """Both passes with their fields, which only a consumer with the shared check runs."""
    passes = (arm_fields(uid, conversation_id), post_window_job(client, uid, conversation_id)[1])
    jobs = []
    for ref, fields in zip(recording_job_refs(client, uid, conversation_id), passes):
        due = fields.pop('post_window_due_at', None) or fields['due_at']
        del fields['due_at']
        jobs.append((ref, {**fields, RECORDING_FIELD: True, 'recording_due_at': due, 'lease_until': NEVER}))
    return jobs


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


def _post_window_due(row: dict) -> datetime | None:
    started = row.get('post_window_started_at')
    if row.get('post_window') is True and isinstance(started, datetime):
        return _post_window_slot(str(row.get('uid')), started)
    return None


def _schedule(row: dict, at: datetime) -> dict[str, Any]:
    if row.get(RECORDING_FIELD):
        return {'recording_due_at': at}
    if row.get('post_window') is True:
        return {'post_window_due_at': at, 'due_at': firestore.DELETE_FIELD}
    return {'due_at': at}


def _scheduled_at(row: dict) -> datetime | None:
    if row.get(RECORDING_FIELD):
        return row.get('recording_due_at')
    if row.get('post_window') is True and 'post_window_due_at' in row:
        return row.get('post_window_due_at')
    return row.get('due_at')


def _lease(row: dict, until: datetime | None) -> dict[str, Any]:
    return {'recording_lease_until' if row.get(RECORDING_FIELD) else 'lease_until': until}


def _leased_until(row: dict) -> datetime | None:
    return row.get('recording_lease_until' if row.get(RECORDING_FIELD) else 'lease_until')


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
    recordings: bool = False,
) -> list[Any]:
    """Obligations whose next dispatch is due, oldest first (single-field ``due_at`` index)."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    queue = client.collection(collection)
    field = 'recording_due_at' if recordings else 'post_window_due_at' if post_window else 'due_at'
    session_audio = collection == SESSION_AUDIO_COLLECTION
    try:
        query = queue.where(filter=firestore.FieldFilter(field, '<=', now or _now())).order_by(field).limit(limit)
        rows = list(query.stream())
    except Exception:
        if session_audio:
            observe_session_audio_scan_failure()
        raise
    if collection == COLLECTION and not post_window and not recordings:
        observe_post_window_pending(queue, 'post_window_due_at', 'conversation_execution')
    if session_audio:
        observe_session_audio_overdue(queue, now or _now())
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
    lease_until = _leased_until(row)
    return lease_until is not None and lease_until > (now or _now())


def next_purge_generation(snapshot: Any, row: dict[str, Any]) -> int:
    # A completed obligation can be recreated at the same path while Tasks still
    # reserves its name. Use the server version, including for sealed followers.
    elapsed = snapshot.update_time - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return max(int(row.get('generation') or 0) + 1, elapsed // timedelta(microseconds=1))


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
        post_window_due = _post_window_due(row)
        if post_window_due is not None and post_window_due > current:
            transaction.update(ref, _schedule(row, post_window_due))
            return None
        lease_until = _leased_until(row)
        if due is None or due > current or (lease_until is not None and lease_until > current):
            return None
        generation = (
            next_purge_generation(snapshot, row) if collection == COLLECTION else int(row.get('generation') or 0) + 1
        )
        attempts = int(row.get('attempts') or 0) + 1
        transaction.update(
            ref,
            {
                'generation': generation,
                'attempts': attempts,
                **_schedule(row, current + _redrive_delay(attempts)),
                'dispatched_at': current,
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
        if generation is not None and int(row.get('generation') or 0) != generation:
            return
        if observed is not None:
            if _arm(row) != _arm(observed) or lease_held(row, now=now):
                return
            expected = _scheduled_at(observed)
            if generation != observed.get('generation'):
                expected = row['dispatched_at'] + _redrive_delay(row['attempts'])
            if _scheduled_at(row) != expected or row.get('last_outcome') != observed.get('last_outcome'):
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
    """Take ownership of ``generation``: (run|missing|superseded|paused|in_progress, row, run_token)."""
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
        if row.get(RECORDING_FIELD) and not default_off(TEXT_ERASURE_ENV):
            return 'paused', row, None  # Queued before the switch went off. The row waits for it.
        post_window_due = _post_window_due(row)
        if post_window_due is not None and post_window_due > current:
            return 'superseded', row, None
        lease_until = _leased_until(row)
        if lease_until is not None and lease_until > current:
            return 'in_progress', row, None
        lease_until = current + timedelta(seconds=LEASE_SECONDS)
        due = _scheduled_at(row)
        progress_fields = {}
        if collection == COLLECTION:
            arm = _arm(row)
            # An unversioned legacy cursor cannot prove which arm it covered.
            # Rewind discovery once; segment journals remain owed and untouched.
            if row.get('progress_arm') != arm:
                row['progress'] = {}
            row['progress_arm'] = arm
            progress_fields = {'progress': row.get('progress') or {}, 'progress_arm': arm}
        transaction.update(
            ref,
            {
                'run_token': token,
                'lease_generation': generation,
                **_lease(row, lease_until),
                **_schedule(row, max(lease_until, due or lease_until)),
                **progress_fields,
            },
        )
        return 'run', row, token

    return _in_transaction(client, body)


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
) -> bool:
    """Record the owning run's outcome; only ``completed`` removes the obligation. False if not owner."""
    if outcome not in {'completed', 'held', 'failed', 'checkpointed', 'busy', 'artifact_pending'}:
        raise ValueError('invalid purge outcome')
    client = firestore_client if firestore_client is not None else get_firestore_client()
    current = now or _now()
    ref = client.collection(collection).document(job)

    def body(transaction):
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
                    **_lease(row, None),
                    **_schedule(row, max(current, _post_window_due(row) or current)),
                    'attempts': 0,
                    'last_outcome': 'rearmed',
                },
            )
            return False
        release = {'run_token': None, 'lease_generation': None, **_lease(row, None), 'last_outcome': outcome}
        queue = 'conversation_batch_purge' if collection == COLLECTION else 'conversation_erasure'
        if outcome == 'completed':
            batch = row.get('owner_batch') or {}
            members = [client.collection(collection).document(key).get(transaction=transaction) for key in batch]
            if erased_audio_source_ids is not None and (row.get('audio_source_ids') or []) != erased_audio_source_ids:
                # A late hold recorded more merge donors after this run claimed the job.
                transaction.update(ref, {**release, 'due_at': current, 'last_outcome': 'rearmed'})
                return False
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
                if _arm(other) == {name: batch[member.id].get(name) for name in ('armed_at', 'arm_revision')}:
                    transaction.delete(member.reference)
                else:  # Deleted again while this pass ran: it still owes its own.
                    transaction.update(member.reference, _schedule(other, current))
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
        wait = HOLD_RECHECK_SECONDS if outcome == 'held' else REDRIVE_SECONDS
        transaction.update(ref, {**release, **_schedule(row, current + timedelta(seconds=wait))})
        return False

    return _in_transaction(client, body)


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
        recording: bool = False,
    ):
        self.client, self.job, self.generation, self.token, self.uid = client, job, generation, token, uid
        self.position = dict(position or {})
        self._clock, self._sleep = clock, sleep
        self._started = clock() if started is None else started  # the run's entry, admission included
        self._budget = budget_seconds
        self._recording = recording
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

    def _renewal(self) -> dict[str, Any]:
        return _lease({RECORDING_FIELD: self._recording}, _now() + timedelta(seconds=LEASE_SECONDS))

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

        _in_transaction(self.client, body)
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

        _in_transaction(self.client, body)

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


def owner_batch(job: str, token: str, row: dict[str, Any], *, firestore_client: Any) -> dict[str, dict[str, Any]]:
    """The owner's other due delayed jobs that this run's traversal also covers.

    Saved on the leading job, so a resumed cursor covers the same set. Followers
    get a new generation and a far schedule: if the leader dies they run on their
    own. Every pass is idempotent, so a duplicate only repeats finished work.
    """
    saved = row.get('owner_batch')
    if saved is not None:
        return saved
    if row.get('progress') not in (None, {}, {'ns': 0}):
        return {}  # A partial cursor has already passed rows a new member might own.
    queue = firestore_client.collection(COLLECTION)
    current = _now()

    def due(other: dict[str, Any]) -> bool:
        first = _post_window_due(other)
        # Only recordings with recordings: an older consumer may resume any other leader.
        same = bool(other.get(RECORDING_FIELD)) == bool(row.get(RECORDING_FIELD))
        return (
            same and other.get('post_window') is True and (first is None or first <= current) and not lease_held(other)
        )

    found = [
        snapshot.reference
        for snapshot in queue.where(filter=firestore.FieldFilter('uid', '==', row['uid']))
        .limit(OWNER_BATCH * 3)  # first-pass jobs share the query
        .stream()
        if snapshot.id != job and due(snapshot.to_dict() or {})
    ][:OWNER_BATCH]

    def body(transaction):
        leader = queue.document(job)
        if (leader.get(transaction=transaction).to_dict() or {}).get('run_token') != token:
            raise RunSuperseded()
        snapshots = [reference.get(transaction=transaction) for reference in found]
        members: dict[str, dict[str, Any]] = {}
        for snapshot in snapshots:
            other = snapshot.to_dict() or {}
            if not snapshot.exists or not due(other):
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
        transaction.update(leader, {'owner_batch': members})
        return members

    return _in_transaction(firestore_client, body)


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
            recording=row.get(RECORDING_FIELD) is True,
        )

        def finish(outcome: str) -> bool:
            return finish_run(job, generation, token, outcome, firestore_client=client)

        try:
            tombstone = client.collection('users').document(uid).collection(TOMBSTONES).document(conversation_id)
            if not tombstone.get().exists:
                # Account wipe removed the subtree after erasing every batch row it owned.
                _drop_segment_records(client, job)
                return 'no_tombstone' if finish('completed') else 'superseded'
            # Cheap preflight so a held obligation does not rescan; every unit re-checks under the gate.
            assert_account_deletion_permitted(uid)
            members: dict[str, Any] = {conversation_id: progress}
            if post_window:
                for member in owner_batch(job, token, row, firestore_client=client).values():
                    cid = member['conversation_id']
                    if client.collection('users').document(uid).collection(TOMBSTONES).document(cid).get().exists:
                        members[cid] = _SharedJournal(progress)
            if row.get(RECORDING_FIELD):
                from database.conversations_v3_text_erasure import emptied

                members = {cid: members[cid] for cid in emptied(uid, members, firestore_client=client)}
                if not members:
                    return 'reopened' if finish('completed') else 'superseded'
            if post_window:
                purge_conversations(uid, members, progress, clock=clock, post_window=True)
            else:
                purge_conversation(uid, conversation_id, progress, clock=clock)
            if _owes_segments(client, job):
                raise RuntimeError('batch purge finished with segment erasure still recorded')
            # Every covered conversation owes its own notice; one failure keeps all the jobs.
            for cid in members:
                if not push_conversation_deletion(uid, cid):
                    raise RuntimeError('Go session purge notice unavailable')
            if post_window and row.get(RECORDING_FIELD):
                from utils.conversations.v3 import recording_text

                recording_text.settle_delayed(uid, members)
        except RunSuperseded:
            finish('checkpointed')  # re-arms rewind and redrive; another owner remains untouched
            return 'superseded'
        except LegalHoldActive:
            finish('held')
            return 'held'
        except ArtifactUploadPending:
            finish('artifact_pending')
            return 'artifact_pending'
        except PurgeCheckpointed:
            finish('checkpointed')
            return 'checkpointed'
        except Exception as error:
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
        if not finish('completed'):
            return 'superseded'
        if post_window:
            POST_WINDOW_SWEEPS.labels('conversation_deleted').inc()
        else:
            PURGE_COMPLETED.labels('conversation_job').inc()
        return 'purged'


def _finish_failed(finish: Callable[[str], bool]) -> None:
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


def run_erasure_job(
    job: str,
    generation: int,
    *,
    erase: Callable[[str, str, list[str]], None],
    firestore_client: Any = None,
) -> str:
    """Erase one accepted delete: the request's own cascade, serially under the account gate.

    ``erase(uid, conversation_id, audio_source_ids)`` acquires the gate (its
    acquisition re-checks the hold and refuses an account wipe's gate) and raises
    when it cannot. The cascade is idempotent, so a duplicate or superseded run
    only repeats finished steps behind the same gate. Raises on a retryable failure.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    claim, row, token = begin_run(job, generation, firestore_client=client, collection=ERASURE_COLLECTION)
    if claim != 'run' or row is None or token is None:
        return claim
    uid, conversation_id = str(row['uid']), str(row['conversation_id'])
    audio_source_ids = row.get('audio_source_ids') or []

    def finish(outcome: str, *, erased_audio_source_ids: list[str] | None = None) -> bool:
        return finish_run(
            job,
            generation,
            token,
            outcome,
            firestore_client=client,
            collection=ERASURE_COLLECTION,
            erased_audio_source_ids=erased_audio_source_ids,
        )

    try:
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
            erase(uid, conversation_id, [str(source) for source in audio_source_ids])
        except (LegalHoldActive, CanonicalApplyAccountDeletionBlocked):
            raise
        except Exception as error:
            if not lost_gate_to_peer(error, uid):
                raise
            logger.info('conversation erasure waiting for the account gate job=%s', job)
            finish('busy')
            return 'busy'
    except (LegalHoldActive, CanonicalApplyAccountDeletionBlocked):
        # Stays hidden (tombstone + deleted row) and retained; rechecked hourly.
        finish('held')
        return 'held'
    except BaseException:
        _finish_failed(finish)
        raise
    return 'erased' if finish('completed', erased_audio_source_ids=audio_source_ids) else 'superseded'


__all__ = [
    'COLLECTION',
    'ERASURE_COLLECTION',
    'SESSION_AUDIO_COLLECTION',
    'RunProgress',
    'RunSuperseded',
    'accept_fields',
    'arm_fields',
    'begin_run',
    'claim_dispatch',
    'defer',
    'due_jobs',
    'erasure_job_id',
    'erasure_job_ref',
    'finish_run',
    'job_id',
    'job_ref',
    'lease_held',
    'post_window_job',
    'run_erasure_job',
    'run_job',
    'segment_records',
]
