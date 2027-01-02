"""Firestore ``Outbox`` (contract (b)) for ``OutboxKind.ENRICHMENT``, row-compatible with ``sync_reprocess_outbox``.

The row is the state; a Cloud Task is only a wake. Rows keep today's collection, document id
(``key(uid, conversation_id[+'\\0effects'])``), field names and ``sr-`` task names, so rows written by
``utils.enrichment.outbox.mark`` and rows written here are interchangeable, and in-flight rows drain.

Field mapping: ``Claim.lease_token`` is the row's ``owner`` (minted per claim, as ``run`` does today),
``Claim.wake_token`` is ``task_token`` ('' for pull claims), ``Claim.owner_id`` is ``uid``. ``claim_attempts``
and ``policy_id`` are additive fields. Post-claim calls are fenced on ``lease_token`` only (invariant 1): a
producer may rotate ``task_token`` under a live lease, and that must not strand the lease holder.

Wakes (lead ruling 10-19): this implementation creates Cloud Tasks itself through the existing
``_enqueue`` (binding checks, demand scheduling, eager effects recovery): after a non-transactional
``enqueue``, on ``defer``, on a not-due ``claim_key`` (returns ``Outcome.DEFERRED``) and on re-armed
``ack``. A transactional ``enqueue`` returns the wake token and the caller calls ``wake`` after commit.
"""

from __future__ import annotations

from datetime import datetime
import json
import re
import time
import uuid
from typing import TYPE_CHECKING, Any, Callable, Literal, Mapping

import dataclasses
import functools
import logging

from google.api_core.exceptions import FailedPrecondition, NotFound
from google.cloud import firestore

from database.enrichment_outbox_schema import summary_receipt_fields
from database.outbox import Claim, EnqueueResult, Outbox, OutboxKind, Outcome, SweepCounts
from config.record_latency import record_notes_eager_enabled
from config.summary_guarantee import first_week_enabled
from database import record_notes_hold
from database import users as users_db
from models.finalization_owner import CUSTODY_FIELD, ENGINE_FIELD
from config import held_backlog
from utils.enrichment import tail_refresh
from utils.observability.fallback import record_fallback
from utils.observability.queue_flow import record_queue_rows
from utils.observability.queue_flow_transaction import stage_queue_rows

if TYPE_CHECKING:
    from google.cloud.firestore_v1.document import DocumentReference
    from google.cloud.firestore_v1.base_document import DocumentSnapshot
    from database.outbox_provider_stt import FirestoreProviderSttOutbox

logger = logging.getLogger(__name__)

_DOCUMENT_ID = re.compile('[0-9a-f]{64}')
_TOKEN = re.compile('[0-9a-f]{32}')
_PAYLOAD_LIMIT = 4096  # contract (a): content-free, <= 4 KiB serialized
# Scheduling metadata a consumer needs; never transcript or summary content.
_PAYLOAD_FIELDS = (
    'conversation_id',
    'language',
    'effects_only',
    'sync_hold',
    'merge_hold',
    'sync_hold_requested',
    'immediate',
    'version',
    'first_pending_at',
    'summary_deadline_at',
    'summary_lane',
    'summary_seen',
    'summary_repair',
    'summary_expected_revision',
    'batch_rollout_engine',
    'batch_rollout_accepted_at',
    'go_summary_cohort',
    'go_session_summary',
    'v3_custody_defers',
    'first_summary_policy',  # E1 snapshot; the consumer decides first summary from it
    'first_week_summary',  # SCA-4790 stored paid-start window; deadline/lane/age-gate readers
)


def _first_week_for_enqueue(client: Any, owner_id: str, conversation_id: str, tx: Any = None) -> dict | None:
    """Resolve a new producer row's window from the conversation's durable metadata."""
    transaction = getattr(tx, 'transaction', tx)
    reference = client.collection('users').document(owner_id).collection('conversations').document(conversation_id)
    try:
        snapshot = reference.get(
            field_paths=['created_at', 'started_at', 'first_week_summary', 'processing_tier'],
            **({'transaction': transaction} if transaction is not None else {}),
        )
    except Exception as error:
        record_fallback(
            component='other',
            from_mode='first_week_metadata',
            to_mode='retry',
            reason='unavailable',
            outcome='exhausted',
            log=logger,
        )
        raise RuntimeError('first-week producer metadata read failed; retry the outbox enqueue') from error
    metadata = snapshot.to_dict() or {} if snapshot.exists else {}
    if metadata.get('processing_tier') == 'historical':
        return None
    stored = metadata.get('first_week_summary')
    if isinstance(stored, dict):
        return dict(stored)
    created_at = metadata.get('created_at') or metadata.get('started_at')
    if created_at is None:
        return None
    return users_db.first_week_stamp_for(owner_id, created_at)


def _outbox():
    from utils.enrichment import outbox

    return outbox


@dataclasses.dataclass(frozen=True, kw_only=True)
class _HeldClaim(Claim):
    # The committed held-backlog charge (utils.enrichment.held_backlog.Grant). Only a privacy-fenced claim
    # transaction that committed it can set this; the row's marker alone never authorizes a model call.
    held_summary: Any = dataclasses.field(default=None, repr=False, compare=False)


@dataclasses.dataclass(frozen=True, kw_only=True)
class _VersionedClaim(_HeldClaim):
    write_version: tuple[DocumentReference, datetime] = dataclasses.field(repr=False, compare=False)
    held_source: DocumentSnapshot | None = dataclasses.field(default=None, repr=False, compare=False)


def _batch_eager(row: Mapping[str, Any]) -> bool:
    return (
        row.get('effects_only') is True
        and type(row.get('go_eager_version')) is int
        and row['go_eager_version'] == row.get('version')
        and type(row.get('go_eager_revision')) is int
        and row['go_eager_revision'] > 0
    )


