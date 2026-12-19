"""Firestore ``Outbox`` (contract (b)) for ``OutboxKind.PROVIDER_STT``; lane 8 owns it (lead ruling 10-19).

One row per provider unit, keyed by its batch segment id, in ``batch_pipeline_{stage}_provider_stt_outbox`` so
dev and prod (which share a Firestore project) never claim each other's rows. The row is the state; a Cloud Task
``pst-{row_id[:32]}-{wake_token}`` (with a sequence suffix for running retries) is only a wake.
Behind ``database.outbox_firestore.FirestoreOutbox`` / ``firestore_outbox`` with the same seam as the enrichment
outbox: ``client``, ``privacy_blocked`` and ``create_wake`` are injectable.

Invariants (contract (b)): every mutation after a claim is fenced by ``lease_token``; a stale wake token is
``STALE``; a live foreign lease is ``BUSY``; ``defer`` mints a new wake token; a transactional ``enqueue`` writes
in the caller's transaction and the caller wakes after commit; privacy-fenced rows are discarded at claim and
sweep. A provider unit is admitted exactly once, so a second ``enqueue`` of an open row coalesces with no new wake.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import re
import uuid
from typing import Any, Callable, Literal, Mapping

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config.batch_pipeline_retention import LIFECYCLE_SECONDS
from config.policy import kill_switch, sweep_age
from database.outbox import Claim, EnqueueResult, OutboxKind, Outcome, SweepCounts
from utils import provider_stt_tasks
from utils.batch_pipeline.input_retention import age_deleted, invalid_staged_clock, staged_enqueue
from utils.observability.queue_flow import record_queue_rows
from utils.observability.sweep_age import skip_ancient

Row = dict[str, Any]
_ROW_ID = re.compile('[0-9a-f]{64}')
_TOKEN = re.compile('[0-9a-f]{32}')
OPEN, CLOSED = 'open', 'closed'
TABLE = 'provider_stt_outbox'
TASK_PREFIX = 'pst'
OUTBOX_SUFFIX = f'_{TABLE}'
CLOSED_RETENTION = timedelta(days=14)
HOLD_REASONS = ('funding_hold', 'vendor_hold')
RUNNING_RECOVERY_PAGE_SIZE = 25
# Held jobs are cheap to page (one field read each); 100 per two-minute pass rotates ~3,000 holds an hour.
HELD_RECOVERY_PAGE_SIZE = 100
# A wake younger than this may still be queued (Cloud Tasks backoff); the sweep leaves it alone.
REWAKE_AFTER_SECONDS = 600.0


def collection_name(stage: str | None = None) -> str:
    if stage is None:
        from utils.sync.stage import current_stage

        stage = current_stage()
    return f'batch_pipeline_{stage}{OUTBOX_SUFFIX}'


def task_name(row_id: str, wake_token: str, *, sequence: int = 0) -> str:
    suffix = f'-r{sequence}' if sequence else ''
    return f'{TASK_PREFIX}-{row_id[:32]}-{wake_token}{suffix}'


def _new_row(row_id: str, owner_id: str, available_at: float, policy_id: str | None, now: float) -> Row:
    return {
        'kind': OutboxKind.PROVIDER_STT.value,
        'segment_id': row_id,
        'owner_id': owner_id,
        'state': OPEN,
        'due_at': available_at,
        'task_token': uuid.uuid4().hex,
        'woken_at': now,
        'lease_token': None,
        'lease_until': 0.0,
        'attempts': 0,
        'policy_id': policy_id,
        'created_at': now,
        'closed_reason': None,
    }


def _ready_to_rewake(row: Row, now: float) -> bool:
    return (
        row.get('due_at', 0) <= now
        and row.get('lease_until', 0) <= now
        and now - float(row.get('woken_at') or 0) >= REWAKE_AFTER_SECONDS
    )


def _held_overdue(job: Mapping[str, Any], now: float) -> bool:
    """A held job whose redrive is past due by more than a queued wake's grace (its wake was lost)."""
    if job.get('state') != 'vendor_held':
        return False
    hold = job.get('vendor_hold')
    redrive_at = hold.get('redrive_at') if isinstance(hold, Mapping) else None
    if isinstance(redrive_at, bool) or not isinstance(redrive_at, (int, float)) or not math.isfinite(redrive_at):
        return True  # A malformed hold cannot prove a live wake; the consumer redrives it now.
    return now - redrive_at >= REWAKE_AFTER_SECONDS


