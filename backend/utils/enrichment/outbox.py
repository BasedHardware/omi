"""Durable, trailing-edge enrichment outbox (moved from ``utils/sync/reprocess.py``, plan C2).

Only IDs and scheduling metadata live here. A deterministic task name survives a
lost enqueue acknowledgement. The existing sequencer sweep repairs missing or
exhausted tasks in bounded batches, including a crash between mark and enqueue.
"""

from __future__ import annotations
from utils.observability import batch_rollout
from utils.observability.delivery import record_delivery
from utils.observability.sweep_age import skip_ancient
from utils.observability.fallback import record_fallback
from utils.observability.reasons import ConsumerReason

from utils.observability.queue_flow import record_queue_rows
from utils.enrichment.receipts import flow_event as flow_event, flow_state as flow_state
import math
import logging
import os
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext
from collections.abc import Iterator
from typing import Any, Callable, Literal, TypeGuard
from urllib.parse import urlsplit
from time import monotonic

from google.cloud import firestore
from google.api_core.exceptions import InvalidArgument
from prometheus_client import Counter

from utils.conversations import summary_delivery
from config import enrichment as enrichment_config
from config.summary_guarantee import (
    ADMITTED_OWNER,
    deadline_seconds,
    first_summary_pending,
    first_week_enabled,
    first_week_open,
    first_week_window_can_open,
    preserves_admitted,
)
from config.policy import FirstSummaryPolicy, resolve_stage_policy
from config.sync_reprocess import settle_seconds
from utils.enrichment import age_gate, late_words, tail_refresh
from utils.enrichment.row_cas import COLLECTION as COLLECTION, ResultT, Row, compare_and_swap as _cas
from utils.enrichment.retry_reason import FirstSummaryCallbackPending as FirstSummaryCallbackPending
from utils.sync import processing_hold

from config.record_latency import record_notes_eager_enabled
from database import record_notes_hold
from database._client import get_firestore_client
from database.conversation_effect_fence import ConversationEffectFenced
from database.enrichment_outbox_schema import ENRICHMENT_OUTBOX_COLLECTION as COLLECTION, key as key
from database.enrichment_outbox_schema import summary_receipt_fields
from database import users as users_db
from database.summary_processing import (
    EmptyFailureOutcome,
    record_empty_failure,
    record_first_week_attempt_failure,
)
from models.finalization_owner import REFUSAL as FINALIZATION_OWNER_REFUSAL, python_owns_finalization

logger = logging.getLogger(__name__)

LEASE_SECONDS = 1800  # Greater than the Cloud Tasks dispatch deadline.
FIRST_SUMMARY_LEASE_SECONDS = 120
FIRST_SUMMARY_HEARTBEAT_SECONDS = 30
REPAIR_SECONDS = 1800
WAKE_CHECK_SECONDS = 300
LIVE_DEFER_SECONDS = 120
OWNERSHIP_PROBE_SECONDS = 3600
# Custody deferrals whose cause can outlive the obligation: a merge redirect that
# never resolves or a missing row. Past the grace a reason's episode
# (``deferred_since``) polls hourly. Live captures are not polled: they wake their
# waiters on completion and end at one deadline (``utils/sync/capture_deadline``).
STUCK_DEFER_REASONS = frozenset({'redirect_unresolved', 'conversation_missing'})
STUCK_DEFER_GRACE_SECONDS = 6 * 3600
STUCK_DEFER_POLL_SECONDS = 3600
# Both bindings stay valid so rows created before the C3 switch drain on their stored handler.
HANDLER_PATHS = ('/v2/sync-jobs/run', '/v2/enrichment/run')
COALESCED = Counter('sync_reprocess_coalesced_total', 'Sync updates folded into an existing enrichment obligation')
UNBOUND = Counter('sync_reprocess_unbound_total', 'Sync obligations awaiting a complete worker binding', ['action'])
# A conversation row at Firestore's 1 MiB ceiling refuses every enrichment write (#23341).
HELD_DOCUMENT_SIZE_LIMIT = 'document_size_limit'
V3_CUSTODY_DEFER_REASON = ConsumerReason.V3_CUSTODY_CONFLICT.value
V3_CUSTODY_MAX_DEFERS = 2
# A kept first-summary run that returned no summary text. The strike is recorded by
# ``record_empty_failure``; the row is re-armed for its bounded retry under this cause
# instead of letting ``SummaryOutputUnavailable`` escape the request as a 500.
EMPTY_OUTPUT_DEFER_REASON = 'empty_output'
# A stored transcript that cannot be decrypted will not decrypt on the next delivery
# either (SCA-4178). The obligation parks dormant on its first delivery with this
# counted reason instead of re-raising a pending callback until the 72 h age gate.
TRANSCRIPT_UNREADABLE_REASON = 'transcript_unreadable'
# Holds a new content revision must be able to clear: ``mark`` reopens the row and only
# the newest bytes are classified. ``HELD_DOCUMENT_SIZE_LIMIT`` keeps its existing
# rollover semantics and is deliberately not listed here.
TERMINAL_HOLD_REASONS = frozenset({TRANSCRIPT_UNREADABLE_REASON, ConsumerReason.SUMMARY_CLAIM_TOO_LARGE.value})


def custody_deferred_since(row: Row, reason: str, now: float) -> float:
    """Start of the row's current, uninterrupted deferral for ``reason``.

    A different reason, or a completed callback, starts a new episode. It can
    never predate the obligation's own acceptance, so a reopened dormant row
    does not inherit an old episode.
    """
    since = row.get('deferred_since') if row.get('deferred_reason') == reason else None
    if not isinstance(since, (int, float)):
        return now
    first = row.get('first_pending_at')
    return max(since, first) if isinstance(first, (int, float)) else since


def custody_defer_until(context: Row, deferred_since: float, now: float) -> float:
    """Next wake for a callback custody deferral; long-stuck causes back off, never before ``defer_until``."""
    due, reason = context.get('defer_until', now + LIVE_DEFER_SECONDS), context.get('defer_reason')
    stuck = reason in STUCK_DEFER_REASONS and now - deferred_since >= STUCK_DEFER_GRACE_SECONDS
    return max(due, now + STUCK_DEFER_POLL_SECONDS) if stuck else due


def _is_document_size_limit(error: BaseException) -> bool:
    # Imported at the call: unit suites stub database._client without this predicate.
    from database._client import is_document_size_limit_error

    return is_document_size_limit_error(error)


class TranscriptUnreadable(RuntimeError):
    """The stored transcript cannot be decrypted; the same bytes cannot succeed on a retry.

    Permanent classification, never a pending callback: the delivery keeps the stored
    ciphertext and any delivered summary untouched, makes no provider call, and parks
    the obligation dormant with ``TRANSCRIPT_UNREADABLE_REASON`` on its first delivery.
    """


def terminal_hold(reason: object) -> bool:
    """Whether an outbox settlement reason is a terminal hold that keeps the row dormant."""
    return isinstance(reason, str) and reason in TERMINAL_HOLD_REASONS


def owns_runtime() -> bool:
    from utils.sync.stage import production_stage

    return bool(os.getenv('FIRESTORE_EMULATOR_HOST')) or production_stage()


def batch_notes_reserved(row: Row) -> bool:
    # The native worker can recover an ambiguous POST by key. Lease expiry
    # alone cannot give Python permission to regenerate the same paid turn.
    return bool(
        row.get('go_batch_notes_key')
        and row.get('go_session_summary')
        and row.get('go_batch_version') == row.get('version')
        and not row.get('effects_only')
    )


def ownership_parked(row: Row) -> bool:
    return bool(row.get('dormant') and row.get('finalization_owner_parked'))


def park_for_ownership(row: Row, now: float) -> Row:
    return {
        **row,
        'dormant': True,
        'finalization_owner_parked': True,
        'deferred_reason': FINALIZATION_OWNER_REFUSAL,
        'due_at': now + OWNERSHIP_PROBE_SECONDS,
        'task_due_at': None,
        'owner': None,
        'lease_until': 0,
        'summary_seen_by': None,
    }