def _claim(
    row: Mapping[str, Any],
    row_id: str,
    write_version: tuple[DocumentReference, datetime] | None = None,
    held_source: DocumentSnapshot | None = None,
    held_summary: Any = None,
) -> Claim:
    fields = (
        _PAYLOAD_FIELDS
        if record_notes_eager_enabled()
        else tuple(name for name in _PAYLOAD_FIELDS if name not in {'merge_hold', 'sync_hold_requested'})
    )
    # A merge can retain old metadata. Only the exact effects version staged
    # with the summary may request eager work.
    if _batch_eager(row):
        fields = (*fields, 'go_eager_revision')
    if row.get('go_late'):
        fields = (*fields, 'go_late')
    payload = {name: row.get(name) for name in fields}
    if (started_at := tail_refresh.charged_at(row)) is not None:
        payload['tail_start_at'] = started_at
    claim = Claim(
        kind=OutboxKind.ENRICHMENT,
        row_id=row_id,
        lease_token=row['owner'],
        wake_token=row['task_token'],
        attempt=int(row.get('claim_attempts') or 1),
        lease_until=float(row['lease_until']),
        owner_id=row['uid'],
        payload=payload,
        policy_id=row.get('policy_id'),
    )
    if write_version is not None:
        return _VersionedClaim(
            **vars(claim), write_version=write_version, held_source=held_source, held_summary=held_summary
        )
    if held_summary is not None:
        return _HeldClaim(**vars(claim), held_summary=held_summary)
    return claim


# Consecutive superseded or revision-raced settlements of one row (bounded); reset by any processed settle.
SUPERSEDE_STREAK_FIELD = 'supersede_streak'
SUPERSEDE_STREAK_CAP = 8


@functools.cache
def _supersede_streak() -> Any:
    from prometheus_client import REGISTRY, Histogram

    try:
        return Histogram(
            'omi_enrichment_supersede_streak',
            'Consecutive superseded or revision-raced settlements of one enrichment row, observed at each (cap 8)',
            buckets=tuple(range(1, SUPERSEDE_STREAK_CAP + 1)),
        )
    except ValueError:  # an isolated loader re-executed this module
        return REGISTRY._names_to_collectors['omi_enrichment_supersede_streak']  # type: ignore[attr-defined]


def _bump_streak(row: dict[str, Any], observed: dict[str, int]) -> None:
    streak = min(SUPERSEDE_STREAK_CAP, int(row.get(SUPERSEDE_STREAK_FIELD) or 0) + 1)
    row[SUPERSEDE_STREAK_FIELD] = streak
    observed['streak'] = streak


def _observe_streak(observed: dict[str, int], committed: bool) -> None:
    if committed and observed.get('streak'):
        _supersede_streak().observe(observed['streak'])


def _holds(row: Mapping[str, Any] | None, claim: Claim) -> bool:
    # Invariant 1 fences on the lease token alone. ``mark_update``/``mark_effects`` may rotate ``task_token``
    # under a live lease; requiring it here would reject the live owner and lose that rotation's wake.
    return bool(row and not row.get('dormant') and row.get('owner') == claim.lease_token)


def _document_id(row: Mapping[str, Any]) -> str:
    return row.get('document_id') or _outbox().key(row['uid'], row['conversation_id'])


def _summary_receipt(row: dict[str, Any], *, now: float) -> dict[str, Any]:
    settled = {**row, **summary_receipt_fields(row, now)}
    if 'wake_check_after' in row:
        # Both settlement paths update in place. A detached receipt has no wake to throttle.
        settled['wake_check_after'] = firestore.DELETE_FIELD
    settled.pop('summary_seen_by', None)
    settled.pop(SUPERSEDE_STREAK_FIELD, None)
    return settled


def _ordinary_go_hold(row: Mapping[str, Any]) -> bool:
    return bool(
        row.get('sync_hold')
        and not row.get('effects_only')
        and not row.get('summary_repair')
        and not row.get('record_notes_producers')
    )


def _go_summary_witness(source: dict[str, Any]) -> bool:
    from utils.sync.go_finalization import completed_revision

    return (
        completed_revision(source)
        and not source.get('is_deleted')
        and not source.get('sync_merged_into')
        and not source.get('discarded')
        and source.get('summary_output_present') is True
        and source.get('status') == 'completed'
        and source.get('data_protection_level') == 'standard'
        and source[CUSTODY_FIELD].get('terminal_outcome') == 'success'
    )


def _go_minimum_discard(source: Mapping[str, Any]) -> bool:
    return (
        source.get('discarded') is True
        and source.get('go_sync_minimum_discarded') is True
        and source.get('summary_discard_receipted') is True
        and source.get('summary_output_present') is False
    )


def _go_minimum_kept_without_summary(source: dict[str, Any]) -> bool:
    from utils.sync.go_finalization import completed_revision

    return (
        completed_revision(source)
        and source.get('status') == 'completed'
        and source.get('data_protection_level') == 'standard'
        and source.get('go_sync_minimum_revision') == source['sync_content_revision']
        and source.get('go_sync_minimum_discarded') is False
        and source.get('summary_blocked_reason') == 'content_below_floor'
        and source.get('summary_output_present') is False
        and not source.get('discarded')
        and source[CUSTODY_FIELD].get('terminal_outcome') == 'success'
    )


def _completed_go_receipt(
    row: dict[str, Any], source: dict[str, Any], owner: str, *, now: float
) -> dict[str, Any] | None:
    from utils.conversations.summary_delivery import present

    if not (
        _ordinary_go_hold(row)
        and _go_summary_witness(source)
        and present(source.get('structured'))
        and not isinstance(row.get('first_week_summary'), dict)
        and _outbox().summary_policy_for(row)
    ):
        return None
    receipt = _summary_receipt(
        {**row, 'owner': owner, 'claim_attempts': int(row.get('claim_attempts') or 0) + 1}, now=now
    )
    for field in ('deferred_reason', 'finalization_owner_parked'):
        if field in row:
            receipt[field] = firestore.DELETE_FIELD
    return receipt


