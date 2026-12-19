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

from google.api_core.exceptions import TooManyRequests
from google.cloud import firestore

from config.conversation_purge_switches import gate_peer_busy_enabled
from config.firestore_read_levers import lever_enabled
from database.account_deletion_policy import ACCOUNT_DELETION_INVALID_STATUS
from database.account_deletion_projection_fence import read_account_deletion_projection_fence
from database.canonical_apply_errors import (
    CanonicalApplyAccountDeletionBlocked,
    CanonicalApplyStateUnavailable,
)
from database.privacy_check_metrics import POST_WINDOW_SWEEPS, PURGE_COMPLETED, observe_post_window_pending
from database._client import get_firestore_client
from database import rpc_deadline
from database import legal_holds
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted

logger = logging.getLogger(__name__)

COLLECTION = 'conversation_batch_purge_jobs'
# Accepted deletes owing their cascade erasure (a collection older code never reads).
ERASURE_COLLECTION = 'conversation_erasure_jobs'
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


def post_window_job(client: Any, uid: str, conversation_id: str) -> tuple[Any, dict[str, Any]]:
    """A separate obligation survives completion or rollback of the first pass."""
    current = _now()
    fields = arm_fields(uid, conversation_id, current)
    fields.update(
        post_window=True,
        due_at=firestore.DELETE_FIELD,
        post_window_due_at=current + POST_WINDOW_DELAY,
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
        return started + POST_WINDOW_DELAY
    return None


def _schedule(row: dict, at: datetime) -> dict[str, Any]:
    if row.get('post_window') is True:
        return {'post_window_due_at': at, 'due_at': firestore.DELETE_FIELD}
    return {'due_at': at}


def _scheduled_at(row: dict) -> datetime | None:
    if row.get('post_window') is True and 'post_window_due_at' in row:
        return row.get('post_window_due_at')
    return row.get('due_at')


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
    """Obligations whose next dispatch is due, oldest first (single-field ``due_at`` index)."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    queue = client.collection(collection)
    field = 'post_window_due_at' if post_window else 'due_at'
    query = queue.where(filter=firestore.FieldFilter(field, '<=', now or _now())).order_by(field).limit(limit)
    rows = list(query.stream())
    if collection == COLLECTION and not post_window:
        observe_post_window_pending(queue, 'post_window_due_at', 'conversation_execution')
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


def next_purge_generation(snapshot: Any, row: dict[str, Any]) -> int:
    # A completed obligation can be recreated at the same path while Tasks still
    # reserves its name. Use the server version, including for sealed followers.
    elapsed = snapshot.update_time - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return max(int(row.get('generation') or 0) + 1, elapsed // timedelta(microseconds=1))


def throttle_seconds(attempts: int) -> int:
    return (60, 120, 240, 300)[max(0, min(attempts - 1, 3))]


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
        if row.get('post_window') is True and not lever_enabled('bpp_late_erasure_execute'):
            if 'due_at' in row:
                transaction.update(ref, _schedule(row, max(due or current, post_window_due or current)))
            return None
        if post_window_due is not None and post_window_due > current:
            transaction.update(ref, _schedule(row, post_window_due))
            return None
        lease_until = row.get('lease_until')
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
        if row.get('post_window') is True and not lever_enabled('bpp_late_erasure_execute'):
            return 'superseded', row, None
        post_window_due = _post_window_due(row)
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
            if row.get('progress_arm') != arm:
                row['progress'] = {}
            row['progress_arm'] = arm
            progress_fields = {'progress': row.get('progress') or {}, 'progress_arm': arm}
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
    """True for an owned completion or throttle handoff. Only completion removes the obligation."""
    if outcome not in {'completed', 'held', 'failed', 'checkpointed', 'busy', 'artifact_pending', 'throttled'}:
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
                    'lease_until': None,
                    **_schedule(row, max(current, _post_window_due(row) or current)),
                    'attempts': 0,
                    'last_outcome': 'rearmed',
                },
            )
            return False
        release = {'run_token': None, 'lease_generation': None, 'lease_until': None, 'last_outcome': outcome}
        queue = 'conversation_batch_purge' if collection == COLLECTION else 'conversation_erasure'
        if outcome == 'completed':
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
            transaction.delete(ref)
            return True
        if outcome == 'checkpointed':
            # Progress was made: hand off at once and restart the lost-task backoff.
            transaction.update(ref, {**release, **_schedule(row, current), 'attempts': 0})
            return False
        if not row.get('post_window'):
            stage_queue_rows(transaction, queue, 'noop')
        if outcome == 'throttled':
            # A duplicate delivery bypasses due_at. Even rollback workers check lease_until.
            due = current + timedelta(seconds=throttle_seconds(row.get('attempts', 0)))
            transaction.update(ref, {**release, **_schedule(row, due), 'lease_until': due})
            return True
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
        post_window: bool = False,
    ):
        self.client, self.job, self.generation, self.token, self.uid = client, job, generation, token, uid
        self.position = dict(position or {})
        self._clock, self._sleep = clock, sleep
        self._started = clock() if started is None else started  # the run's entry, admission included
        self._budget = budget_seconds
        self._checkpointed = False  # every run saves at least one step before honouring its budget
        self._post_window = post_window

    def _ref(self) -> Any:
        return self.client.collection(COLLECTION).document(self.job)

    def _owned(self, transaction: Any) -> dict[str, Any]:
        self._require_execution()
        snapshot = self._ref().get(transaction=transaction)
        row = (snapshot.to_dict() or {}) if snapshot.exists else {}
        if int(row.get('generation') or 0) != self.generation or row.get('run_token') != self.token:
            raise RunSuperseded()
        if row.get('progress_arm') != _arm(row):
            raise RunSuperseded()
        return row

    def _require_execution(self) -> None:
        if self._post_window and not lever_enabled('bpp_late_erasure_execute'):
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
        self._require_execution()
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
        self._require_execution()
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
    from database.batch_pipeline_conversation_purge import ArtifactUploadPending, PurgeCheckpointed, purge_conversation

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
            post_window=post_window,
        )

        def finish(outcome: str) -> bool:
            return finish_run(job, generation, token, outcome, firestore_client=client)

        try:
            tombstone = client.collection('users').document(uid).collection(TOMBSTONES).document(conversation_id)
            has_tombstone = tombstone.get().exists
            if not has_tombstone:
                # Account wipe removed the subtree after erasing every batch row it owned.
                _drop_segment_records(client, job)
            else:
                # Cheap preflight so a held obligation does not rescan; every unit re-checks under the gate.
                assert_account_deletion_permitted(uid)
                if post_window:
                    purge_conversation(uid, conversation_id, progress, clock=clock, post_window=True)
                else:
                    purge_conversation(uid, conversation_id, progress, clock=clock)
                if _owes_segments(client, job):
                    raise RuntimeError('batch purge finished with segment erasure still recorded')
                if not push_conversation_deletion(uid, conversation_id):
                    raise RuntimeError('Go session purge notice unavailable')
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
        except TooManyRequests:
            return 'throttled' if finish('throttled') else 'superseded'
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
        if not has_tombstone:
            return 'no_tombstone'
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