def _ownership_released(row: Row, client: Any, *, first_source: list[Row | None] | None = None) -> bool:
    """Probe parked debt on the same conversation path as its callback."""
    from database import conversations as conversations_db
    from utils.sync.bridge_pending import FIELD as bridge_field
    from utils.sync.go_finalization import completed_revision

    cid = row['conversation_id']
    uid = row['uid']
    visited = set()
    fields = [
        'finalization_engine',
        'finalization_owner_epoch',
        'sync_merged_into',
        bridge_field,
        'deleted',
        'sync_content_revision',
        'go_finalization_custody.status',
        'go_finalization_custody.fanout_status',
        'go_finalization_custody.go_fanout_sync_revision',
    ]
    if first_source is not None:
        fields += [
            'status',
            'is_deleted',
            'discarded',
            'summary_output_present',
            'data_protection_level',
            'go_finalization_custody.terminal_outcome',
            'go_sync_minimum_discarded',
            'go_sync_minimum_revision',
            'summary_blocked_reason',
            'summary_discard_receipted',
        ]
    while isinstance(cid, str) and cid and '/' not in cid and cid not in visited and len(visited) < 16:
        visited.add(cid)
        current = conversations_db.get_conversation_raw_snapshot(uid, cid, firestore_client=client, field_paths=fields)
        if first_source is not None and not first_source:
            first_source.append(current)
        if current is None:
            return True  # Let normal custody settle a disappeared target.
        if not python_owns_finalization(current):
            # This callback can retry a pending bind or acknowledge finished Go work
            # for its own source. Redirect and effects work still requires Python custody.
            return (
                cid == row['conversation_id']
                and not row.get('effects_only')
                and (current.get('finalization_engine') == 'pending' or completed_revision(current))
            )
        if row.get('effects_only'):
            return True  # Lazy enrichment acts on this conversation only.
        bridge = current.get(bridge_field)
        cid = current.get('sync_merged_into') or (bridge.get('target_id') if isinstance(bridge, dict) else None)
    return True


def _mutate(
    document_id: str,
    operation: Callable[[Row | None], tuple[Row | None, ResultT]],
    *,
    guard_deletion: bool = False,
    prefer_create: bool = False,
) -> ResultT:
    if not owns_runtime():
        raise RuntimeError('sync reprocess outbox requires production or a Firestore emulator')
    return _cas(
        get_firestore_client(), document_id, operation, guard_deletion=guard_deletion, prefer_create=prefer_create
    )


def mutate_row(
    document_id: str,
    operation: Callable[[Row | None], tuple[Row | None, ResultT]],
    *,
    client: Any = None,
    guard_deletion: bool = False,
) -> ResultT:
    """Public CAS entry for ``database.outbox_firestore``; resolves ``_mutate`` per call unless bound to a client."""
    if client is not None:
        return _cas(client, document_id, operation, guard_deletion=guard_deletion)
    if guard_deletion:
        return _mutate(document_id, operation, guard_deletion=True)
    return _mutate(document_id, operation)


def wake_row(row: Row) -> None:
    """Public wake entry for ``database.outbox_firestore``; resolves ``_enqueue`` per call."""
    _enqueue(row)


def _valid_dispatch_fields(dispatch: object) -> TypeGuard[dict[str, str]]:
    if not isinstance(dispatch, dict):
        return False
    for field in ('queue', 'handler', 'audience', 'invoker_sa'):
        value = dispatch.get(field)
        if not isinstance(value, str) or not value or value != value.strip():
            return False
    return '/' not in dispatch['queue']


def valid_dispatch_binding(dispatch: object) -> TypeGuard[dict[str, str]]:
    """A binding belongs to the receiving sync handler, including its audience."""
    if not _valid_dispatch_fields(dispatch):
        return False
    try:
        url = urlsplit(dispatch['handler'])
    except ValueError:
        return False
    return (
        url.scheme == 'https'
        and bool(url.netloc)
        and url.path.endswith(HANDLER_PATHS)
        and not url.query
        and not url.fragment
        and dispatch['audience'] == dispatch['handler']
    )


def valid_effects_binding(row: dict[str, Any]) -> bool:
    dispatch = row.get('dispatch')
    if valid_dispatch_binding(dispatch):
        return True
    if not row.get('effects_only') or not _valid_dispatch_fields(dispatch):
        return False
    try:
        handler, audience = urlsplit(dispatch['handler']), urlsplit(dispatch['audience'])
        return (
            handler.scheme == audience.scheme == 'https'
            and bool(handler.netloc)
            and handler.netloc == audience.netloc
            and not handler.query
            and not handler.fragment
            and handler.path.endswith('/v1/conversation-finalization-jobs/run')
            and audience.path in ('', '/', handler.path)
            and not audience.query
            and not audience.fragment
        )
    except ValueError:
        return False


def _conversation_scheduling_metadata(uid: str, conversation_id: str) -> dict[str, Any]:
    """Read only scheduling fields; never use mark time as conversation creation time."""
    snapshot = (
        get_firestore_client()
        .document(f'users/{uid}/conversations/{conversation_id}')
        .get(
            field_paths=['finished_at', 'created_at', 'started_at', 'first_week_summary', 'processing_tier'],
            timeout=2,
            retry=None,
        )
    )
    return snapshot.to_dict() or {}


def _finished_at_from_metadata(data: dict[str, Any]) -> object:
    return data.get('finished_at') if data.get('finished_at') is not None else data.get('created_at')


def _conversation_finished_at(uid: str, conversation_id: str) -> object:
    """Read the freshness clock; a late obligation is not a fresh conversation."""
    return _finished_at_from_metadata(_conversation_scheduling_metadata(uid, conversation_id))


def conversation_finished_at(uid: str, conversation_id: str) -> object:
    """Public read of the freshness clock (``finished_at``, else ``created_at``) for lane checks."""
    return _conversation_finished_at(uid, conversation_id)