class FirestoreEnrichmentOutbox:
    kind = OutboxKind.ENRICHMENT

    def __init__(
        self,
        client: Any = None,
        *,
        privacy_blocked: Callable[[str, Mapping[str, Any]], bool] | None = None,
        create_wake: Callable[[str, str, float], None] | None = None,
    ):
        # Projection binds its own client so its transactional row and the post-commit wake read one store.
        # The conformance suite also injects the privacy check ``(owner_id, payload)`` and the task creator
        # ``(row_id, wake_token, available_at)`` (contract (b), testing/store_fixtures.py).
        self._bound_client = client
        self._privacy_blocked = privacy_blocked
        self._create_wake = create_wake

    def _client(self) -> Any:
        return self._bound_client or _outbox().get_firestore_client()

    def _mutate(self, row_id: str, operation, *, guard_deletion: bool = False):
        return _outbox().mutate_row(row_id, operation, client=self._bound_client, guard_deletion=guard_deletion)

    def _wake(self, row: Mapping[str, Any]) -> None:
        if self._create_wake is not None:
            self._create_wake(_document_id(row), row['task_token'], float(row.get('task_due_at') or row['due_at']))
        else:
            _outbox().wake_row(dict(row))

    def _rearmed(self, row: Mapping[str, Any]) -> None:
        """Wake a row this outbox just re-armed. The row is durable, so a failed create is left to the sweep
        (invariant 4) rather than failing the delivery, whose retry would only find a stale token."""
        try:
            self._wake(row)
        except Exception as error:
            logger.warning('event=enrichment_outbox action=wake outcome=error exception_type=%s', type(error).__name__)

    def _can_wake(self, row: Mapping[str, Any], *, effects: bool = False) -> bool:
        """An injected task creator stands in for the queue binding; otherwise the row must carry one."""
        if self._create_wake is not None:
            return True
        outbox = _outbox()
        return (
            outbox.valid_effects_binding(dict(row)) if effects else outbox.valid_dispatch_binding(row.get('dispatch'))
        )

    def _blocked(self, row_id: str, *, wake_token: str | None = None) -> bool | None:
        """Discard a privacy-fenced row. Return None for a superseded push."""
        if self._privacy_blocked is None:
            from utils.enrichment.custody import discard_blocked

            return discard_blocked(row_id) if wake_token is None else discard_blocked(row_id, wake_token=wake_token)
        probe = self._privacy_blocked
        outbox = _outbox()

        def discard(old):
            if wake_token is not None and (not old or old.get('task_token') != wake_token):
                return old, None
            if not old or (old.get('dormant') and not outbox.ownership_parked(old)) or not old.get('uid'):
                return old, False
            if not probe(old['uid'], {'conversation_id': old.get('conversation_id')}):
                return old, False
            return None, True

        return self._mutate(row_id, discard)

    # --- producers ------------------------------------------------------------------------------
    def enqueue(
        self,
        dedupe_key: str,
        owner_id: str,
        payload: Mapping[str, Any],
        available_at: float,
        *,
        policy_id: str | None = None,
        coalesce: Literal['min', 'max', 'end_tail'] = 'max',
        tx: Any = None,
        now: float,
        new_dispatch: Callable[[], dict[str, str] | None] | None = None,
        snapshot_summary: bool = False,
        eager_if_unheld: bool = False,
        processing_hold_deadline: bool = False,
        pending_writes: list | None = None,
        content_at: float | None = None,
    ) -> EnqueueResult:
        """``content_at`` is when the text was written, if before ``now``: text past the age gate leaves a parked row parked.

        ``new_dispatch`` (Firestore enrichment only) supplies a new row's queue binding, e.g. backfill."""
        outbox = _outbox()
        age_gate = outbox.age_gate
        if len(json.dumps(dict(payload), separators=(',', ':'), default=str).encode()) > _PAYLOAD_LIMIT:
            raise ValueError('outbox payload must be content-free and <= 4 KiB')
        conversation_id, language = payload['conversation_id'], payload['language']
        effects_only = bool(payload.get('effects_only'))
        if dedupe_key != outbox.key(owner_id, conversation_id + ('\0effects' if effects_only else '')):
            raise ValueError('enrichment dedupe_key must be the outbox key of (owner, conversation)')
        stamps: list[tuple[str, str]] = []

        def update(old) -> tuple[dict[str, Any], tuple[dict[str, Any], bool]]:
            if old and content_at and age_gate.parked(old) and age_gate.text_expired(old, content_at, now=now):
                return old, ({**old, '_wake': False}, True)  # Late follow-up, old text: not new content.
            first_week = payload.get('first_week_summary')
            if old is None and snapshot_summary and not effects_only and first_week is None and first_week_enabled():
                read_client = getattr(tx, 'client', None) or self._client()
                # A transaction cannot read a conversation create staged by this
                # producer. If no stamp arrived in the payload and the durable row
                # has no creation time yet, leave it unstamped rather than inventing
                # an epoch; production GPU workloads keep this flag off until their
                # producer can supply the stamp before its write.
                first_week = _first_week_for_enqueue(read_client, owner_id, conversation_id, tx=tx)
            # Reuse the outbox CAS read: an earlier producer's processing hold
            # cannot be shortened by a complete recording's eager wake.
            held = (
                eager_if_unheld and old and not old.get('dormant') and (old.get('sync_hold') or old.get('merge_hold'))
            )
            hold_coalesce = coalesce
            if processing_hold_deadline and old and not old.get('dormant'):
                # A canonical absolute deadline may move either earlier or later.
                hold_coalesce = 'max' if (old.get('due_at') or 0) < available_at else 'min'
            new, (reported, coalesced) = outbox.mark_update(
                owner_id,
                conversation_id,
                language,
                current=now,
                # This is another notes obligation, not a content arrival.
                # Keep the producer's absolute hold deadline; reasserting its
                # hold flags below would restart the tunable quiet window.
                settle_at=old['due_at'] if held else available_at,
                coalesce='max' if held else hold_coalesce,
                effects_only=effects_only,
                # Live tails share their transcript transaction without changing lanes.
                batch=tx is not None and coalesce != 'end_tail',
                tail_summary_seen=payload.get('tail_summary_seen') is True,
                sync_hold=coalesce == 'end_tail' and payload.get('sync_hold') is True,
                policy_id=policy_id,
                new_dispatch=new_dispatch,
                snapshot_summary=snapshot_summary,
                first_week=first_week if isinstance(first_week, dict) else None,
                stamps=stamps,
            )(old)
            batch_accepted = payload.get('batch_rollout_accepted_at')
            if batch_accepted is not None and type(batch_accepted) in (int, float) and batch_accepted > 0:
                previous = (
                    old.get('batch_rollout_accepted_at') or 0
                    if old and not old.get('dormant') and old.get('batch_rollout_engine') == 'python'
                    else 0
                )
                new['batch_rollout_engine'] = 'python'
                new['batch_rollout_accepted_at'] = max(batch_accepted, previous)
            producer = payload.get('record_notes_producer') if record_notes_eager_enabled() else None
            if producer:
                # Sidecar metadata stays on the durable row, outside the <=4 KiB claim payload.
                reopening = old and old.get('dormant') and not outbox.ownership_parked(old)
                producers = {} if reopening else dict(new.get('record_notes_producers') or {})
                producers = record_notes_hold.merge_producers(
                    producers, {producer['conversation_id']: producer.get('revision')}
                )
                new['record_notes_producers'] = producers
            elif old and old.get('dormant') and not outbox.ownership_parked(old):
                new.pop('record_notes_producers', None)
            # Only the initial projection can opt a new conversation into the pilot.
            # A coalesced append or reopened obligation must not inherit that authority.
            if old is None and payload.get(held_backlog.FIELD) is True:
                new[held_backlog.FIELD] = True
            else:
                new.pop(held_backlog.FIELD, None)
            provenance = payload.get('record_notes_processing_hold') if record_notes_eager_enabled() else None
            if isinstance(provenance, dict):
                # Carry provenance without treating a notes wake as new content.
                new['sync_hold'] = True
                new['merge_hold' if provenance.get('merge_first') else 'sync_hold_requested'] = True
            return new, ({**new, '_wake': reported.get('_wake', False)}, coalesced)

        if tx is None:
            from database.conversation_effect_fence import ConversationEffectFenced

            try:
                row, coalesced = self._mutate(dedupe_key, update, guard_deletion=True)
            except ConversationEffectFenced:
                return EnqueueResult(row_id=dedupe_key, coalesced=False, wake_token=None)
        else:
            row, coalesced = self._mutate_in(tx, dedupe_key, update, pending_writes=pending_writes)
        outbox.record_summary_stamps(stamps)
        wake = bool(row.get('_wake', not coalesced)) and self._can_wake(row)
        if coalesced:
            outbox.COALESCED.inc()
        if not self._can_wake(row):
            outbox.UNBOUND.labels(action='mark').inc()
        token = row.get('task_token') if wake else None
        if wake and tx is None:
            self._wake(row)  # Failure leaves the obligation durable for the sweep.
        return EnqueueResult(row_id=dedupe_key, coalesced=coalesced, wake_token=token)

    def _mutate_in(self, tx: Any, document_id: str, update, *, pending_writes=None):
        """Read and write the row inside the caller's Firestore transaction (contract (b) invariant 5)."""
        outbox = _outbox()
        transaction = getattr(tx, 'transaction', tx)  # a batch FirestoreTransaction or a raw one
        client = getattr(tx, 'client', None) or self._client()
        ref = client.collection(outbox.COLLECTION).document(document_id)
        snapshot = ref.get(transaction=transaction)
        old = snapshot.to_dict() if snapshot.exists else None
        before = outbox.flow_state(old)
        new, result = update(old)
        if new != old:
            event = outbox.flow_event(before, new)
            if event is not None:
                stage_queue_rows(transaction, 'enrichment_outbox', event)
            if pending_writes is None:
                transaction.set(ref, new)
            else:
                # Caller flushes after preparing every outbox row, preserving
                # Firestore's read-before-write rule for split output sets.
                pending_writes.append((ref, new))
        return result

    def expedite(self, row_id: str, *, now: float, tx: Any, pending_writes: list | None = None) -> str | None:
        """Make an open obligation due now inside the caller's transaction; the new wake token, if any.

        For a recording whose transcript became complete: the obligation already
        exists and would otherwise wait for its first-summary deadline. Never
        creates, reopens or interrupts one (``outbox.expedite_update``). The
        caller passes the token to ``wake`` after its commit.
        """
        row = self._mutate_in(tx, row_id, _outbox().expedite_update(now), pending_writes=pending_writes)
        return row['task_token'] if row and self._can_wake(row) else None

    def wake(self, row_id: str, wake_token: str) -> None:
        """Create the named task for ``wake_token`` if the row still wants it; repeat calls are harmless."""
        outbox = _outbox()
        snapshot = self._client().collection(outbox.COLLECTION).document(row_id).get()
        row = snapshot.to_dict() if snapshot.exists else None
        if not row or row.get('dormant') or row.get('task_token') != wake_token:
            return  # A newer wake or completion superseded this one.
        if self._can_wake(row, effects=True):
            self._wake(row)  # Named task: an existing wake answers AlreadyExists, which counts as success.

    # --- consumers ------------------------------------------------------------------------------
    def claim_key(self, row_id: str, wake_token: str, lease_seconds: float, *, now: float) -> Claim | Outcome:
        if not _DOCUMENT_ID.fullmatch(row_id or '') or not _TOKEN.fullmatch(wake_token or ''):
            return Outcome.STALE  # No row can hold this binding (invariant 2: unknown rows are stale).
        from utils.conversations.demand_processing import admit
        from utils.observability import enrichment_route
        from config.demand_processing import enabled

        from utils.enrichment import age_gate
        from utils.enrichment import held_backlog as held_credits
        from utils.enrichment import late_words

        outbox = _outbox()
        demand_enabled = enabled()
        # Demand admission makes its own scheduling decisions before the claim.
        # The direct path can authorize and claim the same row revision together.
        direct_claim = (
            not demand_enabled
            and self._privacy_blocked is None
            and (self._bound_client is not None or outbox.owns_runtime())
        )
        if not direct_claim:
            blocked = self._blocked(row_id, wake_token=wake_token)
            if blocked is None:
                return Outcome.STALE
            if blocked:
                return Outcome.DISCARDED
        if demand_enabled:
            if age_gate.park_if_expired(row_id, wake_token, now=now, client=self._bound_client, allow_pilot=False):
                return Outcome.STALE
            if not admit(row_id, now=now, token=wake_token):
                enrichment_route.demand_parked()
                return Outcome.DEFERRED  # Demand processing owns this row's next wake.
        owner = uuid.uuid4().hex
        cache: dict[str, Any] = {}
        stamps: list[tuple[str, str]] = []
        expired_sources = []
        claim_owner = []
        committed_version: list[tuple[DocumentReference, datetime]] = []

        held_source = None
        early = False
        held_decision: list[held_credits.Grant | str | None] = [None]  # Final attempt's held-summary grant or denial.
        tail_decision = None
        late_skip: list[str | None] = [None]  # Why the final attempt left an extra late-words run for the next day.

        def claim(
            old,
            load_created_at=None,
            source_snapshot: DocumentSnapshot | None = None,
            transaction: firestore.Transaction | None = None,
        ):
            nonlocal held_source, early, tail_decision
            tail_decision = None
            held_source = None
            early = False
            held_decision[0] = late_skip[0] = None
            expired_sources.clear()
            claim_owner.clear()
            stamps.clear()
            if old is None or old.get('dormant') or old.get('task_token') != wake_token:
                return old, (Outcome.STALE, None)
            if old.get('lease_until', 0) > now or outbox.batch_notes_reserved(old):
                return old, (Outcome.BUSY, None)
            park = None
            if not demand_enabled or old.get(held_backlog.FIELD) is True:
                # Preflight can nominate a candidate. Only this transaction may
                # exchange a historical park for a budgeted, privacy-fenced lease.
                park = age_gate.expiration_patch(
                    old, self._bound_client, now=now, load_created_at=load_created_at, allow_pilot=False
                )
                if park and (
                    transaction is None
                    or old.get(held_backlog.FIELD) is not True
                    or age_gate.parked(old)
                    or late_words.extra(old)
                ):
                    return park, (Outcome.STALE, old)
            row = dict(old)
            outbox.stamp_claim_policy(row, cache, stamps)
            if row.get('sync_hold') and not outbox.processing_hold.enabled_for(row):
                row['due_at'] = now
            tail_refresh.protect_first(row)
            if row['due_at'] > now and (not outbox.effects_may_run_early(row) or not enabled(row['uid'])):
                early = True
                row.update(task_token=uuid.uuid4().hex, task_due_at=row['due_at'])
                return row, (Outcome.DEFERRED, row)
            if record_notes_eager_enabled() and row.get('record_notes_producers'):
                status, blocked = record_notes_hold.admit(row, self._client(), now=now)
                if status == 'stale':
                    expired_sources.extend(blocked)
                    claim_owner.append(row['uid'])
                    return row, (Outcome.STALE, None)
                if status == 'deferred':
                    return row, (Outcome.DEFERRED, row)
            attempt = int(row.get('claim_attempts') or 0) + 1
            source = source_snapshot.to_dict() if source_snapshot is not None else None
            if (
                source
                and source.get(ENGINE_FIELD) == 'go'
                and not source.get('deleted')
                and not source.get('is_deleted')
                and not source.get('sync_merged_into')
                and _ordinary_go_hold(row)
            ):
                from utils.conversations.summary_delivery import present
                from utils.sync.go_finalization import completed_revision

                # Resolve ordinary held debt while the verified source and wake
                # are still enrolled in the same transaction.
                if not completed_revision(source):
                    # Parking leaves the wake enrolled without acquiring a lease.
                    return outbox.park_for_ownership(row, now), (Outcome.DEFERRED, None)
                if _go_minimum_discard(source) and not present(source.get('structured')):
                    return None, (Outcome.DONE, None)
                receipt = _completed_go_receipt(row, source, owner, now=now)
                if receipt is not None:
                    return receipt, (Outcome.DONE, None)
            if (
                source
                and row.get('sync_hold')
                and not row.get('effects_only')
                and not row.get('summary_repair')
                and source.get(ENGINE_FIELD) == 'pending'
                and source.get(CUSTODY_FIELD) is None
                and not source.get('deleted')
                and not source.get('is_deleted')
                and not source.get('sync_merged_into')
            ):
                # callback_source releases this durable pending pin before Python runs.
                held_source = source_snapshot
            if _batch_eager(row):
                held_source = source_snapshot
            if park:
                charged_at = max(now, time.time())
                decision = held_credits.reserve(row, self._client(), transaction, now=charged_at)
                held_decision[0] = decision
                if not isinstance(decision, held_credits.Grant):
                    return park, (Outcome.STALE, park)
                row[held_credits.CHARGES_FIELD] = held_credits.charge_record(decision, charged_at)
            row, late_skip[0] = late_words.admit(row, self._client(), transaction, now=now)
            if late_skip[0]:
                return row, (Outcome.DEFERRED, row)
            tail_decision = tail_refresh.admit(row, now)
            if tail_decision and tail_decision.deferred:
                return row, (Outcome.DEFERRED, row)
            row.update(lease_until=now + lease_seconds, owner=owner, claim_attempts=attempt)
            return row, (None, row)

        if direct_claim:
            from utils.enrichment.custody import mutate_with_privacy_fence

            result = mutate_with_privacy_fence(
                row_id,
                claim,
                wake_token=wake_token,
                stale=Outcome.STALE,
                blocked=Outcome.DISCARDED,
                client=self._bound_client,
                committed_version=committed_version,
            )
        else:
            result = self._mutate(row_id, claim)
        if isinstance(result, Outcome):
            if result in (Outcome.BUSY, Outcome.DEFERRED):
                record_queue_rows('enrichment_outbox', 'noop')
            return result
        outcome, row = result
        if outcome in (Outcome.BUSY, Outcome.DEFERRED):
            record_queue_rows('enrichment_outbox', 'noop')
        decision = held_decision[0]
        held_credits.record_claim(decision)
        late_words.record_skipped(late_skip[0])
        tail_refresh.record(tail_decision)
        outbox.record_summary_stamps(stamps)
        if expired_sources:
            record_notes_hold.record_timeout(self._client(), claim_owner[0], expired_sources, now=now)
        if row is None:
            assert outcome is not None
            return outcome
        if outcome is Outcome.STALE:
            age_gate.record_parked(row)
            return outcome
        if outcome is Outcome.DEFERRED:
            if early:
                enrichment_route.early_wake(row)
            self._rearmed(row)
            return outcome
        enrichment_route.claimed(row)
        return _claim(
            row,
            row_id,
            committed_version[0] if committed_version else None,
            held_source,
            decision if isinstance(decision, held_credits.Grant) else None,
        )

    def claim(self, n: int, lease_seconds: float, *, now: float) -> list[Claim]:
        """Pull: claim up to ``n`` due, unleased rows by their stored wake token.

        A pull claim was not delivered by a wake, so ``Claim.wake_token`` is '' (contract (a)).
        The pass refills while rows retire (privacy fence, settled Go receipt) so a retired
        prefix cannot consume the claim budget, and stays bounded: each due row is probed at
        most once per pull, at most ``4 * n + 100`` rows are probed in total (main's
        4-per-claim pass plus one bounded candidate page of refill slack), and a pass with no
        claim or retirement ends the pull — it may return fewer than ``n`` claims.
        """
        claims: list[Claim] = []
        outbox = _outbox()
        probed: set[str] = set()
        attempts_budget = 4 * n + 100
        attempts = 0
        while len(claims) < n and attempts < attempts_budget:
            needed = n - len(claims)
            candidates = outbox.due_rows(now=now, limit=needed * 4, client=self._bound_client)
            if not candidates:
                break
            retired_or_claimed = 0
            for row_id, row in candidates:
                if row_id in probed or attempts >= attempts_budget:
                    continue  # a DEFERRED/STALE/BUSY answer is final for this pull: do not re-probe
                probed.add(row_id)
                attempts += 1
                claimed = self.claim_key(row_id, row['task_token'], lease_seconds, now=now)
                if isinstance(claimed, Claim):
                    claims.append(dataclasses.replace(claimed, wake_token=''))
                    retired_or_claimed += 1
                    if len(claims) >= n:
                        break
                elif claimed in (Outcome.DISCARDED, Outcome.DONE):
                    # Privacy-fenced rows and settled Go receipts retire without consuming the budget.
                    retired_or_claimed += 1
            if retired_or_claimed == 0:
                break  # no progress: re-querying the same due rows would re-probe the same answers
        return claims

    def heartbeat(self, claim: Claim, lease_seconds: float, *, now: float) -> bool:
        def renew(old):
            if not _holds(old, claim) or old.get('lease_until', 0) <= now:
                return old, False
            return {**old, 'lease_until': now + lease_seconds}, True

        return self._mutate(claim.row_id, renew)

    def record_summary(self, claim: Claim) -> bool:
        """Record delivery before ack so a replacement lease retains the first-summary receipt."""

        def seen(old):
            if not _holds(old, claim):
                return old, False
            return {**old, 'summary_seen': True, 'summary_seen_by': claim.lease_token}, True

        return self._mutate(claim.row_id, seen)

    def ack(self, claim: Claim, reason: str, *, now: float) -> bool:
        """Settle a processed lease with today's ``run`` completion rules (``finish``)."""
        outbox = _outbox()
        version = claim.payload.get('version')
        custody_conflict = reason == outbox.V3_CUSTODY_DEFER_REASON
        # A terminal hold keeps the obligation and its counted reason instead of retiring it:
        # an unreadable transcript is not evidence that the summary was delivered (SCA-4178).
        retained_hold = custody_conflict or outbox.terminal_hold(reason)
        observed: dict[str, int] = {}

        # The exact claim version proves both lease and producer ownership.
        # Fall back to the normal transaction on heartbeat, edit or supersession.
        if isinstance(claim, _VersionedClaim) and claim.payload.get('go_eager_revision') and reason == 'processed':
            ref, written_at = claim.write_version
            if ref == self._client().collection(outbox.COLLECTION).document(claim.row_id):
                try:
                    ref.delete(option=firestore.LastUpdateOption(written_at))
                    record_queue_rows('enrichment_outbox', 'done')
                    return True
                except (FailedPrecondition, NotFound):
                    pass

        def finish(old):
            observed.clear()
            if not _holds(old, claim):
                return old, (False, None)
            old = {key: value for key, value in old.items() if key != 'deferred_since'}  # A completed callback ends it.
            if not custody_conflict:
                old.pop('v3_custody_defers', None)
                if old.get('deferred_reason') == outbox.V3_CUSTODY_DEFER_REASON:
                    old.pop('deferred_reason')
            if reason == 'superseded':
                _bump_streak(old, observed)
            else:
                old.pop(SUPERSEDE_STREAK_FIELD, None)
            summary_seen = old.get('summary_seen_by') == claim.lease_token
            if summary_seen and isinstance(old.get('first_week_summary'), dict):
                attempts = old.get('first_week_attempts')
                attempts = attempts if type(attempts) is int and attempts > 0 else 0
                old.update(first_week_attempts=attempts + 1, first_week_last_class='summarized')
            if old['version'] == version:
                if retained_hold:
                    # Retain the obligation and its reason without waking it again.
                    if old.pop('summary_seen_by', None):
                        old['summary_seen'] = True
                    old.update(
                        dormant=True,
                        due_at=None,
                        task_due_at=None,
                        lease_until=0,
                        owner=None,
                        held_reason=reason,
                        held_at=now,
                    )
                    return old, (True, None)
                if summary_seen:
                    return _summary_receipt(old, now=now), (True, None)
                return tail_refresh.retire(old, now), (True, None)
            pending = dict(old)
            pending.pop('summary_seen_by', None)
            if summary_seen:
                pending.update(
                    summary_seen=True,
                    first_pending_at=now,
                    summary_repair=False,
                    summary_expected_revision=None,
                    due_at=pending['due_at'] if tail_refresh.pending(pending) else now + outbox.settle_seconds(),
                )
            pending.update(lease_until=0, owner=None, task_token=uuid.uuid4().hex, task_due_at=pending['due_at'])
            return pending, (True, pending)

        settled, pending = self._mutate(claim.row_id, finish)
        _observe_streak(observed, settled)
        if pending is not None:
            self._rearmed(pending)
        elif settled and retained_hold:
            logger.info('event=enrichment_outbox outcome=held reason=%s', reason)
        return settled

    def defer(self, claim: Claim, available_at: float, reason: str, *, now: float) -> str | None:
        """Re-arm a deferred row. ``reason`` is the consumer's custody cause when it has one.

        Same episode rule as the sync handler's custody deferral (#24264): a long-stuck cause backs
        off (``outbox.custody_defer_until``). The C3 consumer serves prod (ENRICHMENT_ROUTE=
        enrichment_queue), where this claim/defer loop was ~130k writes/h on 2026-11-02.
        """
        outbox = _outbox()

        def rearm(old):
            if not _holds(old, claim):
                return old, None
            if reason == outbox.FINALIZATION_OWNER_REFUSAL:
                parked = outbox.park_for_ownership(old, now)
                return parked, parked
            cause = reason
            if cause == outbox.age_gate.UNCLOSABLE:
                if old.get('version') == claim.payload.get('version'):
                    parked = outbox.age_gate.park_row(old, now=now)
                    return parked, parked
                cause = 'open_live_target'  # Speech landed during the callback; keep it armed.
            pending = dict(old)
            pending.pop('summary_seen_by', None)
            if reason == outbox.V3_CUSTODY_DEFER_REASON:
                pending['v3_custody_defers'] = min(
                    outbox.V3_CUSTODY_MAX_DEFERS, (old.get('v3_custody_defers') or 0) + 1
                )
            since = outbox.custody_deferred_since(old, cause, now)
            due = outbox.custody_defer_until({'defer_reason': cause, 'defer_until': available_at}, since, now)
            if cause == tail_refresh.WARMING:
                due = tail_refresh.settle_warming(old, pending, claim.payload.get('tail_start_at'), due)
            pending.update(
                deferred_reason=cause,
                deferred_since=since,
                due_at=due,
                task_due_at=due,
                task_token=uuid.uuid4().hex,
                lease_until=0,
                owner=None,
                wake_check_after=due,
            )
            return pending, pending

        from database.conversation_effect_fence import ConversationEffectFenced

        if (
            reason == outbox.FINALIZATION_OWNER_REFUSAL
            and claim.payload.get('sync_hold')
            and self._privacy_blocked is None
            and (self._bound_client is not None or outbox.owns_runtime())
        ):
            from utils.enrichment.custody import mutate_with_privacy_fence

            # The source can change custody while the callback holds a lease.
            # Park only while the lease and live privacy authority still hold.
            pending = mutate_with_privacy_fence(
                claim.row_id,
                lambda old, _load_created_at, _source, _transaction: rearm(old),
                wake_token=None,
                stale=None,
                blocked=None,
                client=self._bound_client,
                lease_owner=claim.lease_token,
            )
        else:
            try:
                pending = self._mutate(claim.row_id, rearm, guard_deletion=True)
            except ConversationEffectFenced:
                return None
        if pending is None:
            return None
        if reason == tail_refresh.WARMING:
            tail_refresh.record_warming(pending, claim.payload.get('tail_start_at'))
        if reason == outbox.V3_CUSTODY_DEFER_REASON:
            logger.info('event=enrichment_outbox outcome=deferred reason=%s', reason)
        if pending.get('dormant'):
            return pending['task_token']  # Parked: no wake to arm.
        if not outbox.ownership_parked(pending):
            self._rearmed(pending)
        return pending['task_token']

    def repair(self, claim: Claim, retry_revision: int, *, now: float) -> str | None:
        """Enrichment-only: a repair lost its revision race; re-arm now behind the newer revision's fence."""

        observed: dict[str, int] = {}

        def rearm(old):
            observed.clear()
            if not _holds(old, claim):
                return old, None
            pending = dict(old)
            pending.pop('summary_seen_by', None)
            _bump_streak(pending, observed)
            due = min(now, pending['due_at'])
            pending.update(
                summary_repair=True,
                summary_expected_revision=retry_revision,
                lease_until=0,
                owner=None,
                task_token=uuid.uuid4().hex,
                task_due_at=due,
                due_at=due,
            )
            return pending, pending

        pending = self._mutate(claim.row_id, rearm)
        _observe_streak(observed, pending is not None)
        if pending is None:
            return None
        self._rearmed(pending)
        return pending['task_token']

    def release(self, claim: Claim, reason: str, *, now: float) -> bool:
        """RETRY: drop the lease and keep the wake token, so the queue's own retry can claim again.

        If a producer rotated the wake token under this lease, the queue retries the old (now stale) task and
        the new wake may already have been answered BUSY. Then re-arm under a fresh token and wake it.
        """

        if isinstance(claim, _VersionedClaim) and claim.payload.get('sync_hold') and reason == 'callback_pending':
            ref, version = claim.write_version
            if ref == self._client().collection(_outbox().COLLECTION).document(claim.row_id):
                try:
                    ref.update(
                        {'lease_until': 0, 'owner': None, 'summary_seen_by': firestore.DELETE_FIELD},
                        option=firestore.LastUpdateOption(version),
                    )
                    return True
                except (FailedPrecondition, NotFound):
                    # A heartbeat, producer rotation, or deletion changed the row.
                    # Resolve custody through the ordinary lease-token CAS.
                    pass

        observed: dict[str, int] = {}

        def drop(old):
            observed.clear()
            if not _holds(old, claim):
                return old, (False, None)
            row = {**old, 'lease_until': 0, 'owner': None}
            row.pop('summary_seen_by', None)
            if reason == 'persistence_fenced':  # the sync revision moved under this run (#24660)
                _bump_streak(row, observed)
            if claim.wake_token and row.get('task_token') != claim.wake_token:
                row.update(task_token=uuid.uuid4().hex, task_due_at=row['due_at'])
                return row, (True, row)
            return row, (True, None)

        released, rearmed = self._mutate(claim.row_id, drop)
        _observe_streak(observed, released)
        if rearmed is not None:
            self._rearmed(rearmed)
        return released

    def rearm_released(self, row_id: str, wake_token: str, *, now: float) -> bool:
        """Re-arm a released row whose queue retry was already answered, under a fresh token, and wake it.

        The enrichment route answers a 409 at its delivery budget while the worker still holds the lease, so
        that retry is consumed as BUSY. A worker that then releases (RETRY) has no live task left; without this
        its row waits for the sweep's repair threshold.
        """

        def rotate(old):
            if old is None or old.get('dormant') or old.get('task_token') != wake_token:
                return old, None
            if old.get('owner') or old.get('lease_until', 0) > now:
                return old, None  # A newer claim owns it, so its own settlement wakes it.
            row = {**old, 'task_token': uuid.uuid4().hex, 'task_due_at': old['due_at']}
            return row, row

        rearmed = self._mutate(row_id, rotate)
        if rearmed is not None:
            self._rearmed(rearmed)
        return rearmed is not None

    def settle_parked_hold(self, snapshot: DocumentSnapshot, source_hint: dict[str, Any], now: float) -> str | None:
        """Settle a finished Go obligation while the sweep checks live privacy."""
        from config.demand_processing import enabled
        from utils.conversations.summary_delivery import present
        from utils.enrichment import age_gate
        from utils.enrichment.custody import mutate_with_privacy_fence
        from utils.sync.go_finalization import completed_revision

        candidate = snapshot.to_dict() or {}
        if (
            self._privacy_blocked is not None
            or enabled()
            or not _ordinary_go_hold(candidate)
            or not candidate.get('task_token')
            or not (
                _go_summary_witness(source_hint)
                or _go_minimum_discard(source_hint)
                or (
                    _go_minimum_kept_without_summary(source_hint)
                    and not isinstance(candidate.get('first_week_summary'), dict)
                )
            )
        ):
            return None
        outbox = _outbox()
        owner = uuid.uuid4().hex

        def settle(row, load_created_at, source, _transaction):
            if not outbox.ownership_parked(row) or row.get('due_at') != candidate.get('due_at'):
                return row, 'stale'
            # Keep age parking, handbacks, repairs and incomplete work on the
            # existing sweep path. A memo-only decision exports no source.
            if (
                source is None
                or age_gate.parked(row)
                or outbox.skip_ancient_fresh(row, now=now)
                or (row.get('summary_lane') == 'batch' and row.get('first_summary_policy') is None)
                or age_gate.expiration_patch(row, self._bound_client, now=now, load_created_at=load_created_at)
            ):
                return row, 'checked'
            live = source.to_dict() or {}
            if (
                _ordinary_go_hold(row)
                and (
                    (_go_minimum_discard(live) and completed_revision(live))
                    or (_go_minimum_kept_without_summary(live) and not isinstance(row.get('first_week_summary'), dict))
                )
                and not live.get('is_deleted')
                and not live.get('sync_merged_into')
                and not present(live.get('structured'))
            ):
                return None, 'settled'
            receipt = _completed_go_receipt(row, live, owner, now=now)
            if receipt is None:
                return row, 'checked'
            receipt.update(task_due_at=now, task_token=uuid.uuid4().hex)
            return receipt, 'settled'

        return mutate_with_privacy_fence(
            snapshot.id,
            settle,
            wake_token=candidate['task_token'],
            stale='stale',
            blocked='discarded',
            client=self._bound_client,
            scanned=snapshot,
        )

    def sweep(self, *, now: float, limit: int = 100) -> SweepCounts:
        # Share legacy's bounded inspection progress; per-row CAS still owns custody.
        counts = _outbox().sweep(
            now=now,
            limit=limit,
            discard=lambda row_id: self._blocked(row_id) is True,
            client=self._bound_client,
            wake=None if self._create_wake is None else self._wake,
            cursor=True,
            settle_parked=self.settle_parked_hold,
        )
        return SweepCounts(
            rewoken=counts['repaired'],
            expired_leases=counts.get('expired', 0),
            discarded=counts.get('discarded', 0),
            errors=counts['error'],
        )