def _held_inside_retention(job: Mapping[str, Any], now: float) -> bool:
    """The staged audio is provably kept, or inside the lifecycle by the input-retention contract's staging clock.

    ``staged_enqueue`` prefers ``audio_staged_at`` and falls back to the legacy enqueue time; an invalid staging
    clock, audio outside the staging bucket, or ``session-staging/`` audio at or past the lifecycle is not provable,
    so the hold is left for its owner's expiry instead of re-armed.
    """
    staged = staged_enqueue(dict(job))
    if invalid_staged_clock(dict(job)) or staged is None:
        return False
    return not age_deleted(dict(job)) or now - staged < LIFECYCLE_SECONDS


def _held_recoverable(job: Mapping[str, Any], now: float) -> bool:
    return _held_overdue(job, now) and _held_inside_retention(job, now)


def _stable_running_wakes() -> bool:
    return kill_switch('BATCH_PROVIDER_RUNNING_STABLE_WAKE_ENABLED', log=False)


def _rearm_wake(row: Row, now: float, *, running: bool = False) -> Row:
    fresh = {**row, 'woken_at': now, 'lease_token': None, 'lease_until': 0.0}
    # A dispatch retry is not proof of lease loss. Both sweeps may beat the queued task.
    # Keep its claim token, but always give the retry a distinct Cloud Tasks name.
    sequence = fresh.pop('running_wake_sequence', None)
    stable = (running or sequence is not None) and _stable_running_wakes()
    if stable and not row.get('lease_token'):
        fresh['running_wake_sequence'] = (sequence or 0) + 1
    else:
        fresh['task_token'] = uuid.uuid4().hex
        if stable:  # Expired worker. Fence its deliveries and start a new sequence.
            fresh['running_wake_sequence'] = 0
    return fresh


def _flow_events(old: Row | None, new: Row | None) -> tuple[str, ...]:
    def membership(row):
        if row and row.get('state') == OPEN:
            return 'parked' if row.get('deferred_reason') in HOLD_REASONS else 'live'
        return None

    before, after = membership(old), membership(new)
    if before == 'live' and after != 'live':
        return ('parked',) if after == 'parked' else ('done',)
    if after == 'live' and before != 'live':
        return ('released',) if before == 'parked' else ('in',)
    if before == 'parked' and new and new.get('state') == CLOSED and new.get('closed_reason') == 'processed':
        # A lease only permits another policy check. A fenced processed ack proves
        # that the worker progressed past the hold and drained it on the same visit.
        return ('released', 'done')
    return ()


def _claim(row: Mapping[str, Any]) -> Claim:
    return Claim(
        kind=OutboxKind.PROVIDER_STT,
        row_id=row['segment_id'],
        lease_token=row['lease_token'],
        wake_token=row['task_token'],
        attempt=int(row['attempts']),
        lease_until=float(row['lease_until']),
        owner_id=row['owner_id'],
        # deferred_reason tells the stage how the unit's last delivery ended (slot-wait precheck).
        payload={
            'segment_id': row['segment_id'],
            **({'deferred_reason': cause} if (cause := row.get('deferred_reason')) else {}),
        },
        policy_id=row.get('policy_id'),
    )


def _holds(row: Mapping[str, Any] | None, claim: Claim) -> bool:
    return bool(
        row
        and row.get('state') == OPEN
        and row.get('lease_token') == claim.lease_token
        and row.get('task_token') == claim.wake_token
    )