def _recent_conversation(uid: str, conversation_id: str, now: float, *, metadata: dict[str, Any] | None = None) -> bool:
    if (
        enrichment_config.route() != 'enrichment_queue'
        or not enrichment_config.fresh_queue()
        or enrichment_config.fresh_max_age_seconds() == 0
    ):
        return False
    try:
        finished_at = (
            _conversation_finished_at(uid, conversation_id)
            if metadata is None
            else _finished_at_from_metadata(metadata)
        )
        return enrichment_config.recently_finished(finished_at, now=now)
    except Exception:
        # Metadata failure keeps work on the established queue; no obligation is lost.
        record_fallback(
            component='sync_dispatch',
            from_mode='enrichment_fresh',
            to_mode='enrichment_queue',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False


def dispatch_binding(
    *, backfill: bool = False, effects_only: bool = False, recent: bool = False, first_week: bool = False
) -> dict[str, str] | None:
    if enrichment_config.route() == 'enrichment_queue':
        binding = enrichment_config.dispatch_binding(
            backfill=backfill, effects_only=effects_only, recent=recent, first_week=first_week
        )
        if valid_dispatch_binding(binding):
            return binding
        record_fallback(
            component='sync_dispatch',
            from_mode='enrichment_queue',
            to_mode='sync_handler',
            reason='config_incomplete',
            outcome='degraded',
            log=logger,
        )
    handler = os.getenv('SYNC_TASKS_HANDLER_URL', '')
    binding = {
        'queue': os.getenv('SYNC_TASKS_QUEUE', ''),
        'handler': handler,
        'audience': os.getenv('SYNC_TASKS_OIDC_AUDIENCE') or handler,
        'invoker_sa': os.getenv('SYNC_TASKS_INVOKER_SA', ''),
    }
    return binding if valid_dispatch_binding(binding) else None


def _task_name(row: Row) -> str:
    document_id = row.get('document_id') or key(row['uid'], row['conversation_id'])
    name = f"sr-{document_id}-{row['task_token']}"
    if row.get('wake_generation'):
        name += f"-repair-{row['wake_generation']}"
    return name


def _wake_exists(row: Row) -> bool:
    from utils.cloud_tasks import named_task_exists

    if not valid_effects_binding(row):
        raise RuntimeError('sync reprocessing requires a complete worker binding')
    return named_task_exists(row['dispatch']['queue'], _task_name(row))


def effects_may_run_early(row: Any) -> bool:
    # Explicit demand may skip the idle wait, never a worker's settlement fence.
    return bool(row.get('effects_only') and not row.get('deferred_reason'))


def _enqueue(row: dict[str, Any]) -> None:
    from utils.cloud_tasks import enqueue_named_task

    # A backfill obligation is repaired by the fresh service's sweep. Retain
    # the originating queue/worker/identity rather than borrowing that sweep's
    # fresh capacity or audience. These bindings contain no credentials.
    dispatch = row.get('dispatch')
    if not valid_effects_binding(row):
        raise RuntimeError('sync reprocessing requires a complete worker binding')
    assert isinstance(dispatch, dict)
    handler = dispatch['handler']
    if not (
        handler.endswith(HANDLER_PATHS)
        or row.get('effects_only')
        and handler.endswith('/v1/conversation-finalization-jobs/run')
    ):
        raise RuntimeError('sync reprocessing requires the sync worker handler binding')
    from utils.conversations.demand_processing import schedule

    document_id = row.get('document_id') or key(row['uid'], row['conversation_id'])
    payload = {'kind': 'sync_reprocess', 'key': document_id, 'task_token': row['task_token']}
    name = _task_name(row)

    first_summary = first_summary_pending(row)
    if not first_summary and schedule(
        row['uid'],
        document_id,
        payload,
        dispatch,
        name,
        not_before=row['due_at'],
        effects_only=effects_may_run_early(row),
        immediate=bool(row.get('immediate')),
    ):
        return
    from config.demand_processing import enabled

    eager_recovery = effects_may_run_early(row) and enabled(row['uid'])
    enqueue_named_task(
        dispatch['queue'],
        handler,
        name,
        payload,
        audience=dispatch['audience'],
        invoker_sa=dispatch['invoker_sa'],
        schedule_at=math.ceil(time.time() if eager_recovery else row['due_at']),
    )


def mark(
    uid: str,
    conversation_id: str,
    language: str,
    *,
    now: float | None = None,
    mutate: Callable | None = None,
    end_tail: bool = False,
    tail_summary_seen: bool = False,
    effects_only: bool = False,
    snapshot_summary: bool = False,
    sync_hold: bool = False,
    merge_hold: bool = False,
    fresh_assignment: bool = False,
    scheduling_metadata: dict[str, Any] | None = None,
) -> None:
    """Record one enrichment obligation.

    Projection may inject a transactional mutation to commit its replay receipt
    and privacy fences with this obligation. The default retains the normal
    CAS path; both paths enqueue only after durable persistence.

    A caller that just created the conversation can try a guarded outbox
    create first. An existing obligation is still coalesced under its version.
    It can also pass the scheduling fields committed by that assignment.
    """
    if mutate is not None and not owns_runtime():
        raise RuntimeError('sync reprocess projection requires production or a Firestore emulator')
    current = time.time() if now is None else now
    stamps: list[tuple[str, str]] = []
    first_week = None
    initial_recent = None
    metadata = scheduling_metadata if fresh_assignment else None
    if not effects_only and first_week_enabled():
        try:
            if metadata is None:
                metadata = _conversation_scheduling_metadata(uid, conversation_id)
        except Exception as error:
            record_fallback(
                component='other',
                from_mode='first_week_metadata',
                to_mode='retry',
                reason='unavailable',
                outcome='exhausted',
                log=logger,
            )
            raise RuntimeError('first-week conversation metadata read failed; retry the outbox mark') from error
        else:
            first_week = first_week_for_obligation(uid, metadata=metadata, now=current)
    if metadata is not None and not effects_only:
        initial_recent = _recent_conversation(uid, conversation_id, current, metadata=metadata)
    update = mark_update(
        uid,
        conversation_id,
        language,
        current=current,
        settle_at=current + (10 if end_tail else settle_seconds()),
        coalesce='end_tail' if end_tail else 'max',
        tail_summary_seen=tail_summary_seen,
        effects_only=effects_only,
        batch=mutate is not None,
        snapshot_summary=snapshot_summary,
        first_week=first_week,
        initial_recent=initial_recent,
        stamps=stamps,
        sync_hold=sync_hold,
        merge_hold=merge_hold,
    )
    document_id = key(uid, conversation_id + ('\0effects' if effects_only else ''))
    try:
        if mutate is None and fresh_assignment and not snapshot_summary:
            row, coalesced = _mutate(document_id, update, guard_deletion=True, prefer_create=True)
        elif mutate is None:
            row, coalesced = _mutate(document_id, update, guard_deletion=True)
        else:
            row, coalesced = mutate(document_id, update)
    except ConversationEffectFenced:
        return
    record_summary_stamps(stamps)
    if coalesced:
        COALESCED.inc()
    if row.get('_wake', not coalesced) and valid_dispatch_binding(row.get('dispatch')):
        _enqueue(row)  # Failure leaves the obligation durable for the sweep.
    elif not valid_dispatch_binding(row.get('dispatch')):
        UNBOUND.labels(action='mark').inc()


def mark_update(
    uid: str,
    conversation_id: str,
    language: str,
    *,
    current: float,
    settle_at: float,
    coalesce: Literal['min', 'max', 'end_tail'],
    effects_only: bool,
    batch: bool,
    tail_summary_seen: bool = False,
    policy_id: str | None = None,
    new_dispatch: Callable[[], dict[str, str] | None] | None = None,
    snapshot_summary: bool = False,
    first_week: dict[str, Any] | None = None,
    initial_recent: bool | None = None,
    stamps: list[tuple[str, str]] | None = None,
    sync_hold: bool = False,
    merge_hold: bool = False,
) -> Callable[[Row | None], tuple[Row, tuple[Row, bool]]]:
    """The CAS operation behind ``mark`` and ``Outbox.enqueue``: one obligation per key, coalesced.

    ``settle_at`` is the requested wake; an open row keeps the later (``max``, settle) or the earlier
    (``min``, deadline) of the two. ``new_dispatch`` may supply a new row's binding (backfill); it is
    called only when no row exists, so a coalesced append never re-resolves it.

    ``snapshot_summary`` (E1) records the first-summary policy on a new or reopened obligation, or on an
    open one that predates snapshots; ``stamps`` collects ``(source, policy_id)`` for telemetry after commit.
    """
    candidate: FirstSummaryPolicy | None = None
    recent = initial_recent

    def update(old: Row | None) -> tuple[Row, tuple[Row, bool]]:
        from utils.enrichment.age_gate import parked

        if old and parked(old):
            # Parking is reversible custody: new content reopens the obligation
            # with fresh clocks. Clear by value because the CAS write merges.
            old = {**old, **age_gate.reopened_fields(current)}
        nonlocal candidate, recent
        if stamps is not None:
            stamps.clear()  # A CAS or transaction retry re-runs this operation.
        if old and old.get('summary_blocked_reason') in summary_delivery.EMPTY_BLOCKED_REASONS:
            return old, ({**old, '_wake': False}, True)
        if old and ownership_parked(old):
            row = {
                **old,
                'language': language,
                'version': old.get('version', 0) + 1,
                'latest_pending_at': max(old.get('latest_pending_at', current), current),
            }
            if sync_hold or merge_hold:
                row['sync_hold'] = True
            if merge_hold:
                row['merge_hold'] = True
            if sync_hold and not merge_hold:
                row['sync_hold_requested'] = True
            return row, ({**row, '_wake': False}, True)
        if old:
            old = late_words.joined(old, now=current)
        row = dict(old or {})
        if coalesce != 'end_tail' and tail_refresh.pending(old):
            row.pop('due_at', None)  # A non-tail producer takes over without inheriting the tail delay.
        row.pop('_wake', None)  # Dispatch intent belongs to this CAS result, not its persisted replay.
        row.update(
            document_id=key(uid, conversation_id + ('\0effects' if effects_only else '')),
            uid=uid,
            conversation_id=conversation_id,
            language=language,
            version=row.get('version', 0) + 1,
            due_at=(
                max(row.get('due_at') or 0, settle_at)
                if coalesce == 'max'
                else min(row.get('due_at') or float('inf'), settle_at)
            ),
        )
        if policy_id is not None:
            row['policy_id'] = policy_id
        # Timestamp every durable obligation, even before rollout. Neither an
        # append nor a retry owns the original acceptance time.
        row['first_pending_at'] = current if old and old.get('dormant') else row.get('first_pending_at', current)
        # New coalesced work must not inherit an ancient obligation's sweep admission age.
        row['latest_pending_at'] = (
            current if old and old.get('dormant') else max(row.get('latest_pending_at', current), current)
        )
        if snapshot_summary and (not old or old.get('dormant') or row.get('first_summary_policy') is None):
            if candidate is None:
                candidate = resolve_stage_policy(
                    uid, 'first_summary', obligation=old if old and not old.get('dormant') else None
                )
            row['first_summary_policy'] = candidate.to_dict()
            row['first_summary_policy_source'] = 'creation' if not old or old.get('dormant') else 'fallback'
            if stamps is not None:
                stamps.append((row['first_summary_policy_source'], candidate.policy_id))
        if 'expires_at' in row:
            row['expires_at'] = None  # CAS updates merge fields; reopening must disarm Firestore TTL.
        row['dormant'] = False
        row['summary_repair'] = False
        row['effects_only'] = effects_only
        # A sync append coalesces into the same pending Batch obligation.
        # Clear its source only when a dormant row starts a new obligation.
        if old and old.get('dormant') and 'batch_rollout_engine' in row:
            row['batch_rollout_engine'] = None
            row['batch_rollout_accepted_at'] = None
            row['go_summary_cohort'] = None
        if old and old.get('dormant') and row.get('go_late'):
            row['go_late'] = None  # The late-words rebuild ended; this one is Python's own.

        if coalesce == 'end_tail' and tail_summary_seen and (not old or old.get('dormant')):
            row['summary_seen'] = True
        if first_summary_pending(row):
            row['summary_deadline_at'] = min(
                row.get('summary_deadline_at', float('inf')),
                row['first_pending_at'] + _deadline_seconds(row),
            )
            row['due_at'] = min(row['due_at'], row['summary_deadline_at'])
        from config.demand_processing import enabled

        demand_enabled = enabled(uid)
        if demand_enabled:
            # Keep demand's processing headroom when both policies are enabled;
            # revision reuse alone retains its upstream one-hour ceiling.
            row['first_pending_at'] = row.get('first_pending_at', current)
            ceiling = 3540 if demand_enabled else 3600
            row['due_at'] = min(row['due_at'], row['first_pending_at'] + ceiling)

        if old and not old.get('dormant') and old.get('sync_hold') and not old.get('merge_hold'):
            row['sync_hold_requested'] = True
        if old and old.get('dormant'):
            row.pop('merge_hold', None)
            row.pop('sync_hold_requested', None)
            if old.get('held_reason') in TERMINAL_HOLD_REASONS:
                # A producer admitted new work, so the newest bytes get their own
                # classification; a terminal hold is never a receipt for them. The CAS
                # write is a field merge, so clear by value instead of dropping the key.
                row['held_reason'] = None
                row['held_at'] = None
            if old.get('held_reason') == V3_CUSTODY_DEFER_REASON:
                # A producer admitted new work. Give it a fresh custody budget.
                for field in ('held_reason', 'held_at', 'v3_custody_defers', 'deferred_reason', 'deferred_since'):
                    row.pop(field, None)
        if sync_hold or merge_hold:
            row['sync_hold'] = True
            if sync_hold and not merge_hold:
                row['sync_hold_requested'] = True
            if merge_hold:
                row['merge_hold'] = True
            row['due_at'] = min(
                max(row.get('due_at') or 0, current + processing_hold.quiet_seconds()),
                row['first_pending_at'] + processing_hold.MAX_HOLD_SECONDS,
            )

        if coalesce == 'end_tail':
            tail_refresh.schedule(row, old, current)
        row.setdefault('summary_lane', 'batch' if batch else summary_delivery.lane({}))
        if first_week and not isinstance(row.get('first_week_summary'), dict):
            # Stored once on the row so the deadline, demotion and age-gate readers
            # never recompute a window from wall-clock age (SCA-4790).
            row['first_week_summary'] = dict(first_week)
        open_first_week = first_week_open(row, now=current)
        backfill = row['summary_lane'] == 'backfill' and not first_summary_pending(row)
        # Reserved slots serve first summaries only; refreshes need no clock lookup.
        if (old is None or old.get('dormant')) and first_summary_pending(row) and recent is None:
            recent = _recent_conversation(uid, conversation_id, current)
        # A CAS retry may observe a completed summary after caching its recency.
        fresh = first_summary_pending(row) and bool(recent)
        if old is None:
            row.update(
                task_token=uuid.uuid4().hex,
                task_due_at=row['due_at'],
                lease_until=0,
                dispatch=(new_dispatch() if new_dispatch else None)
                or dispatch_binding(
                    backfill=backfill, effects_only=effects_only, recent=fresh, first_week=open_first_week
                ),
            )
        elif old.get('dormant'):
            row['dispatch'] = dispatch_binding(
                backfill=backfill, effects_only=effects_only, recent=fresh, first_week=open_first_week
            )
        elif not valid_dispatch_binding(row.get('dispatch')):
            row['dispatch'] = None
        wake = old is None
        if old is not None and (old.get('dormant') or (row.get('task_due_at') or 0) > row['due_at']):
            row.update(task_token=uuid.uuid4().hex, task_due_at=row['due_at'])
            wake = True
        return row, ({**row, '_wake': wake}, old is not None)

    return update


def expedite_update(now: float) -> Callable[[Row | None], tuple[Row | None, Row | None]]:
    """The CAS operation behind ``FirestoreEnrichmentOutbox.expedite``: an open obligation becomes due now.

    It never creates, reopens or re-leases a row, so it cannot start an extra
    processing run: a missing, dormant, parked, empty-blocked, leased or already
    due row is returned unchanged. Moving the wake re-arms its named task under a
    new token; the old task fails its stale-token check.
    """

    def update(old: Row | None) -> tuple[Row | None, Row | None]:
        from utils.enrichment.age_gate import parked

        if (
            not old
            or old.get('dormant')
            or parked(old)
            or (old.get('go_late') or {}).get('waiting')  # The daily limit owns this row's next wake.
            or old.get('summary_blocked_reason') in summary_delivery.EMPTY_BLOCKED_REASONS
            or float(old.get('lease_until') or 0) > now
            or float(old.get('due_at') or 0) <= now
        ):
            return old, None
        row = dict(old)
        row.update(due_at=now, task_due_at=now, task_token=uuid.uuid4().hex, version=int(old.get('version') or 0) + 1)
        return row, row

    return update


def _deadline_seconds(row: Row) -> int:
    snapshot = row.get('first_summary_policy')
    if snapshot is not None:
        return FirstSummaryPolicy.from_dict(snapshot).first_summary_deadline_seconds
    return deadline_seconds()


def first_week_for_obligation(uid: str, *, metadata: dict[str, Any], now: float) -> dict[str, Any] | None:
    if not first_week_enabled():
        return None
    if metadata.get('processing_tier') == 'historical':
        return None
    stored_stamp = metadata.get('first_week_summary')
    if isinstance(stored_stamp, dict):
        return dict(stored_stamp)
    created_at = metadata.get('created_at') or metadata.get('started_at')
    if not first_week_window_can_open(created_at, now=now):
        return None
    stamp = users_db.first_week_stamp_for(uid, created_at)
    return stamp if first_week_open({'first_week_summary': stamp}, now=now) else None


def summary_policy_for(row: Row) -> bool:
    """E1: a snapshotted obligation decides first summary once; older rows read the live flags."""
    snapshot = row.get('first_summary_policy')
    if snapshot is not None:
        return FirstSummaryPolicy.from_dict(snapshot).first_summary_enabled
    return True


def stamp_claim_policy(row: Row, cache: dict[str, FirstSummaryPolicy], stamps: list[tuple[str, str]]) -> None:
    """E1: a batch obligation claimed without a snapshot gets a deterministic fallback one."""
    if row.get('summary_lane') != 'batch' or row.get('first_summary_policy') is not None:
        return
    if 'candidate' not in cache:
        cache['candidate'] = resolve_stage_policy(row['uid'], 'first_summary', obligation=row)
    candidate = cache['candidate']
    row['first_summary_policy'] = candidate.to_dict()
    row['first_summary_policy_source'] = 'fallback'
    stamps.append(('fallback', candidate.policy_id))


def record_summary_stamps(stamps: list[tuple[str, str]]) -> None:
    from config.policy.telemetry import record_policy_source

    for source, policy_id in stamps:
        record_policy_source('fallback' if source == 'fallback' else 'stage', policy_id)


@contextmanager
def _heartbeat(document_id: str, task_token: str, owner: str, context: Row) -> Iterator[None]:
    """Renew only this request's owner/token, stopping when the request exits.

    This scoped daemon does only a bounded CAS heartbeat, never model work.
    A lost owner cannot resurrect its lease; an in-flight RPC on shutdown also
    checks the stop event inside its CAS before writing.
    """
    stopped = threading.Event()

    def renew() -> None:
        while not stopped.wait(FIRST_SUMMARY_HEARTBEAT_SECONDS):

            def update(old: Row | None) -> tuple[Row | None, bool]:
                if (
                    stopped.is_set()
                    or old is None
                    or old.get('dormant')
                    or old.get('owner') != owner
                    or old.get('task_token') != task_token
                ):
                    return old, False
                expiry = time.time() + FIRST_SUMMARY_LEASE_SECONDS
                context['lease_until'] = expiry
                return {**old, 'lease_until': expiry}, True

            try:
                if not _mutate(document_id, update):
                    return
            except Exception as error:
                logger.warning('event=summary_heartbeat outcome=error exception_type=%s', type(error).__name__)

    worker = threading.Thread(target=renew, name='first-summary-heartbeat', daemon=True)
    worker.start()
    try:
        yield
    finally:
        stopped.set()
        worker.join(timeout=2)


def _dependency_error(error: Exception) -> bool:
    from utils.enrichment.retry_reason import dependency_failure, transient_dependency

    return dependency_failure(error) or transient_dependency(error)


def run(document_id: str, task_token: str, process: Callable[[str, str, str], Any], *, now: float | None = None) -> str:
    started = time.time()
    current = started if now is None else now
    from utils.conversations.demand_processing import admit
    from config.demand_processing import enabled

    if not admit(document_id, now=current, token=task_token):
        return 'priority_wait'
    owner = uuid.uuid4().hex
    cache: dict[str, FirstSummaryPolicy] = {}
    stamps: list[tuple[str, str]] = []
    expired_sources = []
    claim_owner = []

    tail_decision = None
    late_skip: list[str | None] = [None]  # The final attempt's answer.
    before: list[Row | None] = [None]

    def claim(old: Row | None) -> tuple[Row | None, tuple[str, Row | None]]:
        nonlocal tail_decision
        tail_decision = None
        late_skip[0], before[0] = None, old
        stamps.clear()
        expired_sources.clear()
        claim_owner.clear()
        if old is None or old.get('dormant') or old['task_token'] != task_token:
            return old, ('stale', None)
        if old.get('lease_until', 0) > current or batch_notes_reserved(old):
            return old, ('busy', None)
        # This legacy runner has no transactional pilot budget.
        if old.get(age_gate.held_backlog.FIELD) is True:
            park = age_gate.expiration_patch(old, None, now=current, allow_pilot=False)
            if park:
                return park, ('parked', None)
        if age_gate.parked(old) or (
            old.get('deferred_reason') in age_gate.LIVE_CUSTODY_DEFERRALS and age_gate.expired(old, now=current)
        ):
            return age_gate.park_row(old, now=current), ('parked', None)
        row = dict(old)
        stamp_claim_policy(row, cache, stamps)
        if row.get('sync_hold') and not processing_hold.enabled_for(row):
            row['due_at'] = current
        tail_refresh.protect_first(row)
        if row['due_at'] > current and (not effects_may_run_early(row) or not enabled(row['uid'])):
            row.update(task_token=uuid.uuid4().hex, task_due_at=row['due_at'])
            return row, ('deferred', row)

        if record_notes_eager_enabled() and row.get('record_notes_producers'):
            status, blocked = record_notes_hold.admit(row, get_firestore_client(), now=current)
            if status == 'stale':
                expired_sources.extend(blocked)
                claim_owner.append(row['uid'])
                return row, ('stale', None)
            if status == 'deferred':
                return row, ('deferred', row)

        if late_words.switched_off(row):
            # Settle it as the enrichment consumer does.
            receipt = {**row, **summary_receipt_fields(row, current)} if row.get('summary_seen') else None
            return receipt, ('late_words_off', None)
        row, late_skip[0] = late_words.admit(row, get_firestore_client(), None, now=current)
        if late_skip[0]:
            return row, ('deferred', row)
        tail_decision = tail_refresh.admit(row, current)
        if tail_decision and tail_decision.deferred:
            return row, ('deferred', row)
        first_summary = first_summary_pending(row)
        lease_seconds = FIRST_SUMMARY_LEASE_SECONDS if first_summary else LEASE_SECONDS
        row.update(lease_until=current + lease_seconds, owner=owner)
        return row, ('claimed', row)

    status, row = _mutate(document_id, claim)
    record_summary_stamps(stamps)
    late_words.record_skipped(late_skip[0])
    tail_refresh.record(tail_decision)
    if expired_sources:
        record_notes_hold.record_timeout(get_firestore_client(), claim_owner[0], expired_sources, now=current)
    if status in {'deferred', 'busy'}:
        record_queue_rows('enrichment_outbox', 'noop')
    if status == 'parked':
        age_gate.record_parked(before[0])
    if status == 'deferred':
        assert row is not None
        _enqueue(row)
        return status
    if status != 'claimed':
        return status
    assert row is not None
    # Exceptions leave a leased, dirty row. Retry/sweep recovers after expiry.
    summary_policy = summary_policy_for(row)
    summary_seen = False
    superseded = False
    retry_revision = None
    empty_blocked = False
    held_reason: str | None = None
    process_context: Row | None = None
    if row.get('effects_only'):
        from utils.conversations.lazy_enrichment import enrich_settled

        try:
            with late_words.applied(row):
                enrich_settled(row['uid'], row['conversation_id'], row['language'])
        except processing_hold.ProcessingDeferred as error:
            process_context = {'defer_reason': error.reason, 'defer_until': error.available_at}
        except InvalidArgument as error:
            if not _is_document_size_limit(error):
                raise
            held_reason = HELD_DOCUMENT_SIZE_LIMIT
    else:

        lane_token = summary_delivery.LANE_CONTEXT.set(
            row.get('summary_lane')
            or (
                'backfill' if (row.get('dispatch') or {}).get('queue') == 'sync-backfill' else summary_delivery.lane({})
            )
        )
        process_context = (
            {'owner': owner, 'lease_until': row['lease_until']}
            if (summary_policy and not row.get('summary_seen')) or row.get('sync_hold')
            else None
        )
        if process_context is not None:
            if row.get('deferred_reason') == 'open_live_target':
                process_context['deferred_since'] = row.get('deferred_since')
            process_context.update(
                sync_hold=bool(row.get('sync_hold')),
                merge_hold=bool(row.get('merge_hold')),
                sync_hold_requested=bool(row.get('sync_hold_requested')),
                first_pending_at=row['first_pending_at'],
            )
        process_token = summary_delivery.PROCESS_CONTEXT.set(process_context)
        accept_token = summary_delivery.ACCEPT_CONTEXT.set(row.get('first_pending_at'))
        context_token = summary_delivery.REPAIR_CONTEXT.set(row if row.get('summary_repair') else None)
        admitted_token = ADMITTED_OWNER.set(row['uid'] if preserves_admitted(row) else None)
        batch_token = batch_rollout.SUMMARY_SOURCE.set(batch_rollout.summary_source(row))
        cohort_token = batch_rollout.SUMMARY_COHORT.set(batch_rollout.summary_cohort(row))
        attempt = None
        try:
            beating = _heartbeat(document_id, task_token, owner, process_context) if process_context else nullcontext()
            with beating, late_words.applied(row), tail_refresh.track(tail_refresh.charged_at(row)) as attempt:
                output = process(row['uid'], row['conversation_id'], row['language'])
                if summary_policy:
                    summary_seen = output is not None and summary_delivery.present(
                        summary_delivery.field(output, 'structured')
                    )
                    discarded = (output is not None and summary_delivery.field(output, 'discarded', False)) or (
                        preserves_admitted(row) and bool(process_context and process_context.get('discarded'))
                    )
                    blocked = bool(process_context and process_context.get('blocked_reason'))
                    custody = bool(
                        process_context and (process_context.get('redirect_to') or process_context.get('defer_reason'))
                    )
                    settled = discarded or bool(
                        process_context
                        and (process_context.get('hold_skipped') or process_context.get('completed_go_revision'))
                    )
                    if output is None and preserves_admitted(row) and not settled and not blocked and not custody:
                        raise FirstSummaryCallbackPending('first-summary callback has no output yet')
                    if output is not None and not summary_seen and not settled and not blocked:
                        raise summary_delivery.SummaryOutputUnavailable('first-summary output is empty')
        except processing_hold.ProcessingDeferred as error:
            process_context = {'defer_reason': error.reason, 'defer_until': error.available_at}
        except summary_delivery.SummaryRepairSuperseded as error:
            output = None
            superseded = True
            retry_revision = error.retry_revision
        except InvalidArgument as error:
            if not _is_document_size_limit(error):
                raise
            held_reason = HELD_DOCUMENT_SIZE_LIMIT
        except TranscriptUnreadable:
            # Permanent classification (SCA-4178): the stored bytes cannot decrypt, so
            # no retry of this delivery can produce a summary. The held block below
            # parks the obligation dormant with its counted reason and leaves the
            # conversation's ciphertext untouched.
            held_reason = TRANSCRIPT_UNREADABLE_REASON
        except summary_delivery.SummaryOutputUnavailable:
            # An already-enriched row (no ``PROCESS_CONTEXT``) has no delivery failure to
            # record: settle the empty reprocess like a completed one instead of failing
            # the request and retrying it forever.
            if process_context:
                # The deferral clock starts when the callback returned empty, not when this
                # delivery was claimed: a slow callback must not eat its own backoff.
                empty_at = current + max(0.0, time.time() - started)
                empty_outcome = record_empty_failure(
                    get_firestore_client(),
                    COLLECTION,
                    document_id,
                    owner,
                    task_token,
                    expected_version=row.get('version'),
                )
                if empty_outcome is EmptyFailureOutcome.STALE:
                    return 'stale'
                if empty_outcome is EmptyFailureOutcome.SUPERSEDED:
                    # New content landed while this attempt ran: no strike, and the
                    # newer version is due now.
                    logger.info('event=sync_reprocess outcome=deferred reason=%s', EMPTY_OUTPUT_DEFER_REASON)
                    process_context.update(defer_reason=EMPTY_OUTPUT_DEFER_REASON, defer_until=empty_at)
                elif empty_outcome is EmptyFailureOutcome.RETRY:
                    # The strike is recorded and the debt stays armed. Re-arm the row
                    # for its bounded retry (the third strike blocks it) instead of
                    # letting the exception escape the request as a 500.
                    logger.info('event=sync_reprocess outcome=deferred reason=%s', EMPTY_OUTPUT_DEFER_REASON)
                    process_context.update(
                        defer_reason=EMPTY_OUTPUT_DEFER_REASON, defer_until=empty_at + LIVE_DEFER_SECONDS
                    )
                elif empty_outcome is EmptyFailureOutcome.UNAVAILABLE:
                    # The strike write could not land, so nothing was recorded. Re-arm
                    # the row for a bounded retry instead of failing the request.
                    logger.warning('event=sync_reprocess outcome=deferred reason=%s', EMPTY_OUTPUT_DEFER_REASON)
                    process_context.update(
                        defer_reason=EMPTY_OUTPUT_DEFER_REASON, defer_until=empty_at + LIVE_DEFER_SECONDS
                    )
                elif empty_outcome is EmptyFailureOutcome.OWNER_MISMATCH:
                    process_context.update(
                        defer_reason='summary_owner_changed', defer_until=empty_at + LIVE_DEFER_SECONDS
                    )
                else:
                    record_delivery('summary', 'failed')
                    empty_blocked = True
        except Exception as error:
            if process_context and isinstance(row.get('first_week_summary'), dict):
                try:
                    record_first_week_attempt_failure(
                        get_firestore_client(),
                        COLLECTION,
                        document_id,
                        owner,
                        task_token,
                        expected_version=row.get('version'),
                    )
                except Exception:
                    logger.exception('event=first_week_attempt_receipt outcome=unavailable')
            if not attempt or attempt.writing or not _dependency_error(error):
                raise
            process_context = {'defer_reason': tail_refresh.WARMING, 'defer_until': attempt.retry_at}
        finally:
            batch_rollout.SUMMARY_COHORT.reset(cohort_token)
            batch_rollout.SUMMARY_SOURCE.reset(batch_token)
            ADMITTED_OWNER.reset(admitted_token)
            summary_delivery.REPAIR_CONTEXT.reset(context_token)
            summary_delivery.LANE_CONTEXT.reset(lane_token)
            summary_delivery.ACCEPT_CONTEXT.reset(accept_token)
            summary_delivery.PROCESS_CONTEXT.reset(process_token)

    if empty_blocked:
        return 'blocked'

    if held_reason is not None:
        # No retry of the same write can ever land, so the obligation is held
        # dormant with its reason instead of re-woken on every sweep. The
        # conversation is not touched: the content stays, only the enrichment
        # debt is parked until something shrinks the row.

        def hold(old: Row | None) -> tuple[Row | None, None]:
            if old is None or old.get('owner') != owner or old.get('task_token') != task_token:
                return old, None
            parked = dict(old)
            parked.update(
                dormant=True, due_at=None, lease_until=0, owner=None, held_reason=held_reason, held_at=current
            )
            return parked, None

        _mutate(document_id, hold)
        from utils.observability.fallback import record_fallback

        record_fallback(
            component='sync_dispatch',
            from_mode='enrichment_outbox',
            to_mode='held',
            reason=held_reason,
            outcome='exhausted',
            log=logger,
        )
        logger.warning('event=sync_reprocess outcome=held reason=%s', held_reason)
        return 'held'

    if process_context and process_context.get('redirect_to'):
        from utils.enrichment.custody import transfer_redirect

        try:
            pending = transfer_redirect(document_id, task_token, owner, process_context['redirect_to'], now=current)
        except processing_hold.ProcessingDeferred as error:
            process_context = {'defer_reason': error.reason, 'defer_until': error.available_at}
        else:
            if pending is not None:
                _enqueue(pending)  # Transactional custody survives a lost enqueue acknowledgement.
            return 'redirected'

    if process_context and process_context.get('defer_reason'):

        def defer(old: Row | None) -> tuple[Row | None, Row | None]:
            if old is None or old.get('owner') != owner or old.get('task_token') != task_token:
                return old, None
            if process_context['defer_reason'] == FINALIZATION_OWNER_REFUSAL:
                return park_for_ownership(old, current), None
            reason = process_context['defer_reason']
            if reason == age_gate.UNCLOSABLE:
                if old.get('version') == row.get('version'):
                    return age_gate.park_row(old, now=current), None
                reason = 'open_live_target'  # Speech landed during the callback; keep it armed.
            pending = dict(old)
            since = custody_deferred_since(old, reason, current)
            due = custody_defer_until(process_context, since, current)
            if reason == tail_refresh.WARMING:
                due = tail_refresh.settle_warming(old, pending, tail_refresh.charged_at(row), due)
            pending.update(
                deferred_reason=reason,
                deferred_since=since,
                due_at=due,
                task_due_at=due,
                task_token=uuid.uuid4().hex,
                lease_until=0,
                owner=None,
                wake_check_after=current + LIVE_DEFER_SECONDS,
            )
            # Scheduling is deferred; the original admitted deadline is not.
            return pending, pending

        try:
            pending = _mutate(document_id, defer, guard_deletion=True)
        except ConversationEffectFenced:
            return 'superseded'
        if pending is not None:
            if process_context['defer_reason'] == tail_refresh.WARMING:
                tail_refresh.record_warming(pending, tail_refresh.charged_at(row))
            _enqueue(pending)
        return 'deferred'

    def finish(old: Row | None) -> tuple[Row | None, Row | None]:
        if old is None or old.get('owner') != owner:
            return old, None
        old = {key: value for key, value in old.items() if key != 'deferred_since'}  # A completed callback ends it.
        if (
            process_context is not None
            and summary_policy
            and summary_seen
            and isinstance(old.get('first_week_summary'), dict)
        ):
            attempts = old.get('first_week_attempts')
            attempts = attempts if type(attempts) is int and attempts > 0 else 0
            old.update(first_week_attempts=attempts + 1, first_week_last_class='summarized')

        if superseded and retry_revision is not None:
            # An append may precede the repair claim without another outbox
            # mark/version bump. Keep that obligation and refresh its fence.
            pending = dict(old)
            pending.update(
                summary_repair=True,
                summary_expected_revision=retry_revision,
                lease_until=0,
                task_token=uuid.uuid4().hex,
                task_due_at=min(current, pending['due_at']),
                due_at=min(current, pending['due_at']),
            )
            return pending, pending

        if old['version'] == row['version']:
            if summary_policy and summary_seen:
                return {**old, **summary_receipt_fields(old, current)}, None
            return tail_refresh.retire(old, current), None
        pending = dict(old)
        if summary_seen and summary_policy:
            pending['summary_seen'] = True
            pending['first_pending_at'] = current
            pending['summary_repair'] = False
            pending['summary_expected_revision'] = None
            if not tail_refresh.pending(pending):
                pending['due_at'] = max(current, pending['first_pending_at']) + settle_seconds()
        pending.update(
            lease_until=0,
            task_token=uuid.uuid4().hex,
            task_due_at=pending['due_at'],
        )
        return pending, pending

    pending = _mutate(document_id, finish)
    if pending is not None:
        _enqueue(pending)
    return 'superseded' if superseded else 'processed'


def skip_ancient_fresh(row: Row, *, now: float) -> bool:
    queue = enrichment_config.fresh_queue()
    dispatch = row.get('dispatch')
    return bool(
        queue
        and isinstance(dispatch, dict)
        and dispatch.get('queue') == queue
        and skip_ancient(row, 'enrichment-fresh', now=now)
    )


def sweep(
    *,
    now: float | None = None,
    limit: int = 100,
    discard: Callable[[str], bool] | None = None,
    client: Any = None,
    wake: Callable[[Row], None] | None = None,
    cursor: bool = True,
    settle_parked: Callable[[firestore.DocumentSnapshot, Row, float], str | None] | None = None,
) -> dict[str, int]:
    """Re-wake due obligations; ``discard`` retires privacy-fenced rows instead (contract (b) invariant 6).

    ``client``/``wake`` bind the pass to an injected store and task creator (the outbox conformance suite);
    an injected creator stands in for the queue binding and the named-task probe. ``cursor=False`` (the
    optional oldest-first scan) scans from the oldest due row instead of resuming the shared
    ``sync_reprocess_scan`` checkpoint. An expired lease is fenced and re-woken under a new token, and
    ``wake_check_after`` throttles a row only once its wake was created.
    """
    from utils.enrichment import scan as enrichment_scan

    current = time.time() if now is None else now
    counts = {'repaired': 0, 'error': 0}
    if discard is not None:
        counts['discarded'] = 0
        counts['expired'] = 0
    if not owns_runtime():
        return counts

    limit = max(1, min(100, limit))
    bound = client
    client = bound or get_firestore_client()

    def mutate(document_id: str, operation):
        return _cas(bound, document_id, operation) if bound is not None else _mutate(document_id, operation)

    enqueue = wake or _enqueue
    injected = wake is not None
    # One range/order field uses the automatic single-field index.
    previous, start = enrichment_scan.begin(client, COLLECTION) if cursor else (None, None)
    rollback = not processing_hold.enabled() or not processing_hold.merge_before_processing_enabled()
    query = (
        client.collection(COLLECTION)
        .where('due_at', '<=', current + processing_hold.MAX_HOLD_SECONDS if rollback else current)
        .order_by('due_at')
        .order_by('__name__')
        .limit(limit)
    )
    exhausted = False

    def due_snapshots():
        nonlocal exhausted
        page_query = query.start_after(start) if start else query
        # Pending valid wakes at the front must not hide missing wakes behind
        # them. Bound both scanning and external task probes independently.
        for _ in range(10):
            page = list(page_query.stream())
            yield from page
            if len(page) < limit:
                exhausted = True
                return
            page_query = query.start_after(page[-1])

    checked = 0
    check_started = monotonic()
    last = None
    for snapshot in due_snapshots():
        if monotonic() - check_started >= 10:
            break
        last = snapshot
        recent: bool | None = None
        candidate = getattr(snapshot, 'to_dict', lambda: {})() or {}
        release_hint: bool | None = None

        def released(old: Row | None) -> tuple[Row | None, bool]:
            if not old or not ownership_parked(old) or old.get('due_at') != candidate.get('due_at'):
                return old, False
            is_released = (
                release_hint if release_hint is not None and old == candidate else _ownership_released(old, client)
            )
            if not is_released:
                return park_for_ownership(old, current), False
            return {
                **old,
                'dormant': False,
                'finalization_owner_parked': False,
                'deferred_reason': None,
                'due_at': current,
                'task_due_at': current,
                'task_token': uuid.uuid4().hex,
                'wake_check_after': 0,
            }, True

        def repair(old: Row) -> tuple[Row, tuple[str, Row | None]]:
            nonlocal recent
            if skip_ancient_fresh(old, now=current):
                return old, ('skipped', None)
            row = dict(old)
            promoted = False
            # A valid old wake can wait hours behind historical enrichment.
            # Promote only idle pending first summaries, retaining the handler/auth
            # identity. Rotate the token in this CAS so old deliveries are stale.
            # Effects and completed-summary backfill keep their binding and custody.
            fresh_queue = enrichment_config.fresh_queue()
            reserved_queue = enrichment_config.first_week_queue() or fresh_queue
            if (
                not injected
                and reserved_queue
                and enrichment_config.route() == 'enrichment_queue'
                and first_summary_pending(row)
                and not row.get('fresh_demoted')
                and valid_dispatch_binding(row.get('dispatch'))
                and row['dispatch']['queue'] == enrichment_config.primary_queue()
            ):
                if recent is None:
                    recent = _recent_conversation(row['uid'], row['conversation_id'], current)
                desired = dispatch_binding(recent=recent, first_week=first_week_open(row, now=current))
                previous = row['dispatch']
                if (
                    desired is not None
                    and previous['queue'] == enrichment_config.primary_queue()
                    and desired['queue'] != previous['queue']
                    and all(desired[field] == previous[field] for field in ('handler', 'audience', 'invoker_sa'))
                ):
                    row.update(
                        dispatch=desired,
                        task_token=uuid.uuid4().hex,
                        task_due_at=current,
                        wake_check_after=0,
                    )
                    promoted = True
            release_hold = (
                not processing_hold.enabled_for(row)
                and row.get('sync_hold')
                and (row['due_at'] > current or row.get('task_due_at', 0) > current)
            )
            if row['due_at'] > current and not release_hold:
                return old, ('skipped', None)
            if release_hold:
                # Rotate the scheduled task name: its existing future delivery
                # must not prevent an immediate rollback wake.
                row.update(due_at=current, task_due_at=current, task_token=uuid.uuid4().hex, wake_check_after=0)
            # A lease that ran out is new information, so the wake-check throttle does not apply to it.
            expired = bool(row.get('owner')) and row.get('lease_until', 0) > 0
            if not expired and row.get('wake_check_after', 0) > current:
                return old, ('skipped', None)
            if not injected and not valid_effects_binding(row):
                binding = dispatch_binding(
                    backfill=row.get('summary_lane') == 'backfill' and not first_summary_pending(row),
                    effects_only=bool(row.get('effects_only')),
                    recent=(
                        first_summary_pending(row) and _recent_conversation(row['uid'], row['conversation_id'], current)
                    ),
                    first_week=first_week_open(row, now=current),
                )
                if binding is None:
                    return old, ('unbound', None)
                # Claim and fence the repaired binding in the same CAS. Any old
                # task delivery becomes stale; valid backfill bindings stay put.
                row.update(dispatch=binding, task_token=uuid.uuid4().hex, task_due_at=current)
            if skip_ancient_fresh(row, now=current):
                return old, ('skipped', None)
            if expired:
                # Fence the old holder (invariant 1) and retire its delivery: its task already ran.
                row.update(owner=None, lease_until=0, task_token=uuid.uuid4().hex, task_due_at=current)
                if row.pop('summary_seen_by', None):
                    row['summary_seen'] = True

            row['wake_check_after'] = current + WAKE_CHECK_SECONDS
            if not expired and not injected and not promoted and first_summary_pending(row):
                # Probe outside CAS, then recheck the exact name under CAS below.
                return row, ('check', row)
            if row['task_due_at'] + REPAIR_SECONDS <= current:
                row.update(task_token=uuid.uuid4().hex, task_due_at=current)
            return row, ('expired' if expired else 'ready', row)

        def prepare_repair(old: Row | None) -> tuple[Row | None, tuple[str, Row | None]]:
            if old is None or (old.get('lease_until') or 0) > current:
                return old, ('skipped', None)
            if not injected and age_gate.parked(old):
                if age_gate.needs_park_repair(old):
                    return age_gate.park_row(old, now=current), ('parked', None)
                return old, ('skipped', None)
            if ownership_parked(candidate):
                old, released_now = released(old)
                if not released_now:
                    return old, ('skipped', None)
            if old is None or old.get('dormant'):
                return old, ('skipped', None)
            if not injected:
                expired = age_gate.expiration_patch(old, client, now=current)
                if expired:
                    return expired, ('parked', None)
            if skip_ancient_fresh(candidate, now=current):
                return old, ('skipped', None)
            return repair(old)

        def unthrottle(token: str, checked_after: float) -> Callable[[Row | None], tuple[Row | None, None]]:
            def update(old: Row | None) -> tuple[Row | None, None]:
                if old is None or old.get('task_token') != token or old.get('wake_check_after') != checked_after:
                    return old, None
                return {**old, 'wake_check_after': 0}, None

            return update

        try:
            settlement = None
            if (
                settle_parked is not None
                and ownership_parked(candidate)
                and candidate['due_at'] <= current
                and candidate.get('sync_hold')
                and not candidate.get('effects_only')
                and not candidate.get('summary_repair')
            ):
                sources: list[Row | None] = []
                release_hint = _ownership_released(candidate, client, first_source=sources)
                if release_hint and sources and sources[0]:
                    settlement = settle_parked(snapshot, sources[0], current)
                if settlement in ('settled', 'discarded', 'stale'):
                    if settlement != 'stale':
                        counts[settlement] = counts.get(settlement, 0) + 1
                    continue
            # Privacy/deletion owns retirement, even when an ancient row would otherwise be held.
            if settlement is None and discard is not None and discard(snapshot.id):
                counts['discarded'] += 1
                continue
            # The existing selector can look ahead during rollback. Never probe early.
            if ownership_parked(candidate) and candidate['due_at'] > current:
                continue
            # The parked row was read by this scan. Its update time can fence
            # the release without fetching the same outbox row again.
            if ownership_parked(candidate) and isinstance(snapshot, firestore.DocumentSnapshot):
                status, row = _cas(client, snapshot.id, prepare_repair, scanned=snapshot)
            else:
                status, row = mutate(snapshot.id, prepare_repair)
            if status == 'parked':
                age_gate.record_parked(candidate)
            if status == 'expired' and 'expired' in counts:
                counts['expired'] += 1
            if status == 'check' and row is not None:
                checked += 1
                if _wake_exists(row):
                    if checked >= limit:
                        break
                    continue
                checked_name = _task_name(row)

                def replace(old: Row | None) -> tuple[Row | None, Row | None]:
                    if (
                        old is None
                        or old.get('dormant')
                        or old.get('lease_until', 0) > current
                        or _task_name(old) != checked_name
                    ):
                        return old, None
                    replacement = dict(old)
                    # Absence includes an exhausted/deleted task's name tombstone.
                    replacement.update(task_token=uuid.uuid4().hex, task_due_at=current)
                    replacement.pop('wake_generation', None)
                    return replacement, replacement

                row = mutate(snapshot.id, replace)
            if status == 'unbound':
                UNBOUND.labels(action='repair').inc()
            if row is not None:
                try:
                    enqueue(row)
                except Exception:
                    # The wake was not created: let the next pass retry instead of hiding the row for
                    # WAKE_CHECK_SECONDS. Best effort; a lost reset only delays the retry to that bound.
                    try:
                        mutate(snapshot.id, unthrottle(row['task_token'], row['wake_check_after']))
                    except Exception:
                        pass
                    raise
                counts['repaired'] += 1
        except Exception as error:
            counts['error'] += 1
            logger.error('event=sync_reprocess action=repair outcome=error exception_type=%s', type(error).__name__)
        if checked >= limit:
            break
    if cursor:
        enrichment_scan.finish(previous, last, exhausted)
    enrichment_scan.observe(client, current)
    return counts


def due_rows(*, now: float, limit: int, client: Any = None) -> list[tuple[str, Row]]:
    """Pull mode: up to ``limit`` due, unleased, awake rows as ``(document_id, row)`` (single-field index).

    Pages with a document-snapshot cursor (``start_after``) so a full page of
    leased or dormant rows cannot hide later runnable rows. The cursor is advanced
    unconditionally — a client whose query lacks ``start_after`` would otherwise
    re-read the same first page forever. Reads are bounded per call: at most 10
    pages of 100 documents (sweep's monotonic page bound), so a pull over a large
    leased/dormant backlog performs a bounded number of reads and may return fewer
    than ``limit`` rows when the source or the page budget is exhausted.
    """
    if limit <= 0:
        return []
    base_query = (client or get_firestore_client()).collection(COLLECTION).where('due_at', '<=', now).order_by('due_at')
    rows: list[tuple[str, Row]] = []
    page_size = 100
    cursor = None
    for _ in range(10):  # sweep's monotonic page bound
        q = base_query.limit(page_size)
        if cursor is not None:
            q = q.start_after(cursor)
        snapshots = list(q.stream())
        if not snapshots:
            break
        for snapshot in snapshots:
            row = snapshot.to_dict() or {}
            if not row.get('dormant') and row.get('lease_until', 0) <= now and row.get('task_token'):
                rows.append((snapshot.id, row))
                if len(rows) >= limit:
                    break
        cursor = snapshots[-1]
        if len(snapshots) < page_size:
            break
    return rows


def mark_effects(uid: str, conversation_id: str, language: str, *, immediate: bool = False) -> None:
    """Blind-write lazy debt: no extra Firestore read on visible completion.

    Increment preserves concurrent dirtying; merge preserves an active worker's
    lease. The existing CAS completion sees that increment and retains the debt.
    Token changes fence older deliveries; all effects read the settled row.
    """
    if not owns_runtime():
        raise RuntimeError('lazy enrichment requires production or a Firestore emulator')
    current = time.time()
    # Preserve the daytime merge window as far as the hard completion ceiling
    # permits; open/explicit demand still bypasses this closed-surface wait.
    quiet_seconds = 3540
    document_id = key(uid, conversation_id + '\0effects')
    late = summary_delivery.late_rebuild(conversation_id)
    row = dict(
        document_id=document_id,
        uid=uid,
        conversation_id=conversation_id,
        language=language,
        effects_only=True,
        summary_lane=summary_delivery.lane({}),
        **age_gate.reopened_fields(current),
        dormant=False,
        immediate=immediate,
        task_token=uuid.uuid4().hex,
        due_at=current + quiet_seconds,
        task_due_at=current + quiet_seconds,
        dispatch=_effects_binding(),
        go_late=(
            {'tasks': 'keep' if late['keep_tasks'] else 'new', 'quiet': late['quiet'], 'version': None}
            if late
            else None
        ),
    )
    get_firestore_client().collection(COLLECTION).document(document_id).set(
        {**row, 'version': firestore.Increment(1)}, merge=True
    )
    if valid_effects_binding(row):
        _enqueue(row)
    else:
        # Match the sync outbox's unbound-host contract: visible work survives,
        # and the configured sweep CAS-rebinds the durable obligation later.
        UNBOUND.labels(action='mark').inc()


def _effects_binding() -> dict[str, str]:
    binding = dispatch_binding(backfill=summary_delivery.lane({}) == 'backfill', effects_only=True)
    if binding is not None:
        return binding
    # Listen/pusher already have the durable finalization queue, identity and
    # worker. Reuse that protected handler for the same sync outbox protocol.
    from utils.cloud_tasks import listen_finalization_binding

    return listen_finalization_binding()