ENRICHMENT_OUTBOX = FirestoreEnrichmentOutbox()


def FirestoreOutbox(  # noqa: N802 (the conformance suite's factory name, contract (b))
    kind: OutboxKind,
    *,
    client: Any = None,
    privacy_blocked: Callable[[str, Mapping[str, Any]], bool] | None = None,
    create_wake: Callable[[str, str, float], None] | None = None,
) -> Outbox:
    """A Firestore outbox bound to ``client``; the conformance suite injects the privacy check and task creator."""
    if OutboxKind(kind) is OutboxKind.PROVIDER_STT:  # lane 8 (lead ruling 10-19)
        from database.outbox_provider_stt import FirestoreProviderSttOutbox

        return FirestoreProviderSttOutbox(client, privacy_blocked=privacy_blocked, create_wake=create_wake)
    if OutboxKind(kind) is not OutboxKind.ENRICHMENT:
        raise NotImplementedError(f'no Firestore outbox for {OutboxKind(kind).value} in this window')
    return FirestoreEnrichmentOutbox(client, privacy_blocked=privacy_blocked, create_wake=create_wake)


@functools.cache
def provider_stt_outbox() -> FirestoreProviderSttOutbox:
    # Lazy so the selector stays import-light; cached so every caller shares one instance, like enrichment.
    from database.outbox_provider_stt import FirestoreProviderSttOutbox

    return FirestoreProviderSttOutbox()


def firestore_outbox(kind: OutboxKind) -> Outbox:
    """The Firestore implementation behind ``database.outbox.outbox_for`` in this window."""
    if OutboxKind(kind) is OutboxKind.ENRICHMENT:
        return ENRICHMENT_OUTBOX
    if OutboxKind(kind) is OutboxKind.PROVIDER_STT:  # lane 8 (lead ruling 10-19)
        return provider_stt_outbox()
    raise NotImplementedError(f'no Firestore outbox for {OutboxKind(kind).value} in this window')