class FirestoreProviderSttOutbox:
    kind = OutboxKind.PROVIDER_STT

    def __init__(
        self,
        client: Any = None,
        *,
        privacy_blocked: Callable[[str, Mapping[str, Any]], bool] | None = None,
        create_wake: Callable[[str, str, float], None] | None = None,
        collection: str | None = None,
    ):
        self._bound_client = client
        self._privacy_blocked = privacy_blocked
        self._create_wake = create_wake
        self._collection = collection
        # The production factory caches this instance across maintenance ticks.
        self._sweep_cursor: Any = None
        self._running_cursor: Any = None
        self._held_cursor: Any = None

    # --- plumbing -------------------------------------------------------------------------------
    def _client(self) -> Any:
        if self._bound_client is not None:
            return self._bound_client
        from database._client import get_data_plane_firestore_client

        return get_data_plane_firestore_client()

    def _ref(self, row_id: str, client: Any = None) -> Any:
        return (client or self._client()).collection(self._collection or collection_name()).document(row_id)

    def _mutate(
        self, row_id: str, operation: Callable[[Row | None], tuple[Row | None, Any]], *, deferred_visit: bool = False
    ) -> Any:
        from database.outbox_cas import mutate

        def planned(old):
            new, result = operation(old)
            return new, (
                result,
                _flow_events(old, new),
                (old or {}).get('created_at'),
                (new or {}).get('closed_reason'),
            )

        result, events, created_at, closed_reason = mutate(self._ref(row_id), planned)
        if deferred_visit and result and not events:
            events = ('noop',)
        for event in events:
            if event == 'done':
                disposition = {'privacy_blocked': 'deleted', 'superseded': 'retired'}.get(closed_reason, 'done')
                record_queue_rows('provider_stt_outbox', event, accepted_at=created_at, disposition=disposition)
            else:
                record_queue_rows('provider_stt_outbox', event)
        return result

    def _wake(self, row: Mapping[str, Any]) -> None:
        if self._create_wake is not None:
            self._create_wake(row['segment_id'], row['task_token'], float(row['due_at']))
            return
        provider_stt_tasks.create_wake(
            row['segment_id'],
            row['task_token'],
            due_at=float(row['due_at']),
            sequence=row.get('running_wake_sequence', 0),
        )

    def _blocked(self, row_id: str, owner_id: str, *, transaction=None) -> bool:
        if self._privacy_blocked is not None:
            # Contract (b) seam: (owner_id, payload). Provider rows carry no conversation in the payload.
            return self._privacy_blocked(owner_id, {'segment_id': row_id})
        from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed

        client = self._client()
        try:
            assert_batch_write_allowed(client, transaction, owner_id, allow_token_mint=transaction is None)
        except BatchPrivacyBlocked:
            return True
        return False

    @staticmethod
    def _close(row: Mapping[str, Any], reason: str, now: float) -> Row:
        return {
            **row,
            'state': CLOSED,
            'closed_reason': reason,
            'closed_at': now,
            'expires_at': datetime.fromtimestamp(now, tz=timezone.utc) + CLOSED_RETENTION,
            'lease_token': None,
            'lease_until': 0.0,
        }

    def _discard_blocked(self, row_id: str, row: Row, now: float) -> bool:
        def close(old: Row | None) -> tuple[Row | None, bool]:
            if not old or old.get('state') != OPEN or old.get('task_token') != row.get('task_token'):
                return old, False
            return self._close(old, 'privacy_blocked', now), True

        return self._mutate(row_id, close)

    @staticmethod
    def owns_claim_in_transaction(tx, claim: Claim, now: float) -> bool:
        row = tx.get(TABLE, claim.row_id)
        return _holds(row, claim) and row.get('owner_id') == claim.owner_id and row.get('lease_until', 0) > now

    @classmethod
    def park_in_transaction(cls, tx, claim: Claim, now: float) -> bool:
        if not cls.owns_claim_in_transaction(tx, claim, now):
            return False
        row = tx.get(TABLE, claim.row_id)
        tx.put(TABLE, claim.row_id, cls._close(row, 'allowance_held', now))
        return True

    @staticmethod
    def reopen_in_transaction(tx, job: dict, now: float) -> str:
        segment = job['segment_id']
        row = _new_row(segment, job['owner_id'], now, (job.get('policy') or {}).get('policy_id'), now)
        tx.put(TABLE, segment, row)
        return row['task_token']

    # --- producers ------------------------------------------------------------------------------
    def enqueue(
        self,
        dedupe_key: str,
        owner_id: str,
        payload: Mapping[str, Any],
        available_at: float,
        *,
        policy_id: str | None = None,
        coalesce: Literal['min', 'max'] = 'max',
        tx: Any = None,
        now: float,
    ) -> EnqueueResult:
        if not _ROW_ID.fullmatch(dedupe_key) or payload.get('segment_id') != dedupe_key:
            raise ValueError('provider-stt dedupe_key must be the batch segment id')

        def upsert(old: Row | None) -> tuple[Row | None, tuple[bool, Row]]:
            if old is not None and old.get('state') == OPEN:
                due = min(old['due_at'], available_at) if coalesce == 'min' else max(old['due_at'], available_at)
                return {**old, 'due_at': due}, (True, old)
            row = _new_row(dedupe_key, owner_id, available_at, policy_id, now)
            return row, (False, row)

        if tx is None:
            coalesced, row = self._mutate(dedupe_key, upsert)
        else:
            transaction = getattr(tx, 'transaction', tx)  # a batch FirestoreTransaction or a raw one
            ref = self._ref(dedupe_key, getattr(tx, 'client', None))
            snapshot = ref.get(transaction=transaction)
            old = snapshot.to_dict() if snapshot.exists else None
            new, (coalesced, row) = upsert(old)
            if new != old:
                # Inside the batch admission view the set waits for its flush: a write here would make
                # every later read of that transaction a read-after-write, which Firestore refuses.
                defer = getattr(tx, 'defer_set', None)
                if defer is not None:
                    defer(ref, new)
                    admissions = getattr(tx, 'provider_admissions', None)
                    if not coalesced and admissions is not None:
                        admissions.add(dedupe_key)
                else:
                    transaction.set(ref, new)
        token = None if coalesced else row['task_token']
        if token and tx is None:
            try:
                self._wake(row)
            except Exception:
                pass  # The row is durable; sweep re-wakes it (invariant 4).
        return EnqueueResult(row_id=dedupe_key, coalesced=coalesced, wake_token=token)

    def wake(self, row_id: str, wake_token: str) -> None:
        snapshot = self._ref(row_id).get()
        row = snapshot.to_dict() if snapshot.exists else None
        if row and row.get('state') == OPEN and row.get('task_token') == wake_token:
            self._wake(row)  # Named task: AlreadyExists counts as success.

    # --- consumers ------------------------------------------------------------------------------
    def claim_key(self, row_id: str, wake_token: str, lease_seconds: float, *, now: float) -> Claim | Outcome:
        if not _ROW_ID.fullmatch(row_id) or not _TOKEN.fullmatch(wake_token):
            raise ValueError('invalid provider-stt task binding')
        snapshot = self._ref(row_id).get()
        current = snapshot.to_dict() if snapshot.exists else None
        if current and current.get('state') == OPEN and self._blocked(row_id, current['owner_id']):
            discarded = self._discard_blocked(row_id, current, now)
            return Outcome.DISCARDED if discarded else Outcome.STALE
        lease_token = uuid.uuid4().hex

        def claim(old: Row | None) -> tuple[Row | None, tuple[Outcome | None, Row | None]]:
            if old is None or old.get('state') != OPEN or old.get('task_token') != wake_token:
                return old, (Outcome.STALE, None)
            if old.get('lease_until', 0) > now:
                return old, (Outcome.BUSY, None)
            if old['due_at'] > now:
                row = {**old, 'task_token': uuid.uuid4().hex, 'woken_at': now}
                row.pop('running_wake_sequence', None)
                return row, (Outcome.DEFERRED, row)
            row = {
                **old,
                'lease_token': lease_token,
                'lease_until': now + lease_seconds,
                'attempts': old['attempts'] + 1,
            }
            return row, (None, row)

        outcome, row = self._mutate(row_id, claim)
        if outcome is not None and current and current.get('state') == OPEN:
            record_queue_rows('provider_stt_outbox', 'noop')
        if outcome is Outcome.DEFERRED:
            self._wake(row)
            return outcome
        if outcome is not None:
            return outcome
        return _claim(row)

    def claim(self, n: int, lease_seconds: float, *, now: float) -> list[Claim]:
        """Pull: due, unleased open rows (single-field filter; lease checked by the CAS)."""
        query = (
            self._client()
            .collection(self._collection or collection_name())
            .where(filter=FieldFilter('state', '==', OPEN))
            .limit(max(1, min(n * 4, 200)))
        )
        claims: list[Claim] = []
        for snapshot in query.stream():
            row = snapshot.to_dict() or {}
            if row.get('due_at', 0) > now or row.get('lease_until', 0) > now:
                continue
            claimed = self.claim_key(snapshot.id, row['task_token'], lease_seconds, now=now)
            if isinstance(claimed, Claim):
                claims.append(claimed)
                if len(claims) >= n:
                    break
        return claims

    def heartbeat(self, claim: Claim, lease_seconds: float, *, now: float) -> bool:
        def renew(old: Row | None) -> tuple[Row | None, bool]:
            if not _holds(old, claim) or old['lease_until'] <= now:  # type: ignore[index]
                return old, False
            return {**old, 'lease_until': now + lease_seconds}, True  # type: ignore[dict-item]

        return self._mutate(claim.row_id, renew)

    def ack(self, claim: Claim, reason: str, *, now: float) -> bool:
        def close(old: Row | None) -> tuple[Row | None, bool]:
            if not _holds(old, claim):
                return old, False
            return self._close(old, reason[:40], now), True  # type: ignore[arg-type]

        return self._mutate(claim.row_id, close)

    def defer(self, claim: Claim, available_at: float, reason: str, *, now: float) -> str | None:
        def rearm(old: Row | None) -> tuple[Row | None, Row | None]:
            if not _holds(old, claim):
                return old, None
            reason_key = reason[:40]
            row = {
                **old,  # type: ignore[dict-item]
                'due_at': available_at,
                'task_token': uuid.uuid4().hex,
                'woken_at': now,
                'lease_token': None,
                'lease_until': 0.0,
                'deferred_reason': reason_key,
            }
            row.pop('running_wake_sequence', None)
            if reason_key in HOLD_REASONS or old.get('deferred_reason') in HOLD_REASONS or old.get('hold_retained'):  # type: ignore[union-attr]
                row['hold_retained'] = True
            return row, row

        row = self._mutate(claim.row_id, rearm, deferred_visit=True)
        if row is None:
            return None
        self._wake(row)
        return row['task_token']

    def release(self, claim: Claim, reason: str, *, now: float) -> bool:
        def drop(old: Row | None) -> tuple[Row | None, bool]:
            if not _holds(old, claim):
                return old, False
            return {**old, 'lease_token': None, 'lease_until': 0.0}, True  # type: ignore[dict-item]

        return self._mutate(claim.row_id, drop, deferred_visit=True)

    def sweep(self, *, now: float, limit: int = 100) -> SweepCounts:
        """Re-wake due open rows whose lease is absent or expired; discard privacy-fenced rows."""
        rewoken = expired = discarded = errors = 0
        query = (
            self._client()
            .collection(self._collection or collection_name())
            .where(filter=FieldFilter('state', '==', OPEN))
            .limit(max(1, min(limit, 500)))
        )
        # The state single-field index already includes document-ID ordering. Advance even over
        # age-skipped rows, without writing them; a short/empty page wraps the next bounded pass.
        paged = sweep_age.enabled()
        if paged:
            query = query.order_by('__name__')
            if self._sweep_cursor is not None:
                query = query.start_after(self._sweep_cursor)
        page = list(query.stream())
        if paged:
            self._sweep_cursor = page[-1] if len(page) == max(1, min(limit, 500)) else None
        for snapshot in page:
            row = snapshot.to_dict() or {}
            try:
                if self._blocked(snapshot.id, row['owner_id']):
                    discarded += int(self._discard_blocked(snapshot.id, row, now))
                    continue
                if not _ready_to_rewake(row, now):
                    continue
                # A hold's audio is kept, so its lost wake is recovered at any age (#27930).
                if (
                    row.get('deferred_reason') not in HOLD_REASONS
                    and not row.get('hold_retained')
                    and skip_ancient(row, 'provider-stt', now=now)
                ):
                    continue
                if row.get('lease_token'):
                    expired += 1

                def rearm(old: Row | None) -> tuple[Row | None, Row | None]:
                    # The job-side sweep or a concurrent delivery may have already rearmed this row.
                    if (
                        not old
                        or old.get('state') != OPEN
                        or old.get('task_token') != row['task_token']
                        or not _ready_to_rewake(old, now)
                    ):
                        return old, None
                    fresh = _rearm_wake(old, now)
                    return fresh, fresh

                fresh = self._mutate(snapshot.id, rearm)
                if fresh is not None:
                    self._wake(fresh)
                    rewoken += 1
            except Exception:
                errors += 1
        return SweepCounts(rewoken=rewoken, expired_leases=expired, discarded=discarded, errors=errors)

    def sweep_running(self, *, now: float, limit: int = RUNNING_RECOVERY_PAGE_SIZE) -> tuple[int, int]:
        """Recover stale running jobs even when the open-outbox sweep cannot reach them."""
        client = self._client()
        namespace = (self._collection or collection_name()).removesuffix(OUTBOX_SUFFIX)
        cutoff = now - sweep_age.PROVIDER_RUNNING_RECOVERY_SECONDS
        page_size = max(1, min(limit, RUNNING_RECOVERY_PAGE_SIZE))
        query = (
            client.collection(f'{namespace}_jobs')
            .where(filter=FieldFilter('state', '==', 'provider_running'))
            .where(filter=FieldFilter('enqueued_at', '<=', cutoff))
            .order_by('enqueued_at')
            .order_by('__name__')
            .limit(page_size)
        )
        if self._running_cursor is not None:
            query = query.start_after(self._running_cursor)
        page = list(query.stream(timeout=10, retry=None))
        self._running_cursor = page[-1] if len(page) == page_size else None
        rewoken = errors = 0
        for snapshot in page:
            try:
                fresh = self._rearm_running(snapshot.reference, cutoff, now)
                if fresh is not None:
                    self._wake(fresh)
                    rewoken += 1
            except Exception:
                errors += 1
        return rewoken, errors

    def sweep_held(self, *, now: float, limit: int = HELD_RECOVERY_PAGE_SIZE) -> tuple[int, int, int]:
        """Re-wake ``vendor_held`` jobs whose redrive is overdue, which the open-outbox sweep may never reach.

        A held unit's redrive rides its outbox row's deferred wake; when that wake is lost, only the
        open-row sweep could re-arm it, and that pages a few hundred thousand open rows 100 at a time.
        This pages the held jobs themselves (the ``(state, enqueued_at)`` index) instead. The caller owns
        the held-redrive kill switch; this layer reads no environment (contract (c) invariant 3).
        """
        client = self._client()
        namespace = (self._collection or collection_name()).removesuffix(OUTBOX_SUFFIX)
        page_size = max(1, min(limit, HELD_RECOVERY_PAGE_SIZE))
        query = (
            client.collection(f'{namespace}_jobs')
            .where(filter=FieldFilter('state', '==', 'vendor_held'))
            .order_by('enqueued_at')
            .order_by('__name__')
            .limit(page_size)
        )
        if self._held_cursor is not None:
            query = query.start_after(self._held_cursor)
        page = list(query.stream(timeout=10, retry=None))
        self._held_cursor = page[-1] if len(page) == page_size else None
        rewoken = errors = expired = 0
        for snapshot in page:
            try:
                job = snapshot.to_dict() or {}
                if not _held_overdue(job, now):
                    continue
                if not _held_inside_retention(job, now):
                    expired += 1  # The hold's owner records its expiry; a lost wake is never re-armed past it.
                    continue
                fresh = self._rearm_job(snapshot.reference, lambda job: _held_recoverable(job, now), now)
                if fresh is not None:
                    self._wake(fresh)
                    rewoken += 1
            except Exception:
                errors += 1
        return rewoken, errors, expired

    def _rearm_running(self, job_ref, cutoff: float, now: float) -> Row | None:
        def stranded(job: Mapping[str, Any]) -> bool:
            enqueued_at = job.get('enqueued_at')
            return (
                job.get('state') == 'provider_running'
                and not isinstance(enqueued_at, bool)
                and isinstance(enqueued_at, (int, float))
                and math.isfinite(enqueued_at)
                and enqueued_at <= cutoff
            )

        return self._rearm_job(job_ref, stranded, now)

    def _rearm_job(self, job_ref, stranded: Callable[[Mapping[str, Any]], bool], now: float) -> Row | None:
        row_id = job_ref.id
        if not _ROW_ID.fullmatch(row_id):
            raise ValueError('invalid provider-stt job id')
        client = self._client()
        outbox_ref = self._ref(row_id, client)

        @firestore.transactional
        def commit(transaction):
            job = job_ref.get(transaction=transaction, timeout=5, retry=None).to_dict() or {}
            if not stranded(job):
                return None, False
            row = outbox_ref.get(transaction=transaction, timeout=5, retry=None).to_dict()
            owner = job['owner_id']
            if row is not None:
                if row.get('owner_id') != owner or row.get('closed_reason') == 'privacy_blocked':
                    return None, False
                if row.get('state') == OPEN and not _ready_to_rewake(row, now):
                    # The regular sweep runs first and may reset the grace period every tick.
                    # Adopt its queued wake without dispatching again or touching worker custody.
                    if (
                        job['state'] == 'provider_running'
                        and row.get('running_wake_sequence') is None
                        and not row.get('lease_token')
                        and row.get('lease_until', 0) <= now
                        and row.get('due_at', 0) <= now
                        and _stable_running_wakes()
                        and not self._blocked(row_id, owner, transaction=transaction)
                    ):
                        transaction.update(outbox_ref, {'running_wake_sequence': 0})
                    return None, False
            if self._blocked(row_id, owner, transaction=transaction):
                return None, False
            # The normal consumer reconciles the existing intent and fences late results.
            # Keep its open obligation's history even when created_at is beyond the normal age gate.
            if row is not None and row.get('state') == OPEN:
                fresh = _rearm_wake(row, now, running=job['state'] == 'provider_running')
                if (
                    job.get('state') in {'vendor_held', 'provider_running'}
                    and staged_enqueue(dict(job)) is not None
                    and not age_deleted(dict(job))
                ):
                    fresh['hold_retained'] = True
            else:
                fresh = _new_row(row_id, owner, now, job.get('policy_id'), now)
                if job['state'] == 'provider_running' and _stable_running_wakes():
                    fresh['running_wake_sequence'] = 0
            transaction.set(outbox_ref, fresh)
            return fresh, row is None or row.get('state') != OPEN

        fresh, admitted = commit(client.transaction(max_attempts=3))
        if admitted:
            record_queue_rows('provider_stt_outbox', 'in')
        return fresh
