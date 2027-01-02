"""Firestore outbox and lease state for durable conversation finalization.

Cloud Tasks is deliberately only a wake-up mechanism.  The durable source of
truth is one Firestore job per ``(uid, conversation_id, finalization_revision)``.
No transcript, credential, request header, or raw exception is stored here.
"""

from __future__ import annotations

import logging
import math
import os
import socket
from hashlib import sha256
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal, Mapping, NotRequired, TypedDict
from uuid import uuid4

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from config.capture_retention import RETAINED_AT
from config.record_seal_owner import go_unsealed
from config import listen_reconnect, server_batch
from config.home import home_transcription_deadline_seconds
from config.firestore_read_levers import lever_enabled
from config.account_cutover import cutover_enforcement_enabled
from config.listen_quiet_finalization import enabled as quiet_finalization_enabled
from config.occasion_conversations import LIFECYCLE_V2_MODE_ENV
from config.policy.kill_switches import kill_switch
from config.refactor_modes import cohort_configured
from database import conversations as conversations_db
from database.go_conversation_purge import GO_SESSION_BINDING
from utils.batch_pipeline import empty_transcription
from utils.sync import capture_end
from utils.conversations.fragment_visibility import is_relevance_discarded, is_user_curated
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database import account_cutover as account_cutover_db
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason
from database.read_boundary import MalformedDocError
from database.conversation_finalization_values import parse_timestamp, uid_from_conversation_path
from database.conversation_revisions import firestore_revision_datetime
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.conversation_terminal_effects import (
    begin_terminal_transaction_attempt,
    refresh_terminal_visibility_after_commit,
    terminal_title_drop_after_commit,
)
from database import recording_sessions as recording_sessions_db
from database.account_deletion_policy import account_deletion_blocks_access, normalize_account_deletion_status
from database.quiet_check_retirement import stop_quiet_check_for_conversation, stop_quiet_checks_for_job
from database._client import document_id_from_seed, get_firestore_client
from database.conversation_terminal_title import (
    dead_letter_conversation_updates,
    publish_terminal_title_drops,
    prepare_calendar_probe,
    recover_deferred_processing_failure_txn,
    kept_row_terminal_update,
    user_time_zone,
)
from database.firestore_transaction_retry import run_with_transaction_contention_retry, transaction_with_safe_rollback
from database import transcript_pointer
from database.firestore_index_registry import (
    FINALIZATION_OLDEST_NONTERMINAL_QUERY,
    FINALIZATION_DEAD_LETTER_STOCK_QUERY,
    FINALIZATION_OLDEST_DEAD_LETTER_QUERY,
    FINALIZATION_BYOK_ABANDONED_WINDOW_QUERY,
    FINALIZATION_BYOK_RECLAIM_QUERY,
    FINALIZATION_BYOK_ABANDONMENT_QUERY,
    FINALIZATION_STALE_IN_PROGRESS_QUERY,
    MEETING_RECEIPTS_DUE_QUERY,
)
from database.people_stats_cache import invalidate_people_stats_cache
from database.legal_holds import assert_legal_hold_inactive_transaction
from models.client_processing import PROJECTION_FAMILY_FIELDS
from database.conversation_idle_policy import deferred_reacquirable, idle_open_available, idle_open_claim_at
from utils.conversations import recording_state
from models.finalization_owner import REFUSAL as FINALIZATION_OWNER_REFUSAL, python_owns_finalization
from models.conversation_continuity import continuation_timeout
from config.finalization_notes import admit_v2_notes
from utils.conversations.backfill_stats import same_timestamp_revision
from utils.account_cutover.fence import background_job_should_skip_account
from utils.conversations.terminal_relevance import stamp_terminal_decision
from database.server_batch_capture_handoff import capture_allowed, manual_stop_patch, sealed_native_registration
from utils.conversations import terminal_settled
from utils.conversations.v3.finish_stamp import FINISH_STAMP_FIELD, finalization_finish_stamp
from utils.conversations.processing_trigger import (
    PROCESSING_MODES,
    ProcessingTrigger,
    is_recovery_trigger,
    trigger_for_finalization_job,
)
from utils.conversations.lifecycle_clocks import recovery_clock
from utils.conversations.recovery import (
    TERMINAL_NO_DERIVED_EFFECTS_FIELD,
    native_preview_capture_authorized,
    raw_transcript_bytes,
    recovery_audio_file_ids,
    sealed_native_capture_owes_transcript,
    structured_has_protected_content,
)

from utils.observability.queue_flow import record_queue_rows
from utils.observability.queue_flow_transaction import stage_queue_rows, track_queue_transaction
from database.conversation_finalization_schema import FINALIZATION_HISTORY_TTL, FINALIZATION_JOBS_COLLECTION
from database.conversation_finalization_schema import LIVE_ARCHIVE_UNCOMMITTED
from database import native_finish_transcript

CONVERSATIONS_COLLECTION = 'conversations'
# This projection starts at the first release that writes terminal outcomes.
# It intentionally does not backfill historical jobs: terminal writes for rows
# without this generation remain durable on the job itself but cannot move the
# new denominator.  Reading this fixed shard set is safe on every replica.
FINALIZATION_PROJECTION_COLLECTION = 'conversation_finalization_projection_shards'
FINALIZATION_PROJECTION_GENERATION = 'terminal-outcomes-v1'
FINALIZATION_PROJECTION_SHARD_COUNT = 16

FinalizationJobStatus = Literal['queued', 'leased', 'completed', 'dead_letter', 'blocked_byok']
TERMINAL_JOB_STATUSES = frozenset({'completed', 'dead_letter'})
DEFAULT_LEASE_SECONDS = 1500
DEFAULT_RECONCILE_STALE_SECONDS = 300
BATCH_PRIVACY_BLOCKED = 'batch_privacy_blocked'
LIVE_ARCHIVE_RECHECK_INTERVAL = timedelta(seconds=10)
LIVE_ARCHIVE_FAST_RECHECK_WINDOW = timedelta(minutes=10)
LIVE_ARCHIVE_SLOW_RECHECK_INTERVAL = timedelta(minutes=1)
LIVE_ARCHIVE_WAIT_LIMIT = timedelta(minutes=15)


OWNERSHIP_RECHECK_INTERVAL = timedelta(hours=1)
# Bound transport failures separately from accepted worker claims. Holding the
# job leaves its latest task valid; transport failure is not processing failure.
MAX_UNCLAIMED_REPLAY_DISPATCHES = 5
SYNC_REVISION_QUIET_SECONDS = 30
SYNC_REVISION_MAX_REDISPATCHES = 3
SYNC_REVISION_MAX_WAIT_SECONDS = 600
# Conservative: the synchronous legacy route admits processing with no durable
# job, and its request thread is not killed by the HTTP timeout, so the orphan
# window must exceed any plausible live synchronous process_conversation run.
DEFAULT_ORPHAN_RECONCILE_STALE_SECONDS = 900
# Prompt reclaim restores reconnect waiting; abandonment bounds that waiting
# by the last live activity, never by recovery bookkeeping activity.
DEFAULT_BYOK_ABANDONED_AFTER_SECONDS = 14 * 86_400
# One delayed second life for an attempt-budget-exhausted job: past the whole
# observed sync-lane recovery window and one lease cycle, under an hour.
DEFAULT_BUDGET_REQUEUE_DELAY_SECONDS = 2700
BYOK_ABANDONED_FAILURE_CODE = 'byok_session_abandoned'
MEETING_RECEIPT_SCHEMA_VERSION = 1
MEETING_RECEIPT_RECONCILE_AFTER = timedelta(minutes=10)


class FinalizationIntent(TypedDict):
    job_id: str | None
    status: str
    dispatch_generation: int | None
    requires_byok: bool
    fanout_key: str | None
    created: bool
    replay_dispatch_exhausted: NotRequired[bool]
    selfheal_pilot_id: NotRequired[str | None]


class FinalizationAdmission(TypedDict):
    """Pure lifecycle-service decision evaluated inside the outbox transaction."""

    accepted: bool
    terminal: bool
    reason: str
    fanout_key: str | None


class FinalizationFanoutClaim(TypedDict):
    """Ownership result for the durable external-integration fanout."""

    status: str
    fanout_key: str | None


class ByokAbandonment(TypedDict):
    """Terminal disposition of one stranded BYOK finalization job.

    ``status`` is ``abandoned`` only when this call committed the terminal;
    ``fenced`` means an expected ownership CAS loss and ``missing`` an absent
    row.  ``conversation_outcome`` separates the two very different real shapes:
    ``closed`` (the bound conversation was still ``processing`` and this call
    ended its lifecycle) from ``already_terminal`` / ``unbound`` / ``missing``
    (the conversation was finalized by the inline pusher lane, or moved on, and
    the job row was pure orphaned bookkeeping).
    """

    status: str
    conversation_outcome: str


class FinalizationClaim(TypedDict):
    """Result of a claim, including the per-claim ownership fence."""

    status: str
    lease_epoch: int | None
    attempt_count: int
    created_at: datetime | None
    notes_gateway_protocol: NotRequired[int]
    fanout_completed: NotRequired[bool]


def _candidate_queries_enabled() -> bool:
    key = os.getenv('HOSTNAME') or f"{os.getenv('K_REVISION', '')}:{socket.gethostname()}"
    return lever_enabled('finjob_candidate_queries', key)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def get_finalization_reconcile_stale_after() -> timedelta:
    """Return the bounded delay before a missed handoff becomes replayable."""
    try:
        seconds = int(os.getenv('LISTEN_FINALIZATION_RECONCILE_STALE_SECONDS', str(DEFAULT_RECONCILE_STALE_SECONDS)))
    except ValueError:
        seconds = DEFAULT_RECONCILE_STALE_SECONDS
    return timedelta(seconds=max(30, seconds))


def get_stale_processing_orphan_after() -> timedelta:
    """Return the bounded delay before a bare-`processing` row is a crash orphan.

    Bounds the authoritative, server-owned admission fence
    (``processing_admitted_at``), never caller-controlled ``created_at``. Distinct
    from the durable-job replay window (which a lease already bounds); this path
    owns no lease, so the value is clamped to a conservative floor (300s, longer
    than any plausible live synchronous ``process_conversation`` run) and a
    one-day ceiling so an operator misconfiguration cannot defer recovery for an
    unbounded period. Classified as a reliability recovery knob; deploy default
    is unset so the floor applies.
    """
    try:
        seconds = int(
            os.getenv('LISTEN_FINALIZATION_ORPHAN_STALE_SECONDS', str(DEFAULT_ORPHAN_RECONCILE_STALE_SECONDS))
        )
    except ValueError:
        seconds = DEFAULT_ORPHAN_RECONCILE_STALE_SECONDS
    return timedelta(seconds=min(86_400, max(300, seconds)))


def get_byok_abandoned_after() -> timedelta:
    """Return the bounded age after which a stranded BYOK job is abandoned.

    Bounds the server-owned last-activity instant on the job. Clamped to a
    one-day floor, so a live session that legitimately reconnects always wins,
    and a 90-day ceiling, so an operator misconfiguration cannot defer the
    disposition of an unownable row for an unbounded period. Classified as a
    reliability recovery knob; the deploy default is unset, so the built-in
    14-day default applies.
    """
    try:
        seconds = int(
            os.getenv('LISTEN_FINALIZATION_BYOK_ABANDONED_SECONDS', str(DEFAULT_BYOK_ABANDONED_AFTER_SECONDS))
        )
    except ValueError:
        seconds = DEFAULT_BYOK_ABANDONED_AFTER_SECONDS
    return timedelta(seconds=min(90 * 86_400, max(86_400, seconds)))


def get_finalization_budget_requeue_delay() -> timedelta:
    """Return the bounded park before a budget-requeued job becomes replayable.

    Clamped to a five-minute floor (the reconcile-stale window; a shorter park
    would be indistinguishable from an ordinary retry) and a four-hour ceiling,
    so an operator misconfiguration cannot defer a dying job's terminal for an
    unbounded period. Classified as a reliability recovery knob; the deploy
    default is unset, so the 45-minute built-in applies.
    """
    try:
        seconds = int(
            os.getenv('LISTEN_FINALIZATION_BUDGET_REQUEUE_DELAY_SECONDS', str(DEFAULT_BUDGET_REQUEUE_DELAY_SECONDS))
        )
    except ValueError:
        seconds = DEFAULT_BUDGET_REQUEUE_DELAY_SECONDS
    return timedelta(seconds=min(14_400, max(300, seconds)))


def _claim_result(
    status: str,
    lease_epoch: int | None = None,
    attempt_count: int = 0,
    created_at: datetime | None = None,
) -> FinalizationClaim:
    return {
        'status': status,
        'lease_epoch': lease_epoch,
        'attempt_count': attempt_count,
        'created_at': created_at,
    }


def _is_current_lease(job: dict[str, Any], dispatch_generation: int, lease_epoch: int) -> bool:
    return (
        python_owns_finalization(job)
        and job.get('status') == 'leased'
        and int(job.get('dispatch_generation') or 1) == dispatch_generation
        and int(job.get('lease_epoch') or 0) == lease_epoch
    )


def _client(firestore_client: Any = None) -> Any:
    return firestore_client if firestore_client is not None else get_firestore_client()


def _conversation_ref(client: Any, uid: str, conversation_id: str) -> Any:
    return client.collection('users').document(uid).collection(CONVERSATIONS_COLLECTION).document(conversation_id)


def _job_ref(client: Any, job_id: str) -> Any:
    return client.collection(FINALIZATION_JOBS_COLLECTION).document(job_id)


def _projection_shard(job_id: str) -> int:
    """Choose a stable aggregate shard without exposing job identity in metrics."""
    return int.from_bytes(sha256(job_id.encode('utf-8')).digest()[:4], 'big') % FINALIZATION_PROJECTION_SHARD_COUNT


def _projection_shard_id(generation: str, shard: int) -> str:
    return f'{generation}-{shard:02d}'


def _projection_ref_for_job(projection_collection: Any, job: Mapping[str, Any]) -> Any | None:
    generation = job.get('projection_generation')
    shard = job.get('projection_shard')
    if not isinstance(generation, str) or not isinstance(shard, int):
        return None
    if generation != FINALIZATION_PROJECTION_GENERATION or not 0 <= shard < FINALIZATION_PROJECTION_SHARD_COUNT:
        return None
    return projection_collection.document(_projection_shard_id(generation, shard))


def _record_projection_delta(
    transaction: Any, projection_collection: Any | None, job: Mapping[str, Any], **deltas: int
) -> None:
    """Atomically add state deltas for an admitted projection generation.

    A terminal replay returns before this helper, and Firestore retries rerun
    the transaction against a fresh snapshot. Therefore each committed state
    transition contributes exactly once without a per-job metrics side record.
    """
    if deltas.get('accepted'):
        stage_queue_rows(transaction, 'conversation_finalization', 'in')
        if deltas.get('blocked_byok'):
            stage_queue_rows(transaction, 'conversation_finalization', 'parked')
    elif deltas.get('completed') or deltas.get('dead_letter'):
        if job.get('status') != 'blocked_byok':
            stage_queue_rows(
                transaction,
                'conversation_finalization',
                'done',
                accepted_at=job.get('created_at'),
                disposition=(
                    'dead_letter' if deltas.get('dead_letter') else 'retired' if deltas.get('stale') else 'done'
                ),
            )
    elif deltas.get('blocked_byok') == -1:
        stage_queue_rows(transaction, 'conversation_finalization', 'released')
    elif deltas.get('blocked_byok') == 1:
        stage_queue_rows(transaction, 'conversation_finalization', 'parked')
    if projection_collection is None:
        return
    shard_ref = _projection_ref_for_job(projection_collection, job)
    if shard_ref is None:
        return
    fields: dict[str, Any] = {
        'generation': FINALIZATION_PROJECTION_GENERATION,
        'shard': int(job['projection_shard']),
    }
    fields.update({name: firestore.Increment(delta) for name, delta in deltas.items() if delta})
    if len(fields) == 2:
        return
    transaction.set(shard_ref, fields, merge=True)


def _job_id(uid: str, conversation_id: str, revision: int) -> str:
    return document_id_from_seed(f'listen-finalization:{uid}:{conversation_id}:{revision}')


# Status readers use the same durable identity as the job writer.
derive_job_id = _job_id


def _intent_from_job(job_id: str, data: dict[str, Any], *, created: bool = False) -> FinalizationIntent:
    intent: FinalizationIntent = {
        'job_id': job_id,
        'status': str(data.get('status') or 'queued'),
        'dispatch_generation': int(data.get('dispatch_generation') or 1),
        'requires_byok': bool(data.get('requires_byok')),
        'fanout_key': data.get('fanout_key') if isinstance(data.get('fanout_key'), str) else None,
        'created': created,
    }
    if data.get('selfheal_pilot_id'):
        intent['selfheal_pilot_id'] = data['selfheal_pilot_id']
    return intent


def _no_finalization_intent(status: str) -> FinalizationIntent:
    return {
        'job_id': None,
        'status': status,
        'dispatch_generation': None,
        'requires_byok': False,
        'fanout_key': None,
        'created': False,
    }


def _conversation_has_finalization_content(
    uid: str, conversation: Mapping[str, Any], conversation_ref: Any, transaction: Any
) -> bool:
    """Read current and pre-marker photo content within the admission transaction."""
    if conversations_db.raw_conversation_has_content(uid, dict(conversation)):
        return True
    # Pre-marker photo-only recordings keep their durable children admissible until legacy
    # rows have naturally finalized, without moving the read outside this
    # transaction's authoritative snapshot.
    return next(iter(conversation_ref.collection('photos').limit(1).stream(transaction=transaction)), None) is not None


SERVER_BATCH_ARCHIVE_UNREADY = 'server_batch_archive_unready'
CLOSED_BATCH_EMPTY = 'closed_batch_empty'


def closed_batch_recovery(row: Mapping[str, Any]) -> bool:
    # The native seal survives a listen crash before the separate close marker.
    return (
        RETAINED_AT not in row
        and server_batch.owned(row)
        and row.get('record_audio_closed') is True
        and row.get('recording') is True
        and row.get('private_cloud_sync_enabled') is True
        and row.get('data_protection_level', 'enhanced') in {'standard', 'enhanced'}
        and not any(
            row.get(key)
            for key in (
                'uses_custom_stt',
                'record_upload_sessions',
                'record_upload_failed',
                'record_audio_partial',
                'record_projection_revision',
                'sync_merged_into',
            )
        )
    )


def recovery_admission_refusal(
    uid: str,
    conversation: Mapping[str, Any],
    recovery_cutoff: datetime | None,
    *,
    allow_pilot_clock_fallback: bool = False,
) -> str | None:
    """Return the bounded SERVER_RECOVERY refusal for sweep logs and the authoritative outbox transaction.

    Any finalization_job_id, even dead-lettered, requires manual review. A deterministic
    (uid, conversation_id, revision) cannot safely re-admit a terminal generation.
    """
    if not python_owns_finalization(conversation):
        return FINALIZATION_OWNER_REFUSAL
    if RETAINED_AT in conversation:
        return 'retained_without_transcription'
    if recovery_cutoff is None:
        return 'no_cutoff'
    status = getattr(conversation.get('status'), 'value', conversation.get('status'))
    if status != 'in_progress':
        return 'status'
    if conversation.get('deleted') or conversation.get('discarded'):
        return 'tombstoned'
    if conversation.get('deferred'):
        return 'deferred'
    if conversation.get('is_locked'):
        return 'locked'
    processing_state = getattr(conversation.get('processing_state'), 'value', conversation.get('processing_state'))
    if processing_state == 'local_pending':
        return 'local_pending'
    closed_batch = closed_batch_recovery(conversation)
    if conversation.get(TERMINAL_NO_DERIVED_EFFECTS_FIELD) and not closed_batch:
        return 'terminal_no_derived'
    source = getattr(conversation.get('source'), 'value', conversation.get('source'))
    # Only a quiet check stamps the timeout, so older desktop rows stay out of the self-heal sweeps.
    quiet_desktop = source == 'desktop' and conversation.get('listen_quiet_timeout_seconds') is not None
    if source != 'omi' and not (
        (source == 'phone' and (closed_batch or quiet_finalization_enabled()))
        or (quiet_desktop and quiet_finalization_enabled())
    ):
        return 'source'
    if structured_has_protected_content(conversation.get('structured'), conversation.get('user_title')) and not (
        (closed_batch and server_batch.has_audio(conversation))
        or (not closed_batch and listen_reconnect.end_due(conversation, recovery_cutoff))
    ):
        # A drained explicit capture end still owes normal processing when the
        # user edited its title during the grace. This is not orphan inference.
        return 'protected_content'
    if conversation.get('finalization_job_id'):
        return 'has_job'
    finished_at = recovery_clock(uid, conversation, allow_pilot_fallback=allow_pilot_clock_fallback)
    if not isinstance(finished_at, datetime):
        return 'no_finished_at'
    cut = recovery_cutoff if recovery_cutoff.tzinfo else recovery_cutoff.replace(tzinfo=timezone.utc)
    if (finished_at if finished_at.tzinfo else finished_at.replace(tzinfo=timezone.utc)) > cut:
        return 'not_stale'
    if closed_batch and not server_batch.has_audio(conversation):
        # Only the quiet worker may delete, after proving the archive and raw
        # storage empty. Missing bounds or a received marker alone are ambiguous.
        if (
            server_batch.proven_empty({**conversation, 'server_batch_audio_closed': True})
            and not conversation.get('audio_files')
            and conversation.get('server_batch_audio_start') is None
            and conversation.get('server_batch_audio_end') is None
            and not conversations_db.raw_conversation_has_content(uid, dict(conversation))
        ):
            return CLOSED_BATCH_EMPTY
        return SERVER_BATCH_ARCHIVE_UNREADY
    if conversation.get('audio_files'):
        if (
            server_batch.owned(conversation)
            and not server_batch.has_audio(conversation)
            and not conversations_db.raw_conversation_has_content(uid, dict(conversation), log_decode_failure=False)
        ):
            # Audio file references alone cannot take the committed-audio path
            # and also preclude empty cleanup, even after a close without bounds.
            return SERVER_BATCH_ARCHIVE_UNREADY
    elif not conversations_db.raw_conversation_has_content(uid, dict(conversation)):
        return 'no_content'
    if recovery_audio_file_ids(conversation) is None:
        return 'oversized_audio_files'
    return None


def recording_session_lease_expiry(
    transaction: Any,
    recording_sessions_collection: Any | None,
    uid: str,
    conversation_id: str,
    conversation: Mapping[str, Any],
    now: datetime,
) -> datetime | None:
    """Read the live-session fence in the same transaction as recovery admission."""
    external_data = conversation.get('external_data') or {}
    if not isinstance(external_data, Mapping):
        return None
    recording_session_id = external_data.get('recording_session_id')
    if not isinstance(recording_session_id, str) or not recording_session_id or recording_sessions_collection is None:
        return None
    snapshot = recording_sessions_collection.document(recording_session_id).get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return None
    session = snapshot.to_dict() or {}
    if (
        session.get('uid') != uid
        or session.get('recording_session_id') != recording_session_id
        or session.get('conversation_id') != conversation_id
        or str(session.get('lifecycle_phase') or '') != 'in_progress'
    ):
        return None
    lease_expires_at = session.get('lease_expires_at')
    if not isinstance(lease_expires_at, datetime):
        return None
    if lease_expires_at.tzinfo is None and now.tzinfo is not None:
        lease_expires_at = lease_expires_at.replace(tzinfo=timezone.utc)
    return lease_expires_at


class BackfillAdmissionFence(TypedDict, total=False):
    expected_update_time: datetime | None
    backfill_run_id: str | None
    expected_session_revision: str | None


def has_finalization_job_for_revision(
    transaction: Any, jobs_collection: Any, uid: str, conversation_id: str, revision: int
) -> bool:
    """Read the deterministic generation even when its row bind is absent."""
    return bool(jobs_collection.document(_job_id(uid, conversation_id, revision)).get(transaction=transaction).exists)


def backfill_owner_available(transaction: Any, user_ref: Any, jobs_collection: Any) -> bool:
    """One outstanding historical generation per owner, across operator restarts."""
    snapshot = user_ref.collection('backfill_state').document('inflight').get(transaction=transaction)
    state = snapshot.to_dict() or {}
    previous = state.get('job_id')
    if not previous:
        return True
    job_snapshot = jobs_collection.document(previous).get(transaction=transaction)
    # Missing ownership is uncertain, never a reason to create more work.
    return bool(job_snapshot.exists and (job_snapshot.to_dict() or {}).get('status') == 'completed')


def _snapshot_bound_projection_updates(
    uid: str,
    conversation: Mapping[str, Any],
    extra_updates: Mapping[str, Any] | None,
    *,
    transcript_corrections: list[dict] | None = None,
) -> dict[str, Any]:
    """Bind ``extra_updates`` to this snapshot, then keep projection fields only.

    A later projection that binds here overwrites the display field (1.7c);
    one that does not is dropped. Binding is the same helper every exit uses
    — not a second write path per branch.
    """
    bound = conversations_db.extra_updates_with_bound_client_processing(
        uid, conversation, extra_updates, transcript_corrections=transcript_corrections
    )
    return {field: bound[field] for field in PROJECTION_FAMILY_FIELDS if field in bound}


# The only caller metadata this transaction may persist alongside its own
# lifecycle keys. An allowlist, not a denylist: Firestore reads a dotted key as
# a nested field path, so ``client_processing.title`` is a write *into* the
# projection that no exact-name denylist of ``PROJECTION_FAMILY_FIELDS`` would
# catch. Projection fields are owned by ``_apply_snapshot_bound_projection``,
# and the bind report is an out-parameter, never a document field.
_CALLER_LIFECYCLE_METADATA: frozenset[str] = frozenset({'external_data'})


def _non_projection_extra_updates(extra_updates: Mapping[str, Any] | None) -> dict[str, Any]:
    """Allowlisted caller metadata the create path may persist (calendar context)."""
    return {key: value for key, value in (extra_updates or {}).items() if key in _CALLER_LIFECYCLE_METADATA}


def _apply_snapshot_bound_projection(
    transaction: Any,
    conversation_ref: Any,
    uid: str,
    conversation: Mapping[str, Any] | None,
    extra_updates: Mapping[str, Any] | None,
    lifecycle_updates: Mapping[str, Any],
) -> None:
    """Write snapshot-bound projection fields, then any exit-owned lifecycle.

    The durable intent transaction's only conversation write. Projection
    fields come from this helper alone: lifecycle keys in ``lifecycle_updates``
    (job identity, generation, status, deferred, calendar context) are merged
    after, and a projection key in that mapping cannot bypass the bind.
    """
    if conversation is None:
        return
    corrections = None
    if conversation.get('has_transcript_corrections') and any(
        field in (extra_updates or {}) for field in PROJECTION_FAMILY_FIELDS
    ):
        from database import review_store

        overlay_ref = conversation_ref.parent.parent.collection('transcript_corrections').document(conversation_ref.id)
        overlay = overlay_ref.get(transaction=transaction).to_dict()
        corrections = review_store.require_doc(uid, overlay).get('source')
        if not isinstance(corrections, list):
            raise ValueError('Transcript correction overlay invalid')
    conversation_updates = _snapshot_bound_projection_updates(
        uid, conversation, extra_updates, transcript_corrections=corrections
    )
    for key, value in lifecycle_updates.items():
        # A dotted key is a Firestore field path: ``client_processing.title``
        # writes inside the projection without going through the bind.
        if key.split('.', 1)[0] in PROJECTION_FAMILY_FIELDS:
            continue
        conversation_updates[key] = value
    if conversation_updates:
        transaction.update(conversation_ref, conversation_updates)


def _create_or_get_finalization_intent_txn(
    transaction: Any,
    conversation_ref: Any,
    jobs_collection: Any,
    uid: str,
    conversation_id: str,
    requires_byok: bool,
    finalization_admission: Callable[[Mapping[str, Any]], FinalizationAdmission],
    now: datetime,
    *,
    projection_collection: Any | None = None,
    trigger: ProcessingTrigger = ProcessingTrigger.CAPTURE_END,
    extra_updates: Mapping[str, Any] | None = None,
    recovery_cutoff: datetime | None = None,
    recording_sessions_collection: Any | None = None,
    expected_update_time: datetime | None = None,
    backfill_run_id: str | None = None,
    expected_session_revision: str | None = None,
    account_deletion_ref: Any | None = None,
    require_expired_recording_lease: bool = False,
    allow_pilot_clock_fallback: bool = False,
    selfheal_pilot_id: str | None = None,
) -> FinalizationIntent:
    """Persist finalization ownership before any pusher or task handoff.

    Non-fenced returns run ``_apply_snapshot_bound_projection`` in ``finally``.
    A new exit inside the ``try`` is therefore bound automatically; do not
    add a conversation write, or a return, outside that ``try``.
    """
    intent: FinalizationIntent = _no_finalization_intent('missing')
    lifecycle_updates: dict[str, Any] = {}
    conversation: dict[str, Any] | None = None
    raised = False
    try:
        conversation_snapshot = conversation_ref.get(transaction=transaction)
        if not getattr(conversation_snapshot, 'exists', False):
            return intent

        loaded: dict[str, Any] = conversation_snapshot.to_dict() or {}
        if not python_owns_finalization(loaded):
            intent = _no_finalization_intent(FINALIZATION_OWNER_REFUSAL)
            return intent
        if account_deletion_ref is not None:
            marker = account_deletion_ref.get(transaction=transaction)
            deletion_status = normalize_account_deletion_status(
                marker_exists=bool(marker.exists),
                raw_status=(marker.to_dict() or {}).get('wipe_status'),
            )
            if account_deletion_blocks_access(deletion_status):
                intent = _no_finalization_intent('refused_account_deleting')
                return intent
        # Leave conversation unset so even the finally projection cannot write.
        if is_recovery_trigger(trigger) and RETAINED_AT in loaded:
            return _no_finalization_intent('refused_retained_without_transcription')
        conversation = loaded
        if trigger is ProcessingTrigger.SILENT_BACKFILL:
            if extra_updates:
                raise ValueError('historical admission cannot update projections')
            if loaded.get('record_lane_owner'):
                return _no_finalization_intent('refused_record_owner')
            if expected_update_time is None or not backfill_run_id:
                return _no_finalization_intent('refused_unbound_backfill')
            if not same_timestamp_revision(conversation_snapshot.update_time, expected_update_time):
                return _no_finalization_intent('refused_revision_changed')
            # A changed/renewed lease refuses even if it expired by execution.
            external = loaded.get('external_data') or {}
            sid = external.get('recording_session_id') if isinstance(external, Mapping) else None
            observed_session_revision = None
            if sid is not None and (not isinstance(sid, str) or not sid or '/' in sid):
                return _no_finalization_intent('refused_invalid_session')
            if sid and recording_sessions_collection is not None:
                session_snapshot = recording_sessions_collection.document(sid).get(transaction=transaction)
                stamp = getattr(session_snapshot, 'update_time', None)
                if stamp is not None:
                    observed_session_revision = stamp.rfc3339() if hasattr(stamp, 'rfc3339') else stamp.isoformat()
            if observed_session_revision != expected_session_revision:
                return _no_finalization_intent('refused_session_changed')
            user_ref = conversation_ref.parent.parent
            if not backfill_owner_available(transaction, user_ref, jobs_collection):
                return _no_finalization_intent('refused_owner_inflight')
            privacy = user_ref.get(transaction=transaction).to_dict() or {}
            if privacy.get('data_protection_level', 'enhanced') not in {'standard', 'enhanced'}:
                return _no_finalization_intent('refused_privacy')
            if (privacy.get('byok') or {}).get('active'):
                return _no_finalization_intent('refused_byok')
        if is_recovery_trigger(trigger):
            # A committed pilot job makes its own conversation ineligible on replay.
            bound_job = loaded.get('finalization_job_id')
            if selfheal_pilot_id and isinstance(bound_job, str) and bound_job:
                prior = jobs_collection.document(bound_job).get(transaction=transaction).to_dict() or {}
                if (
                    prior.get('selfheal_pilot_id') == selfheal_pilot_id
                    and prior.get('uid') == uid
                    and prior.get('conversation_id') == conversation_id
                    and python_owns_finalization(prior)
                ):
                    return _intent_from_job(bound_job, prior)
            refusal = recovery_admission_refusal(
                uid,
                loaded,
                recovery_cutoff,
                allow_pilot_clock_fallback=allow_pilot_clock_fallback,
            )
            if refusal is not None:
                intent = _no_finalization_intent(f'refused_{refusal}')
                return intent
            if quiet_finalization_enabled():
                timeout = loaded.get('listen_quiet_timeout_seconds', 120)
                if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not math.isfinite(timeout):
                    timeout = 120
                timeout = max(1, min(timeout, 14400))
                # Use the candidate-selection clock, including speech-only v2 rows.
                finished_at = recovery_clock(uid, loaded, allow_pilot_fallback=allow_pilot_clock_fallback)
                assert finished_at is not None  # recovery_admission_refusal checked it above
                if (
                    listen_reconnect.deadline(
                        loaded, finished_at + timedelta(seconds=continuation_timeout(loaded, timeout)), now=now
                    )
                    > now
                ):
                    intent = _no_finalization_intent('refused_not_quiet')
                    return intent
            lease_expiry = recording_session_lease_expiry(
                transaction,
                recording_sessions_collection,
                uid,
                conversation_id,
                loaded,
                now,
            )
            closed_batch = closed_batch_recovery(loaded)
            if (require_expired_recording_lease or closed_batch) and lease_expiry is None:
                intent = _no_finalization_intent('refused_recording_lease_unknown')
                return intent
            if lease_expiry is not None and lease_expiry > now:
                intent = _no_finalization_intent('refused_active_recording_session')
                return intent
            if closed_batch:
                lifecycle_updates['server_batch_audio_closed'] = True
        if loaded.get('deferred'):
            intent = _no_finalization_intent('deferred')
            return intent
        if not is_recovery_trigger(trigger) and not _conversation_has_finalization_content(
            uid, loaded, conversation_ref, transaction
        ):
            # A finish inside the first 60 s archive window: the live session still holds the audio.
            if trigger is not ProcessingTrigger.CLIENT_FINALIZE or not server_batch.user_finish_admits(
                uid, loaded, now
            ):
                intent = _no_finalization_intent('no_content')
                return intent

        # The lifecycle service owns this pure decision, but it is evaluated while
        # Firestore holds the conversation transaction snapshot. A late disconnect
        # therefore cannot reopen a failed/discarded terminal row after a stale
        # pre-transaction read.
        admission = finalization_admission(loaded)
        if admission['terminal']:
            intent = _no_finalization_intent(admission['reason'])
            return intent

        existing_job_id = loaded.get('finalization_job_id')
        if isinstance(existing_job_id, str) and existing_job_id:
            existing_ref = jobs_collection.document(existing_job_id)
            existing_snapshot = existing_ref.get(transaction=transaction)
            if getattr(existing_snapshot, 'exists', False):
                job = existing_snapshot.to_dict() or {}
                if not python_owns_finalization(job):
                    intent = _no_finalization_intent(FINALIZATION_OWNER_REFUSAL)
                    return intent
                intent = _intent_from_job(existing_job_id, job)
                return intent

        if not admission['accepted'] or not admission['fanout_key']:
            intent = _no_finalization_intent(admission['reason'])
            return intent

        revision = int(loaded.get('finalization_revision') or 0) + 1
        job_id = _job_id(uid, conversation_id, revision)
        job_ref = jobs_collection.document(job_id)
        job_snapshot = job_ref.get(transaction=transaction)
        if getattr(job_snapshot, 'exists', False):
            job = job_snapshot.to_dict() or {}
            if not python_owns_finalization(job):
                intent = _no_finalization_intent(FINALIZATION_OWNER_REFUSAL)
                return intent
            # Lifecycle fields stay owned by this attach; extra_updates may only
            # contribute a snapshot-bound projection, never identity or status.
            lifecycle_updates.update(
                {
                    'status': 'processing',
                    'finalization_job_id': job_id,
                    'finalization_revision': revision,
                    'finalization_status': job.get('status', 'queued'),
                }
            )
            intent = _intent_from_job(job_id, job)
            return intent

        if trigger is ProcessingTrigger.SERVER_RECOVERY:
            requires_byok = bool(requires_byok or loaded.get('listen_finalization_requires_byok'))
        status: FinalizationJobStatus = 'blocked_byok' if requires_byok else 'queued'
        job = {
            **({'blocked_byok_at': now} if requires_byok else {}),
            'schema_version': 1,
            'uid': uid,
            'conversation_id': conversation_id,
            'finalization_revision': revision,
            'status': status,
            'requires_byok': requires_byok,
            **({'notes_gateway_protocol': 2} if not requires_byok and admit_v2_notes() else {}),
            'client_platform': loaded.get('client_platform'),
            # Persist why this generation is processed with the immutable
            # finalization generation so a replay cannot change it.
            'processing_trigger': trigger.value,
            # Legacy mirror so a worker from before processing_trigger (a
            # rollback) still runs the same mode; drop after one release.
            'force_process': PROCESSING_MODES[trigger].run_now,
            'fanout_key': admission['fanout_key'],
            'fanout_status': 'pending',
            'dispatch_generation': 1,
            'attempt_count': 0,
            'task_retry_count': 0,
            'projection_generation': FINALIZATION_PROJECTION_GENERATION,
            'projection_shard': _projection_shard(job_id),
            'created_at': now,
            'updated_at': now,
            'dispatch_requested_at': now,
            **({'selfheal_pilot_id': selfheal_pilot_id} if selfheal_pilot_id else {}),
        }
        if trigger is ProcessingTrigger.SILENT_BACKFILL:
            job['delivery_policy'] = 'silent_backfill_v1'
            job['backfill_run_id'] = backfill_run_id
            lifecycle_updates['silent_backfill'] = {'version': 1, 'run_id': backfill_run_id}
        if is_recovery_trigger(trigger):
            job['selfheal_attempt'] = 1
            job['selfheal_enqueued_at'] = now
            job['selfheal_transcript_bytes'] = raw_transcript_bytes(loaded)
            job['selfheal_audio_file_ids'] = recovery_audio_file_ids(loaded) or []
        if not requires_byok:
            job['reconcile_after_at'] = now + get_finalization_reconcile_stale_after()
        if trigger is ProcessingTrigger.SILENT_BACKFILL:
            transaction.set(
                conversation_ref.parent.parent.collection('backfill_state').document('inflight'),
                {'job_id': job_id, 'run_id': backfill_run_id, 'created_at': now},
            )
        transaction.set(job_ref, job)
        _record_projection_delta(
            transaction,
            projection_collection,
            job,
            accepted=1,
            # Written out rather than **-unpacked: an unpacked argument list is
            # opaque to every scanner in the trust-boundary guardrail at once,
            # so this function may not use one. A zero delta is skipped by
            # _record_projection_delta exactly as an absent key is.
            blocked_byok=1 if requires_byok else 0,
            queued=0 if requires_byok else 1,
        )
        # Lifecycle fields are authoritative to this outbox transaction. Callers
        # may atomically persist request metadata (for example calendar context),
        # but cannot override the accepted generation's identity or status.
        # A T1-validated projection in extra_updates is re-checked against this
        # snapshot in ``finally`` so a concurrent transcript mutation cannot
        # resurrect it on T2.
        lifecycle_updates.update(_non_projection_extra_updates(extra_updates))
        lifecycle_updates.update(
            {
                'status': 'processing',
                'finalization_job_id': job_id,
                'finalization_revision': revision,
                'finalization_status': status,
            }
        )
        intent = _intent_from_job(job_id, job, created=True)
        return intent
    except BaseException:
        # This frame's own failure. ``sys.exc_info()`` is wrong here: it also
        # reports an exception being handled by a *caller* frame, so a
        # finalization invoked from inside an ``except`` block would commit its
        # job and silently skip the conversation bind.
        raised = True
        raise
    finally:
        # Only on a normal exit. An exception aborts the transaction, so the
        # write would never commit; attempting it can only replace the real
        # traceback with a binding error raised inside ``finally``.
        if not raised and intent['status'] != FINALIZATION_OWNER_REFUSAL:
            _apply_snapshot_bound_projection(
                transaction,
                conversation_ref,
                uid,
                conversation,
                extra_updates,
                lifecycle_updates,
            )


def create_or_get_finalization_intent(
    uid: str,
    conversation_id: str,
    *,
    requires_byok: bool,
    finalization_admission: Callable[[Mapping[str, Any]], FinalizationAdmission],
    trigger: ProcessingTrigger = ProcessingTrigger.CAPTURE_END,
    extra_updates: Mapping[str, Any] | None = None,
    recovery_cutoff: datetime | None = None,
    require_expired_recording_lease: bool = False,
    firestore_client: Any = None,
    expected_update_time: datetime | None = None,
    backfill_run_id: str | None = None,
    expected_session_revision: str | None = None,
    allow_pilot_clock_fallback: bool = False,
    selfheal_pilot_id: str | None = None,
) -> FinalizationIntent:
    client = _client(firestore_client)
    conversation_ref = _conversation_ref(client, uid, conversation_id)
    jobs_collection = client.collection(FINALIZATION_JOBS_COLLECTION)
    projection_collection = client.collection(FINALIZATION_PROJECTION_COLLECTION)
    user_ref = client.collection('users').document(uid)
    recording_sessions_collection = user_ref.collection(recording_sessions_db.RECORDING_SESSIONS_COLLECTION)

    def create_intent_in_transaction(transaction: Any) -> FinalizationIntent:
        # The Firestore SDK's transactional wrapper retains retry state. Build
        # it for this outer attempt so concurrent REST finalizers always get a
        # fresh transaction and wrapper after read-time contention.
        transactional = track_queue_transaction(firestore.transactional)(_create_or_get_finalization_intent_txn)
        return transactional(
            transaction,
            conversation_ref,
            jobs_collection,
            uid,
            conversation_id,
            requires_byok,
            finalization_admission,
            _now(),
            projection_collection=projection_collection,
            trigger=trigger,
            extra_updates=extra_updates,
            recovery_cutoff=recovery_cutoff,
            recording_sessions_collection=recording_sessions_collection,
            expected_update_time=expected_update_time,
            backfill_run_id=backfill_run_id,
            expected_session_revision=expected_session_revision,
            account_deletion_ref=client.collection('account_deletions').document(uid),
            require_expired_recording_lease=require_expired_recording_lease,
            allow_pilot_clock_fallback=allow_pilot_clock_fallback,
            selfheal_pilot_id=selfheal_pilot_id,
        )

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.FINALIZATION_ADMISSION):
        intent = transcript_pointer.run_preloaded_operation(
            run_with_transaction_contention_retry,
            client.transaction,
            create_intent_in_transaction,
            operation_name='conversation_finalization_intent',
        )
    stop_quiet_check_for_conversation(uid, conversation_id, firestore_client=client)
    if intent['created']:
        invalidate_people_stats_cache(uid)
    return intent


def _resume_blocked_byok_job_txn(
    transaction: Any, job_ref: Any, now: datetime, projection_collection: Any | None = None
) -> FinalizationIntent:
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return {
            'job_id': None,
            'status': 'missing',
            'dispatch_generation': None,
            'requires_byok': False,
            'fanout_key': None,
            'created': False,
        }
    job = snapshot.to_dict() or {}
    if not python_owns_finalization(job):
        return _no_finalization_intent(FINALIZATION_OWNER_REFUSAL)
    if job.get('status') == 'blocked_byok' and job.get('requires_byok'):
        transaction.update(
            job_ref,
            {
                'status': 'queued',
                'updated_at': now,
                'last_byok_resume_at': now,
                'byok_last_activity_at': firestore.DELETE_FIELD,
                # Due reconciliation revokes ownership, never processes BYOK.
                'reconcile_after_at': now + get_finalization_reconcile_stale_after(),
            },
        )
        _record_projection_delta(transaction, projection_collection, job, blocked_byok=-1, queued=1)
        job['status'] = 'queued'
    return _intent_from_job(snapshot.id, job)


def resume_blocked_byok_job_for_live_session(job_id: str, *, firestore_client: Any = None) -> FinalizationIntent:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = track_queue_transaction(firestore.transactional)(_resume_blocked_byok_job_txn)
    return transactional(
        transaction,
        _job_ref(client, job_id),
        _now(),
        client.collection(FINALIZATION_PROJECTION_COLLECTION),
    )


def _claim_finalization_job_txn(
    transaction: Any,
    job_ref: Any,
    dispatch_generation: int,
    allow_byok: bool,
    lease_seconds: int,
    now: datetime,
    expected_uid: str | None = None,
    expected_conversation_id: str | None = None,
    projection_collection: Any | None = None,
    count_worker_claim: bool = False,
    account_deletion_collection: Any | None = None,
    claim_id: str | None = None,
) -> FinalizationClaim:
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return _claim_result('missing')
    job = snapshot.to_dict() or {}
    if not python_owns_finalization(job):
        return _claim_result(FINALIZATION_OWNER_REFUSAL)
    if account_deletion_collection is not None and isinstance(job.get('uid'), str):
        marker = account_deletion_collection.document(job['uid']).get(transaction=transaction)
        deletion_status = normalize_account_deletion_status(
            marker_exists=bool(marker.exists), raw_status=(marker.to_dict() or {}).get('wipe_status')
        )
        if account_deletion_blocks_access(deletion_status):
            return _claim_result('account_pending_deletion')
    status = str(job.get('status') or '')
    if expected_uid is not None and job.get('uid') != expected_uid:
        return _claim_result('identity_mismatch')
    if expected_conversation_id is not None and job.get('conversation_id') != expected_conversation_id:
        return _claim_result('identity_mismatch')
    if status == 'completed' and job.get('finalization_outcome') == 'fenced':
        return _claim_result('fenced')
    if status in TERMINAL_JOB_STATUSES:
        return _claim_result(status)
    if bool(job.get('requires_byok')) and not allow_byok:
        return _claim_result('blocked_byok')
    if status == 'blocked_byok':
        return _claim_result('blocked_byok')
    if int(job.get('dispatch_generation') or 1) != dispatch_generation:
        return _claim_result('stale_generation')
    if (
        count_worker_claim
        and status == 'queued'
        and job.get('last_failure_code') == LIVE_ARCHIVE_UNCOMMITTED
        and not isinstance(job.get('dispatch_requested_at'), datetime)
    ):
        # Reconciliation owns redispatch after an archive wait. ACK duplicates
        # of the delivery that yielded instead of letting them bypass the wait.
        return _claim_result('not_actionable')
    if job.get('finalization_waiting_on_owner'):
        return _claim_result('not_actionable')
    if job.get('sync_revision_waiting') and not (
        # BYOK work resumes only in a live session holding credentials; it
        # cannot use a credential-free Cloud Task generation for this replay.
        allow_byok
        and job.get('requires_byok')
        and now >= job['sync_revision_not_before']
    ):
        return _claim_result('not_actionable')
    # A commit whose reply was lost runs this again: the lease it finds is its own.
    ours = status == 'leased' and claim_id is not None and job.get('lease_claim_id') == claim_id
    if status == 'leased' and not ours:
        lease_expires_at = job.get('lease_expires_at')
        if isinstance(lease_expires_at, datetime) and lease_expires_at > now:
            return _claim_result('leased')
    if status not in ('queued', 'leased'):
        return _claim_result('not_actionable')

    lease_epoch = int(job.get('lease_epoch') or 0) + (0 if ours else 1)
    lease_expires_at = now + timedelta(seconds=lease_seconds)
    # Keep the failed-processing count separate from worker claims: a live
    # pusher session handoff is not a failed attempt. Each accepted Cloud Tasks claim
    # consumes one durable worker slot, including a worker killed before it can
    # write a failure. The transaction and lease fence make duplicates free.
    attempt_count = int(job.get('attempt_count') or 0)
    worker_claim_count = int(job.get('worker_claim_count') or 0) + (1 if count_worker_claim and not ours else 0)
    if count_worker_claim:
        attempt_count = max(attempt_count, worker_claim_count - 1)

    transaction.update(
        job_ref,
        {
            'status': 'leased',
            'leased_at': now,
            'lease_expires_at': lease_expires_at,
            # A lease epoch fences a worker that resumes after another worker
            # has reclaimed its expired lease. Terminal writes must present it.
            'lease_epoch': lease_epoch,
            'lease_claim_id': claim_id,
            'lease_counts_worker_attempt': count_worker_claim,
            'sync_revision_waiting': False,
            **({'worker_claim_count': worker_claim_count} if count_worker_claim else {}),
            'reconcile_after_at': lease_expires_at,
            'updated_at': now,
        },
    )
    if status == 'queued':
        _record_projection_delta(transaction, projection_collection, job, queued=-1, leased=1)
    created_at = job.get('created_at')
    claim = _claim_result(
        'claimed',
        lease_epoch,
        attempt_count,
        created_at if isinstance(created_at, datetime) else None,
    )
    if job.get('fanout_status') == 'completed':
        claim['fanout_completed'] = True
    if 'notes_gateway_protocol' in job:
        claim['notes_gateway_protocol'] = job['notes_gateway_protocol']
    return claim


def claim_finalization_job(
    job_id: str,
    dispatch_generation: int,
    *,
    allow_byok: bool = False,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    expected_uid: str | None = None,
    expected_conversation_id: str | None = None,
    count_worker_claim: bool = False,
    firestore_client: Any = None,
) -> FinalizationClaim:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = firestore.transactional(_claim_finalization_job_txn)
    claim = transactional(
        transaction,
        _job_ref(client, job_id),
        dispatch_generation,
        allow_byok,
        lease_seconds,
        _now(),
        expected_uid,
        expected_conversation_id,
        client.collection(FINALIZATION_PROJECTION_COLLECTION),
        count_worker_claim,
        client.collection('account_deletions'),
        uuid4().hex,
    )
    if claim['status'] not in {'claimed', 'missing'}:
        record_queue_rows('conversation_finalization', 'noop')
    return claim


def _mark_finalization_completed_txn(
    transaction: Any,
    job_ref: Any,
    dispatch_generation: int,
    lease_epoch: int,
    now: datetime,
    projection_collection: Any | None = None,
) -> bool:
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return False
    job = snapshot.to_dict() or {}
    if job.get('status') == 'completed':
        return int(job.get('lease_epoch') or 0) == lease_epoch
    if not _is_current_lease(job, dispatch_generation, lease_epoch):
        return False
    if job.get('fanout_status') != 'completed':
        return False
    transaction.update(
        job_ref,
        {
            'status': 'completed',
            'completed_at': now,
            'expires_at': now + FINALIZATION_HISTORY_TTL,
            'terminal_outcome': 'success',
            'updated_at': now,
            'lease_expires_at': now,
            'reconcile_after_at': firestore.DELETE_FIELD,
            'last_failure_code': None,
        },
    )
    _record_projection_delta(transaction, projection_collection, job, leased=-1, completed=1, success=1)
    return True


def mark_finalization_completed(
    job_id: str, dispatch_generation: int, lease_epoch: int, *, firestore_client: Any = None
) -> bool:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = track_queue_transaction(firestore.transactional)(_mark_finalization_completed_txn)
    return transactional(
        transaction,
        _job_ref(client, job_id),
        dispatch_generation,
        lease_epoch,
        _now(),
        client.collection(FINALIZATION_PROJECTION_COLLECTION),
    )


def _matches_processing_trigger(job: Mapping[str, Any], expected: ProcessingTrigger) -> bool:
    try:
        return trigger_for_finalization_job(job) is expected
    except ValueError:
        return False


def _complete_server_batch_capture_txn(
    transaction: Any,
    job_ref: Any,
    conversation_ref: Any,
    uid: str,
    conversation_id: str,
    capture: Mapping[str, Any],
    dispatch_generation: int,
    lease_epoch: int,
    now: datetime,
    projection_collection: Any | None = None,
    register_native: Callable[[Any, dict], bool] | None = None,
) -> str:
    """Commit the raw-capture handoff and its job terminal as one generation.

    No external fanout is owed by a zero-preview capture. Its durable batch
    obligation is either already registered or enlisted in this transaction.

    A user finish (``client_finalize``) of a v3 recording also stores ``v3_manual_end_requested``.
    An explicit stop with native provenance waits for the sealed transcript projection.
    Requests without that provenance can still use the existing admission and projection paths.
    """
    job_snapshot = job_ref.get(transaction=transaction)
    conversation_snapshot = conversation_ref.get(transaction=transaction)
    if not job_snapshot.exists:
        return 'missing'
    job = job_snapshot.to_dict() or {}
    current = conversation_snapshot.to_dict() or {}
    if not python_owns_finalization(job) or not python_owns_finalization(current):
        return 'fenced'
    same_generation = job.get('dispatch_generation') == dispatch_generation and job.get('lease_epoch') == lease_epoch
    if not same_generation:
        return 'lease_conflict'
    revision = job.get('finalization_revision')
    bound = (
        job.get('uid') == uid
        and job.get('conversation_id') == conversation_id
        and type(revision) is int
        and revision > 0
        and capture.get('finalization_job_id') == job_ref.id
        and capture.get('finalization_revision') == revision
        and current.get('finalization_job_id') == job_ref.id
        and current.get('finalization_revision') == revision
    )
    allowed = (
        capture_allowed(capture, current)
        if register_native is None
        else (
            _matches_processing_trigger(job, ProcessingTrigger.CAPTURE_END)
            and capture.get('_recovery_transcript_decoded') is True
            and not capture.get('transcript_segments')
            and not capture.get('photos')
            and sealed_native_capture_owes_transcript(capture)
            and sealed_native_capture_owes_transcript(current)
        )
    )
    # Only this primitive's committed terminal is an idempotent success. A
    # generic completed/fenced job must never authorize a raw-capture handoff.
    if job.get('status') == 'completed':
        return (
            'completed'
            if bound
            and allowed
            and current.get('status') == 'completed'
            and job.get('finalization_outcome') == 'server_batch_capture'
            and job.get('terminal_outcome') == 'success'
            and job.get('fanout_status') == 'completed'
            and job.get('fanout_lease_epoch') == lease_epoch
            else 'fenced'
        )
    if not _is_current_lease(job, dispatch_generation, lease_epoch):
        return 'lease_conflict'
    if (
        register_native is not None
        and bound
        and current.get('status') == 'processing'
        and native_preview_capture_authorized(current)
    ):
        # The read path supplies Firestore's snapshot revision. Late text or a
        # changed capture must go back through normal finalization admission.
        revision_read = firestore_revision_datetime(getattr(conversation_snapshot, 'update_time', None))
        if revision_read is None or capture.get('updated_at') != revision_read:
            return 'capture_changed'
    if not bound or not allowed or current.get('status') != 'processing':
        transaction.update(job_ref, _fenced_finalization_update(now))
        _record_projection_delta(transaction, projection_collection, job, leased=-1, completed=1, stale=1)
        return 'fenced'
    if register_native is not None and not register_native(transaction, {**current, 'id': conversation_id}):
        return 'capture_changed'

    terminal = {**current, 'status': 'completed'}
    stamp_terminal_decision(terminal, path='lifecycle_terminal')
    manual_end_update: dict[str, Any] = (
        {'v3_manual_end_requested': True}
        if current.get('recording') is True
        and _matches_processing_trigger(job, ProcessingTrigger.CLIENT_FINALIZE)
        and server_batch.manual_end_marker_enabled()
        else {}
    )
    if manual_end_update and not current.get(FINISH_STAMP_FIELD):
        stamp = finalization_finish_stamp(job.get('created_at'), now)
        if stamp is not None:
            manual_end_update[FINISH_STAMP_FIELD] = stamp
    native_stop = manual_stop_patch(current, job, job_ref.id, revision)
    finish_coverage = (
        {
            native_finish_transcript.FIELD: native_finish_transcript.pending(
                manual_end_update.get(FINISH_STAMP_FIELD, current.get(FINISH_STAMP_FIELD)), now
            )
        }
        if native_stop
        else {}
    )
    # Capture close settles the row before transcription or notes: the stamp means settled, not summarized.
    transaction.update(
        conversation_ref,
        {
            'status': 'completed',
            'finalization_status': 'completed',
            **native_stop,
            'relevance_decision': terminal['relevance_decision'],
            'home_transcription_pending_at': now,
            'home_transcription_deadline_at': now + timedelta(seconds=home_transcription_deadline_seconds()),
            **manual_end_update,
            **terminal_settled.settle(current, now=now, enabled=terminal_settled.serving(uid)),
        },
    )
    transaction.update(
        job_ref,
        {
            'status': 'completed',
            'completed_at': now,
            'expires_at': now + FINALIZATION_HISTORY_TTL,
            'terminal_outcome': 'success',
            'finalization_outcome': 'server_batch_capture',
            **finish_coverage,
            'fanout_key': _fanout_key(job),
            'fanout_status': 'completed',
            'fanout_lease_epoch': lease_epoch,
            'fanout_completed_at': now,
            'updated_at': now,
            'lease_expires_at': now,
            'reconcile_after_at': firestore.DELETE_FIELD,
            'last_failure_code': None,
        },
    )
    _record_projection_delta(transaction, projection_collection, job, leased=-1, completed=1, success=1)
    return 'completed'


def complete_server_batch_capture(
    uid: str,
    conversation_id: str,
    capture: Mapping[str, Any],
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    *,
    firestore_client: Any = None,
    register_sealed_native: bool = False,
) -> str:
    client = _client(firestore_client)
    register_native = sealed_native_registration(client, uid, conversation_id) if register_sealed_native else None
    try:
        result = track_queue_transaction(firestore.transactional)(_complete_server_batch_capture_txn)(
            client.transaction(),
            _job_ref(client, job_id),
            _conversation_ref(client, uid, conversation_id),
            uid,
            conversation_id,
            capture,
            dispatch_generation,
            lease_epoch,
            _now(),
            client.collection(FINALIZATION_PROJECTION_COLLECTION),
            register_native,
        )
    except BatchPrivacyBlocked:
        return 'fenced'
    if result == 'completed':
        # These observers may read and start their own transactions, so they
        # must run after the atomic owner commit (also safe on redelivery).
        stop_quiet_check_for_conversation(uid, conversation_id, firestore_client=client)
        invalidate_people_stats_cache(uid)
        if conversations_db.serving_for('LIFECYCLE_V2_MODE', uid):
            conversations_db.sync_conversation_search_index_public(uid, conversation_id)
    return result


def _defer_sync_revision_fence_txn(
    transaction: Any,
    job_ref: Any,
    conversation_ref_for_job: Callable[[str, str], Any],
    dispatch_generation: int,
    lease_epoch: int,
    expected_revision: int | None,
    now: datetime,
    projection_collection: Any | None = None,
) -> bool:
    """Return a losing processor's still-owned job to the durable replay queue.

    A content CAS loss is not a terminal lifecycle change. Only the current
    pre-fanout lease may yield; deletion, discard and replacement bindings win.
    Reconciliation mints the next dispatch generation. A repeated old delivery
    cannot yield twice or consume the next worker's lease.
    """
    job = job_ref.get(transaction=transaction).to_dict() or {}
    if not _is_current_lease(job, dispatch_generation, lease_epoch):
        return False
    if job.get('fanout_status') not in (None, 'pending'):
        return False
    ref = conversation_ref_for_job(job['uid'], job['conversation_id'])
    row = ref.get(transaction=transaction).to_dict() or {}
    if (
        row.get('status') != 'processing'
        or row.get('deleted')
        or row.get('discarded')
        or row.get('sync_merged_into')
        or row.get('finalization_job_id') != job_ref.id
        or row.get('finalization_revision') != job.get('finalization_revision')
        or int(row.get('sync_content_revision') or 0) <= int(expected_revision or 0)
    ):
        return False
    redispatches = int(job.get('sync_revision_redispatch_count') or 0)
    if redispatches >= SYNC_REVISION_MAX_REDISPATCHES:
        # The caller terminally fences this attempt. The age-bounded orphan
        # sweep can then finish the row without competing with a queued job.
        return False
    transaction.update(
        job_ref,
        {
            'status': 'queued',
            'updated_at': now,
            'lease_expires_at': now,
            'dispatch_requested_at': now - get_finalization_reconcile_stale_after(),
            'reconcile_after_at': now + timedelta(seconds=SYNC_REVISION_QUIET_SECONDS),
            'last_failure_code': 'sync_revision_advanced',
            'sync_revision_redispatch_count': redispatches + 1,
            'sync_revision_observed': int(row.get('sync_content_revision') or 0),
            'sync_revision_waiting': True,
            'sync_revision_not_before': now + timedelta(seconds=SYNC_REVISION_QUIET_SECONDS),
            'sync_revision_wait_started_at': job.get('sync_revision_wait_started_at') or now,
            **(
                {'worker_claim_count': max(0, int(job.get('worker_claim_count') or 0) - 1)}
                if job.get('lease_counts_worker_attempt')
                else {}
            ),
        },
    )
    _record_projection_delta(transaction, projection_collection, job, leased=-1, queued=1)
    return True


def defer_sync_revision_fence(
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    expected_revision: int | None,
    *,
    firestore_client: Any = None,
) -> bool:
    client = _client(firestore_client)
    return firestore.transactional(_defer_sync_revision_fence_txn)(
        client.transaction(),
        _job_ref(client, job_id),
        lambda uid, cid: _conversation_ref(client, uid, cid),
        dispatch_generation,
        lease_epoch,
        expected_revision,
        _now(),
        client.collection(FINALIZATION_PROJECTION_COLLECTION),
    )


def _mark_finalization_fenced_txn(
    transaction: Any,
    job_ref: Any,
    dispatch_generation: int,
    lease_epoch: int,
    now: datetime,
    projection_collection: Any | None = None,
    *,
    privacy_reason: BatchPrivacyReason | None = None,
    conversation_ref_for_job: Callable[[str, str], Any] | None = None,
) -> bool:
    """Terminally complete a current lease fenced by lifecycle or privacy.

    A discard or newer lifecycle generation can win after the job lease was
    acquired. That is a successful no-fanout terminal outcome, not a retryable
    processing failure. It must remain distinct from normal completion so a
    replay cannot mistake it for a delivered external integration.
    """
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return False
    job = snapshot.to_dict() or {}
    if job.get('status') == 'completed':
        return int(job.get('lease_epoch') or 0) == lease_epoch and (
            job.get('finalization_outcome') in ('fenced', 'audio_never_committed')
            or (privacy_reason is not None and job.get('privacy_outcome') == BATCH_PRIVACY_BLOCKED)
        )
    if not _is_current_lease(job, dispatch_generation, lease_epoch):
        return False
    fanout_status = job.get('fanout_status')
    if privacy_reason is None and fanout_status not in (None, 'pending'):
        return False
    update = _fenced_finalization_update(now)
    if privacy_reason is not None:
        if fanout_status == 'completed':
            # Delivery is irrevocable. Keep the refusal separate from the receipt.
            del update['fanout_status'], update['fanout_fenced_at']
            update.update(
                finalization_outcome='success', terminal_outcome='success', privacy_outcome=BATCH_PRIVACY_BLOCKED
            )
            transaction.update(job_ref, update)
            _record_projection_delta(transaction, projection_collection, job, leased=-1, completed=1, success=1)
            return True
        update['last_failure_code'] = BATCH_PRIVACY_BLOCKED
        # The deletion worker owns user data once registration observes its marker.
        if (
            privacy_reason != BatchPrivacyReason.ACCOUNT_DELETED
            and conversation_ref_for_job is not None
            and job.get('uid')
            and job.get('conversation_id')
        ):
            ref = conversation_ref_for_job(job['uid'], job['conversation_id'])
            row = ref.get(transaction=transaction).to_dict() or {}
            if (
                row.get('status') == 'processing'
                and python_owns_finalization(row)
                and not row.get('discarded')
                and not row.get('deleted')
                and row.get('finalization_job_id') == job_ref.id
                and job.get('finalization_revision') is not None
                and row.get('finalization_revision') == job['finalization_revision']
            ):
                # No result, title, retry offer or derived work on a privacy denial.
                transaction.update(ref, {'status': 'failed', 'finalization_failure_code': BATCH_PRIVACY_BLOCKED})
    transaction.update(job_ref, update)
    _record_projection_delta(transaction, projection_collection, job, leased=-1, completed=1, stale=1)
    return True


def mark_finalization_fenced(
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    *,
    privacy_reason: BatchPrivacyReason | None = None,
    firestore_client: Any = None,
) -> bool:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = track_queue_transaction(firestore.transactional)(_mark_finalization_fenced_txn)
    return transactional(
        transaction,
        _job_ref(client, job_id),
        dispatch_generation,
        lease_epoch,
        _now(),
        client.collection(FINALIZATION_PROJECTION_COLLECTION),
        privacy_reason=privacy_reason,
        conversation_ref_for_job=lambda uid, cid: _conversation_ref(client, uid, cid),
    )


def _fanout_key(job: dict[str, Any]) -> str:
    key = job.get('fanout_key')
    if isinstance(key, str) and key:
        return key
    # Backfill jobs created before the durable fanout boundary on their first
    # retry. The key is deterministic per immutable finalization revision.
    return f"conversation:{job.get('conversation_id', '')}:finalization:{int(job.get('finalization_revision') or 1)}"


def _fenced_finalization_update(now: datetime) -> dict[str, Any]:
    """Return the terminal no-fanout state shared by every fencing boundary."""
    return {
        'status': 'completed',
        'completed_at': now,
        'expires_at': now + FINALIZATION_HISTORY_TTL,
        'updated_at': now,
        'lease_expires_at': now,
        'reconcile_after_at': firestore.DELETE_FIELD,
        'last_failure_code': None,
        'finalization_outcome': 'fenced',
        'terminal_outcome': 'stale',
        'fanout_status': 'fenced',
        'fanout_fenced_at': now,
    }


def _fanout_claim(status: str, fanout_key: str | None) -> FinalizationFanoutClaim:
    return {'status': status, 'fanout_key': fanout_key}


def _conversation_admits_fanout(conversation: Mapping[str, Any], job: Mapping[str, Any], job_id: str) -> bool:
    """Require the immutable job binding to still name a completed conversation."""
    if not python_owns_finalization(conversation):
        return False
    if conversation.get('discarded') or conversation.get('status') != 'completed':
        return False
    if conversation.get('finalization_job_id') != job_id:
        return False
    try:
        return int(conversation.get('finalization_revision') or 0) == int(job.get('finalization_revision') or 0)
    except (TypeError, ValueError):
        return False


def _claim_finalization_fanout_txn(
    transaction: Any,
    job_ref: Any,
    dispatch_generation: int,
    lease_epoch: int,
    now: datetime,
    conversation_ref_for_job: Callable[[str, str], Any],
    projection_collection: Any | None = None,
    expected_discarded: bool = False,
) -> FinalizationFanoutClaim:
    """Claim fanout only if this job still owns the completed conversation.

    Reading the conversation in this Firestore transaction makes a concurrent
    discard or newer finalization revision retry the transaction before the
    fanout lease can commit.  The losing state is terminally fenced here,
    rather than leaving a retryable leased job for either worker to replay.
    """
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return _fanout_claim('missing', None)
    job = snapshot.to_dict() or {}
    if not python_owns_finalization(job):
        return _fanout_claim('fenced', None)
    fanout_key = _fanout_key(job)
    if job.get('fanout_status') == 'completed':
        return _fanout_claim('completed', fanout_key)
    if not _is_current_lease(job, dispatch_generation, lease_epoch):
        return _fanout_claim('lease_conflict', fanout_key)

    uid = job.get('uid')
    conversation_id = job.get('conversation_id')
    if not isinstance(uid, str) or not uid or not isinstance(conversation_id, str) or not conversation_id:
        transaction.update(job_ref, _fenced_finalization_update(now))
        _record_projection_delta(transaction, projection_collection, job, leased=-1, completed=1, stale=1)
        return _fanout_claim('fenced', fanout_key)

    conversation_ref = conversation_ref_for_job(uid, conversation_id)
    conversation_snapshot = conversation_ref.get(transaction=transaction)
    conversation = conversation_snapshot.to_dict() if getattr(conversation_snapshot, 'exists', False) else None
    if not isinstance(conversation, Mapping) or not _conversation_admits_fanout(conversation, job, job_ref.id):
        transaction.update(job_ref, _fenced_finalization_update(now))
        _record_projection_delta(transaction, projection_collection, job, leased=-1, completed=1, stale=1)
        return _fanout_claim('fenced', fanout_key)

    # An uploaded recording can be deleted under its client session id, and a delete commits its
    # tombstone before it removes the row. Reading both here leaves no gap before derived effects.
    session_id = (conversation.get('external_data') or {}).get('from_segments_client_session_id')
    if session_id:
        tombstones = conversation_ref.parent.parent.collection(TOMBSTONES)
        if any(tombstones.document(key).get(transaction=transaction).exists for key in (conversation_id, session_id)):
            transaction.update(job_ref, _fenced_finalization_update(now))
            _record_projection_delta(transaction, projection_collection, job, leased=-1, completed=1, stale=1)
            return _fanout_claim('fenced', fanout_key)

    # Only an otherwise current, restored generation needs registration replay.
    # Missing/discarded/superseded rows retain the terminal stale outcome above.
    if expected_discarded:
        return _fanout_claim('lease_conflict', fanout_key)

    transaction.update(
        job_ref,
        {
            'fanout_key': fanout_key,
            'fanout_status': 'leased',
            'fanout_lease_epoch': lease_epoch,
            'fanout_started_at': now,
            'updated_at': now,
        },
    )
    return _fanout_claim('claimed', fanout_key)


def claim_finalization_fanout(
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    *,
    expected_discarded: bool = False,
    firestore_client: Any = None,
) -> FinalizationFanoutClaim:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = track_queue_transaction(firestore.transactional)(_claim_finalization_fanout_txn)
    return transactional(
        transaction,
        _job_ref(client, job_id),
        dispatch_generation,
        lease_epoch,
        _now(),
        lambda uid, conversation_id: _conversation_ref(client, uid, conversation_id),
        client.collection(FINALIZATION_PROJECTION_COLLECTION),
        expected_discarded=expected_discarded,
    )


def _mark_finalization_fanout_completed_txn(
    transaction: Any,
    job_ref: Any,
    dispatch_generation: int,
    lease_epoch: int,
    now: datetime,
) -> bool:
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return False
    job = snapshot.to_dict() or {}
    if job.get('fanout_status') == 'completed':
        return int(job.get('fanout_lease_epoch') or 0) == lease_epoch
    if not _is_current_lease(job, dispatch_generation, lease_epoch):
        return False
    transaction.update(
        job_ref,
        {
            'fanout_status': 'completed',
            'fanout_lease_epoch': lease_epoch,
            'fanout_completed_at': now,
            'updated_at': now,
        },
    )
    return True


def mark_finalization_fanout_completed(
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    *,
    firestore_client: Any = None,
) -> bool:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = firestore.transactional(_mark_finalization_fanout_completed_txn)
    return transactional(
        transaction,
        _job_ref(client, job_id),
        dispatch_generation,
        lease_epoch,
        _now(),
    )


def _complete_discarded_server_batch_fanout_txn(
    transaction: Any,
    job_ref: Any,
    conversation_ref: Any,
    dispatch_generation: int,
    lease_epoch: int,
    now: datetime,
) -> bool:
    """Close a discarded zero-preview fanout and advance its still-bound parent.

    The parent is still `processing` from the raw capture. Without this write a
    restore's batch admission fails require_record_audio_barrier until stale
    orphan reconciliation. Both writes commit together. All reads precede writes.
    """
    job_snapshot = job_ref.get(transaction=transaction)
    conversation_snapshot = conversation_ref.get(transaction=transaction)
    if not getattr(job_snapshot, 'exists', False):
        return False
    job = job_snapshot.to_dict() or {}
    current = conversation_snapshot.to_dict() or {}
    if job.get('fanout_status') == 'completed':
        return int(job.get('fanout_lease_epoch') or 0) == lease_epoch
    if not _is_current_lease(job, dispatch_generation, lease_epoch):
        return False
    bound = current.get('finalization_job_id') == job_ref.id and current.get('finalization_revision') == job.get(
        'finalization_revision'
    )
    if bound and current.get('status') == 'processing':
        # The owner decides the terminal patch; a discard verdict is preserved.
        claimed = conversations_db.claim_conversation_status_in_txn(
            current,
            expected_status='processing',
            claimed_status='completed',
            allow_discarded=True,
        )
        if claimed is not None:
            uid = uid_from_conversation_path(str(getattr(conversation_ref, 'path', '') or '')) or ''
            transaction.update(
                conversation_ref,
                terminal_settled.stamp(current, claimed, now=now, enabled=terminal_settled.serving(uid)),
            )
    transaction.update(
        job_ref,
        {
            'fanout_status': 'completed',
            'fanout_lease_epoch': lease_epoch,
            'fanout_completed_at': now,
            'updated_at': now,
        },
    )
    return True


def mark_discarded_server_batch_fanout_completed(
    uid: str,
    conversation_id: str,
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    *,
    firestore_client: Any = None,
) -> bool:
    client = _client(firestore_client)
    transactional = firestore.transactional(_complete_discarded_server_batch_fanout_txn)
    return transactional(
        client.transaction(),
        _job_ref(client, job_id),
        _conversation_ref(client, uid, conversation_id),
        dispatch_generation,
        lease_epoch,
        _now(),
    )


def live_archive_expired(row, job) -> bool:
    now = _now()
    started = parse_timestamp(job.get('live_archive_wait_started_at'))
    if started and now >= started + LIVE_ARCHIVE_WAIT_LIMIT:
        return True
    return server_batch.producer_drained(row)


def resolve_live_archive(uid, cid, job_id, generation, epoch, observed, bounds, *, firestore_client=None):
    """Storage was listed outside this transaction. A concurrent stamp wins on every retry."""
    client = _client(firestore_client)
    ref = client.collection('users').document(uid).collection('conversations').document(cid)
    job_ref = client.collection(FINALIZATION_JOBS_COLLECTION).document(job_id)

    @track_queue_transaction(firestore.transactional)
    def commit(tx):
        job = job_ref.get(transaction=tx).to_dict() or {}
        snapshot = ref.get(transaction=tx)
        row = snapshot.to_dict() or {}
        revision = firestore_revision_datetime(getattr(snapshot, 'update_time', None))
        now = _now()
        if (
            not _is_current_lease(job, generation, epoch)
            or (isinstance(job.get('lease_expires_at'), datetime) and job['lease_expires_at'] <= now)
            or job.get('uid') != uid
            or job.get('conversation_id') != cid
            or job.get('fanout_status') not in (None, 'pending')
            or not job.get('finalization_revision')
            or row.get('finalization_revision') != job['finalization_revision']
            or row.get('finalization_job_id') != job_id
            or not python_owns_finalization(row)
            or recording_state.owns_audio(row)
            or not server_batch.owned(row)
            or row.get('status') not in ('processing', 'completed')
            or any(
                row.get(k)
                for k in (
                    'deleted',
                    'discarded',
                    'is_locked',
                    'deferred',
                    'uses_custom_stt',
                    'deleted_spans',
                    'sync_merged_into',
                    'merge_job_id',
                    'record_audio_removal_pending',
                )
            )
            or not live_archive_expired(row, job)
            or (revision is not None and revision != observed.get('updated_at'))
            or any(
                row.get(k) != observed.get(k)
                for k in (
                    'server_batch_audio_received',
                    'server_batch_audio_closed',
                    'record_upload_revision',
                    'record_upload_sessions',
                    'listen_audio_revision',
                    'listen_audio_writers',
                    'listen_batch_producer',
                )
            )
            or row.get('server_batch_audio_start') is not None
            or row.get('server_batch_audio_end') is not None
        ):
            return 'changed'

        if not observed.get('transcript_segments') and _conversation_has_finalization_content(uid, row, ref, tx):
            return 'changed'
        if bounds:
            if not row.get('private_cloud_sync_enabled') or RETAINED_AT in row:
                return 'protected'
            start, end = bounds
            patch: dict[str, Any] = dict(
                server_batch_audio_start=start,
                server_batch_audio_end=end,
                has_content=True,
                server_batch_audio_received=True,
                server_batch_audio_closed=True,
            )
            if not observed.get('transcript_segments'):
                patch.update(
                    started_at=datetime.fromtimestamp(start, timezone.utc),
                    finished_at=datetime.fromtimestamp(end, timezone.utc),
                )
            tx.update(ref, patch)
            return patch

        if (
            row.get('status') != 'processing'
            or go_unsealed(row)
            or RETAINED_AT in row
            or is_user_curated(row)
            or observed.get('transcript_segments')
            or observed.get('photos')
        ):
            return 'protected'
        assert_legal_hold_inactive_transaction(tx, client, uid=uid)
        if not recording_sessions_db.delete_expired_shell(client, tx, ref, uid, cid, row, now):
            return 'protected'
        tx.update(
            job_ref,
            {
                **_fenced_finalization_update(now),
                'finalization_outcome': 'audio_never_committed',
                'last_failure_code': 'audio_never_committed',
                'terminal_at': now,
            },
        )
        _record_projection_delta(
            tx, client.collection(FINALIZATION_PROJECTION_COLLECTION), job, leased=-1, completed=1, stale=1
        )
        return 'empty'

    with bump_conversation_epoch(uid, cid, writer=EpochWriter.EMPTY_DELETE):
        outcome = transcript_pointer.run_preloaded_transactional(client, commit)
    if isinstance(outcome, dict):
        observed.update(outcome)
        outcome = 'salvaged'
    if outcome == 'empty':
        stop_quiet_check_for_conversation(uid, cid, firestore_client=client)
        invalidate_people_stats_cache(uid)
    return outcome


def _mark_finalization_retryable_txn(
    transaction: Any,
    job_ref: Any,
    dispatch_generation: int,
    lease_epoch: int,
    failure_code: str,
    now: datetime,
    projection_collection: Any | None = None,
    count_attempt: bool = True,
    ownership_target_id: str | None = None,
) -> bool:
    if not count_attempt and failure_code not in {
        'record_owner_contention',
        'live_episode_notes',
        LIVE_ARCHIVE_UNCOMMITTED,
        FINALIZATION_OWNER_REFUSAL,
    }:
        raise ValueError('only ownership and live content waits may defer without a processing attempt')
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return False
    job = snapshot.to_dict() or {}
    if not _is_current_lease(job, dispatch_generation, lease_epoch):
        return False
    attempt_count = int(job.get('attempt_count') or 0) + int(count_attempt)
    park = failure_code == FINALIZATION_OWNER_REFUSAL and not count_attempt and ownership_target_id is not None
    waiting_for_archive = failure_code == LIVE_ARCHIVE_UNCOMMITTED and not count_attempt
    wait_started = parse_timestamp(job.get('live_archive_wait_started_at')) or now
    retry_after = get_finalization_reconcile_stale_after()
    if park:
        retry_after = OWNERSHIP_RECHECK_INTERVAL
    elif waiting_for_archive:
        remaining = wait_started + LIVE_ARCHIVE_WAIT_LIMIT - now
        retry_after = LIVE_ARCHIVE_SLOW_RECHECK_INTERVAL
        if now < wait_started + LIVE_ARCHIVE_FAST_RECHECK_WINDOW:
            retry_after = LIVE_ARCHIVE_RECHECK_INTERVAL
        if remaining > timedelta(0):
            retry_after = min(retry_after, remaining)
    transaction.update(
        job_ref,
        {
            'status': 'queued',
            'updated_at': now,
            'lease_expires_at': now,
            'attempt_count': attempt_count,
            'reconcile_after_at': now + retry_after,
            'last_failure_code': failure_code,
            # The delivery yielded its lease. Let the explicit due time drive replay.
            **(
                {'dispatch_requested_at': firestore.DELETE_FIELD, 'live_archive_wait_started_at': wait_started}
                if waiting_for_archive
                else {}
            ),
            **({'finalization_waiting_on_owner': ownership_target_id} if park else {}),
            # A deferred delivery did no processing. Refund its durable
            # worker slot too, or the next claim would count it as a killed worker.
            **(
                {'worker_claim_count': max(0, int(job.get('worker_claim_count') or 0) - 1)}
                if not count_attempt and job.get('lease_counts_worker_attempt')
                else {}
            ),
        },
    )
    _record_projection_delta(transaction, projection_collection, job, leased=-1, queued=1)
    return True


def mark_finalization_retryable(
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    failure_code: str = 'processing_failed',
    *,
    firestore_client: Any = None,
    count_attempt: bool = True,
    ownership_target_id: str | None = None,
) -> bool:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = firestore.transactional(_mark_finalization_retryable_txn)
    return transactional(
        transaction,
        _job_ref(client, job_id),
        dispatch_generation,
        lease_epoch,
        failure_code,
        _now(),
        client.collection(FINALIZATION_PROJECTION_COLLECTION),
        count_attempt,
        ownership_target_id,
    )


# Causes that must never buy a delayed second budget: the recovery branch is
# a deliberate immediate-terminal policy ("a retry gives the same answer",
# database/conversation_terminal_title.py SUMMARY_RETRYABLE_FAILURE_CODES), and
# an unidentifiable job must not re-run a budget on garbage.
NEVER_REQUEUE_CAUSES = frozenset({'recovery_structure_unavailable', 'invalid_job', 'deterministic_processing_failed'})


def _grant_finalization_budget_requeue_txn(
    transaction: Any,
    job_ref: Any,
    dispatch_generation: int,
    lease_epoch: int,
    cause: str,
    now: datetime,
    projection_collection: Any | None = None,
) -> str:
    """Grant the single delayed requeue of an attempt-budget-exhausted lease.

    Returns ``'requeued'``, or a refusal code: ``'missing'``, ``'conflict'``
    (fence loss, committed fanout, or a BYOK row — the pusher path dead-letters
    those immediately), ``'not_requeueable'`` (never-requeue cause), or
    ``'already_requeued'``. No enqueue happens here: the row is parked at
    ``now + get_finalization_budget_requeue_delay()`` so the existing replay
    sweep mints the next generation only once the delay has elapsed.
    """
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return 'missing'
    job = snapshot.to_dict() or {}
    if not _is_current_lease(job, dispatch_generation, lease_epoch):
        return 'conflict'
    if job.get('fanout_status') == 'completed':
        # Committed fanout is success; the caller converges via the existing
        # completion paths, exactly as the dead-letter transaction refuses it.
        return 'conflict'
    if bool(job.get('requires_byok')):
        # BYOK execution needs request-scoped keys this grant cannot supply;
        # refusing here keeps every parked-requeued row platform-keyed.
        return 'conflict'
    if cause in NEVER_REQUEUE_CAUSES:
        return 'not_requeueable'
    if int(job.get('budget_requeue_count') or 0) >= 1:
        return 'already_requeued'
    transaction.update(
        job_ref,
        {
            'status': 'queued',
            'updated_at': now,
            'lease_expires_at': now,
            # The exact reset set of the operator manual-replay recipe.
            # worker_claim_count must reset too: a claim computes
            # max(attempt_count, worker_claim_count - 1), so a stale count
            # would re-exhaust the fresh budget on its first claim.
            'attempt_count': 0,
            'worker_claim_count': 0,
            'task_retry_count': 0,
            'budget_requeue_count': int(job.get('budget_requeue_count') or 0) + 1,
            'budget_requeued_at': now,
            'last_failure_code': cause,
            'reconcile_after_at': now + get_finalization_budget_requeue_delay(),
            # dispatch_requested_at is deliberately not written: the replay
            # claim's queued-branch freshness guard skips rows whose dispatch
            # was recently requested, which would only add a bounded extra
            # wait on top of the park.
        },
    )
    _record_projection_delta(transaction, projection_collection, job, leased=-1, queued=1)
    return 'requeued'


def grant_finalization_budget_requeue(
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    cause: str,
    *,
    firestore_client: Any = None,
) -> str:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = firestore.transactional(_grant_finalization_budget_requeue_txn)
    return transactional(
        transaction,
        _job_ref(client, job_id),
        dispatch_generation,
        lease_epoch,
        cause,
        _now(),
        client.collection(FINALIZATION_PROJECTION_COLLECTION),
    )


def _mark_finalization_dead_letter_txn(
    transaction: Any,
    job_ref: Any,
    dispatch_generation: int,
    lease_epoch: int,
    retry_count: int,
    now: datetime,
    conversation_ref_for_job: Callable[[str, str], Any] | None = None,
    projection_collection: Any | None = None,
    failure_code: str = 'final_attempt_failed',
    time_zone_for_uid: Callable[[str], str | None] | None = None,
    calendar_probe: Callable[[Mapping[str, Any]], bool | None] | None = None,
    firestore_client: Any = None,
) -> bool:
    begin_terminal_transaction_attempt()
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return False
    job = snapshot.to_dict() or {}
    if not _is_current_lease(job, dispatch_generation, lease_epoch):
        return False
    if job.get('fanout_status') == 'completed':
        # A committed fanout is successful work even if its worker died before
        # closing the job. The caller must finish it with the same lease fence.
        return False
    return _dead_letter_finalization_job(
        transaction,
        job_ref,
        job,
        retry_count,
        now,
        conversation_ref_for_job,
        projection_collection,
        failure_code,
        time_zone_for_uid,
        calendar_probe,
        firestore_client=firestore_client,
    )


def _dead_letter_finalization_job(
    transaction: Any,
    job_ref: Any,
    job: Mapping[str, Any],
    retry_count: int | None,
    now: datetime,
    conversation_ref_for_job: Callable[[str, str], Any] | None,
    projection_collection: Any | None,
    failure_code: str,
    time_zone_for_uid: Callable[[str], str | None] | None,
    calendar_probe: Callable[[Mapping[str, Any]], bool | None] | None = None,
    firestore_client: Any = None,
) -> bool:
    """Shared terminal write; caller must transactionally fence lease or stale replay."""
    conversation_ref = None
    conversation = None
    uid = job.get('uid')
    conversation_id = job.get('conversation_id')
    if (
        conversation_ref_for_job is not None
        and isinstance(uid, str)
        and uid
        and isinstance(conversation_id, str)
        and conversation_id
    ):
        # Read the bound conversation before the first transaction write. A
        # final worker failure must close its still-current processing
        # generation atomically with dead-lettering the job; otherwise a crash
        # between independent writes strands the customer on processing.
        conversation_ref = conversation_ref_for_job(uid, conversation_id)
        conversation_snapshot = conversation_ref.get(transaction=transaction)
        conversation = conversation_snapshot.to_dict() if getattr(conversation_snapshot, 'exists', False) else None
    conversation_updates: dict[str, Any] | None = None
    if (
        conversation_ref is not None
        and isinstance(uid, str)
        and isinstance(conversation, Mapping)
        and python_owns_finalization(conversation)
        and conversation.get('status') in {'processing', 'completed'}
        and not conversation.get('discarded')
        and conversation.get('finalization_job_id') == job_ref.id
        and conversation.get('finalization_revision') == job.get('finalization_revision')
    ):
        from database import processing_attention

        attention = None
        if conversation.get('status') == 'processing':
            conversation_updates = dead_letter_conversation_updates(
                uid, conversation, conversation_ref, transaction, failure_code, time_zone_for_uid, calendar_probe
            )
            attention = processing_attention.read_for_creation(transaction, conversation_ref, conversation)
        refusals = failure_code, job.get('privacy_outcome'), job.get('last_failure_code')
        # Last reads: enlist Finish's own job before either terminal. A transient failure leaves replay in charge.
        if (
            kill_switch('FINALIZATION_DEAD_LETTER_AUDIO_HANDOFF_ENABLED')
            and not job.get('requires_byok')
            and BATCH_PRIVACY_BLOCKED not in (*refusals, conversation.get('finalization_failure_code'))
            and not (conversation_updates or {}).get('discarded')
            and server_batch.has_audio(conversation)
            and capture_allowed(conversation, conversation)
            and not is_relevance_discarded(conversation)
            and not empty_transcription.terminal(conversation)
            and not capture_end.units_landed(conversation)
            and RETAINED_AT not in conversation
            and not (conversation.get(GO_SESSION_BINDING) or conversation.get('sync_merged_into'))
            and not conversations_db.is_soft_deleted(conversation)
        ):
            try:
                register = sealed_native_registration(firestore_client, uid, conversation_id, closing_capture=False)
                registered = register(transaction, {**conversation, 'id': conversation_id})
                if registered and conversation.get('recording') and conversation_updates is not None:
                    # Settled as an ordinary Finish: a failed recording would close the cards its words belong to.
                    settled = {'finalization_status': 'completed', 'summary_retryable': False}
                    conversation_updates, attention = conversation_updates | settled, None
            except BatchPrivacyBlocked:
                pass  # A refusal is terminal. Never retry a denied registration.
        if attention is not None and conversation_updates is not None:
            processing_attention.create_in_transaction(
                transaction,
                uid,
                conversation_ref,
                dict(conversation),
                conversation_updates,
                failure_code,
                now,
                missing_ref=attention,
            )
    attempts = max(int(job.get('attempt_count') or 0), retry_count or 0)
    transaction.update(
        job_ref,
        {
            'status': 'dead_letter',
            'updated_at': now,
            'terminal_at': now,
            'expires_at': now + FINALIZATION_HISTORY_TTL,
            'terminal_outcome': 'failure',
            'lease_expires_at': now,
            'reconcile_after_at': firestore.DELETE_FIELD,
            # A sweep retiring a queued job did not make another attempt.
            **({'task_retry_count': retry_count, 'attempt_count': attempts} if retry_count is not None else {}),
            'last_failure_code': failure_code,
        },
    )
    if failure_code != 'recovery_structure_unavailable':
        stage_queue_rows(transaction, 'finalization_dead_letters', 'parked')
    _record_projection_delta(
        transaction, projection_collection, job, **{str(job['status']): -1, 'dead_letter': 1, 'failure': 1}
    )
    if conversation_updates is not None:
        transaction.update(conversation_ref, conversation_updates)
    return True


@refresh_terminal_visibility_after_commit
def mark_finalization_dead_letter(
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    retry_count: int,
    *,
    failure_code: str = 'final_attempt_failed',
    firestore_client: Any = None,
) -> bool:
    client = _client(firestore_client)
    # Provider IO must not consume the Firestore transaction's deadline/retries.
    job_snapshot = _job_ref(client, job_id).get()
    job = job_snapshot.to_dict() or {} if job_snapshot.exists else {}
    calendar_probe = None
    if _is_current_lease(job, dispatch_generation, lease_epoch) and job.get('uid') and job.get('conversation_id'):
        row_snapshot = _conversation_ref(client, job['uid'], job['conversation_id']).get()
        if row_snapshot.exists:
            calendar_probe = prepare_calendar_probe(job['uid'], row_snapshot.to_dict() or {})
    transaction = client.transaction()
    transactional = track_queue_transaction(firestore.transactional)(_mark_finalization_dead_letter_txn)
    with terminal_title_drop_after_commit(publish_terminal_title_drops):
        closed = transactional(
            transaction,
            _job_ref(client, job_id),
            dispatch_generation,
            lease_epoch,
            retry_count,
            _now(),
            lambda uid, conversation_id: _conversation_ref(client, uid, conversation_id),
            client.collection(FINALIZATION_PROJECTION_COLLECTION),
            failure_code,
            lambda uid: user_time_zone(client, uid),
            calendar_probe,
            client,
        )
    if closed:
        stop_quiet_checks_for_job(job_id, firestore_client=client)
    return closed


def _terminalize_exhausted_requeued_job_txn(
    transaction: Any,
    job_ref: Any,
    expected_status: str,
    expected_dispatch_generation: int,
    expected_lease_epoch: int,
    failure_code: str,
    now: datetime,
    conversation_ref_for_job: Callable[[str, str], Any] | None = None,
    projection_collection: Any | None = None,
    time_zone_for_uid: Callable[[str], str | None] | None = None,
    firestore_client: Any = None,
) -> bool:
    """Terminalize exactly the scanned requeue-exhausted queued row.

    The delivery-independent close of the silent tail: a queued job whose
    second attempt budget burned with no final worker delivery. Fenced on the
    scanned snapshot (status / dispatch generation / lease epoch, the pattern
    of ``_abandon_byok_finalization_job_txn``): only a ``queued`` row is
    terminalized — a leased row still belongs to a live or expirable worker
    and is left to the claim paths. The terminal write and the bound
    conversation close reuse the exact field set and helpers of
    ``_mark_finalization_dead_letter_txn``.
    """
    begin_terminal_transaction_attempt()
    del expected_status  # the CAS below only ever admits 'queued'; kept for call-site parity
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return False
    job = snapshot.to_dict() or {}
    if not python_owns_finalization(job) or str(job.get('status') or '') != 'queued':
        return False
    if job.get('finalization_waiting_on_owner'):
        # The row may have parked since the sweep read its candidate snapshot.
        return False
    if int(job.get('dispatch_generation') or 1) != expected_dispatch_generation:
        return False
    if int(job.get('lease_epoch') or 0) != expected_lease_epoch:
        return False
    if job.get('fanout_status') == 'completed':
        # Committed fanout is successful work; the replay/claim paths converge
        # it instead of dead-lettering, exactly as the dead-letter transaction.
        return False
    return _dead_letter_finalization_job(
        transaction,
        job_ref,
        job,
        None,
        now,
        conversation_ref_for_job,
        projection_collection,
        failure_code,
        time_zone_for_uid,
        firestore_client=firestore_client,
    )


def terminalize_exhausted_requeued_job(
    job_id: str,
    *,
    expected_status: str,
    expected_dispatch_generation: int,
    expected_lease_epoch: int,
    failure_code: str = 'final_attempt_failed',
    firestore_client: Any = None,
) -> bool:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = track_queue_transaction(firestore.transactional)(_terminalize_exhausted_requeued_job_txn)
    with terminal_title_drop_after_commit(publish_terminal_title_drops):
        closed = transactional(
            transaction,
            _job_ref(client, job_id),
            expected_status,
            expected_dispatch_generation,
            expected_lease_epoch,
            failure_code,
            _now(),
            lambda uid, conversation_id: _conversation_ref(client, uid, conversation_id),
            client.collection(FINALIZATION_PROJECTION_COLLECTION),
            lambda uid: user_time_zone(client, uid),
            client,
        )
    if closed:
        stop_quiet_checks_for_job(job_id, firestore_client=client)
    return closed


def get_finalization_job(job_id: str, *, firestore_client: Any = None) -> dict[str, Any] | None:
    snapshot = _job_ref(_client(firestore_client), job_id).get()
    if not getattr(snapshot, 'exists', False):
        return None
    return snapshot.to_dict() or {}


def _record_meeting_receipt_txn(
    transaction: Any,
    conversation_ref: Any,
    jobs_collection: Any,
    uid: str,
    conversation_id: str,
    finalization_job_id: str | None,
    eligible: bool,
    reason: str,
    duration_s: float,
    dedup_speech_s: float,
    now: datetime,
    *,
    account_deletion_ref: Any | None = None,
) -> dict[str, Any]:
    """Create the finalization-job receipt once and project its verdict to the conversation."""
    conversation_snapshot = conversation_ref.get(transaction=transaction)
    if not getattr(conversation_snapshot, 'exists', False):
        return {'status': 'missing'}
    conversation = conversation_snapshot.to_dict() or {}
    if not python_owns_finalization(conversation):
        return {'status': 'fenced'}
    if account_deletion_ref is not None:
        marker = account_deletion_ref.get(transaction=transaction)
        deletion_status = normalize_account_deletion_status(
            marker_exists=bool(marker.exists),
            raw_status=(marker.to_dict() or {}).get('wipe_status'),
        )
        if account_deletion_blocks_access(deletion_status):
            return {'status': 'fenced'}
    existing_job_id = conversation.get('finalization_job_id')
    job_id = (
        finalization_job_id
        if isinstance(finalization_job_id, str) and finalization_job_id
        else (
            existing_job_id
            if isinstance(existing_job_id, str) and existing_job_id
            else _job_id(uid, conversation_id, int(conversation.get('finalization_revision') or 0) + 1)
        )
    )
    job_ref = jobs_collection.document(job_id)
    job_snapshot = job_ref.get(transaction=transaction)
    job = (job_snapshot.to_dict() or {}) if getattr(job_snapshot, 'exists', False) else {}
    if not python_owns_finalization(job):
        return {'status': 'fenced'}
    if job and (job.get('uid') != uid or job.get('conversation_id') != conversation_id):
        return {'status': 'identity_mismatch'}

    receipt = {
        'meeting_receipt_schema_version': MEETING_RECEIPT_SCHEMA_VERSION,
        'meeting_treatment_eligible': eligible,
        'meeting_treatment_reason': reason,
        'meeting_duration_s': duration_s,
        'meeting_dedup_speech_s': dedup_speech_s,
        'meeting_receipt_created_at': now,
        'meeting_receipt_updated_at': now,
        'meeting_receipt_reconcile_after_at': now + MEETING_RECEIPT_RECONCILE_AFTER,
        'meeting_receipt_intent_id': None,
        'meeting_receipt_intent_persisted_at': None,
        'meeting_receipt_materialized_at': None,
    }
    if job.get('meeting_receipt_schema_version') == MEETING_RECEIPT_SCHEMA_VERSION:
        receipt = {
            key: job.get(key)
            for key in (
                'meeting_receipt_schema_version',
                'meeting_treatment_eligible',
                'meeting_treatment_reason',
                'meeting_duration_s',
                'meeting_dedup_speech_s',
                'meeting_receipt_created_at',
                'meeting_receipt_updated_at',
                'meeting_receipt_reconcile_after_at',
                'meeting_receipt_intent_id',
                'meeting_receipt_intent_persisted_at',
                'meeting_receipt_materialized_at',
            )
            if key in job
        }
    elif job:
        transaction.update(job_ref, receipt)
    else:
        revision = int(conversation.get('finalization_revision') or 0) + 1
        transaction.set(
            job_ref,
            {
                'schema_version': 1,
                'uid': uid,
                'conversation_id': conversation_id,
                'finalization_revision': revision,
                'status': 'completed',
                'requires_byok': False,
                'processing_trigger': ProcessingTrigger.CAPTURE_END.value,
                'force_process': False,
                'fanout_key': f'conversation:{conversation_id}:finalization',
                'fanout_status': 'completed',
                'fanout_completed_at': now,
                'finalization_outcome': 'success',
                'terminal_outcome': 'success',
                'terminal_at': now,
                'expires_at': now + FINALIZATION_HISTORY_TTL,
                'dispatch_generation': 1,
                'attempt_count': 1,
                'task_retry_count': 0,
                'created_at': now,
                'updated_at': now,
                **receipt,
            },
        )

    conversation_updates = {
        'finalization_job_id': job_id,
        'meeting_treatment_eligible': bool(receipt['meeting_treatment_eligible']),
        'meeting_treatment_reason': receipt['meeting_treatment_reason'],
        'meeting_duration_s': receipt['meeting_duration_s'],
        'meeting_dedup_speech_s': receipt['meeting_dedup_speech_s'],
    }
    if not existing_job_id:
        conversation_updates['finalization_revision'] = int(conversation.get('finalization_revision') or 0) + 1
        conversation_updates['finalization_status'] = 'completed'
    transaction.update(conversation_ref, conversation_updates)
    return {'status': 'recorded', 'job_id': job_id, **receipt}


def record_meeting_receipt(
    uid: str,
    conversation_id: str,
    *,
    finalization_job_id: str | None,
    eligible: bool,
    reason: str,
    duration_s: float,
    dedup_speech_s: float,
    firestore_client: Any = None,
) -> dict[str, Any]:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = firestore.transactional(_record_meeting_receipt_txn)
    result = transactional(
        transaction,
        _conversation_ref(client, uid, conversation_id),
        client.collection(FINALIZATION_JOBS_COLLECTION),
        uid,
        conversation_id,
        finalization_job_id,
        eligible,
        reason,
        duration_s,
        dedup_speech_s,
        _now(),
        account_deletion_ref=client.collection('account_deletions').document(uid),
    )
    if result['status'] == 'recorded':
        stop_quiet_check_for_conversation(uid, conversation_id, firestore_client=client)
    return result


def mark_meeting_receipt_intent_persisted(job_id: str, intent_id: str, *, firestore_client: Any = None) -> bool:
    client = _client(firestore_client)
    job_ref = _job_ref(client, job_id)
    transaction = client.transaction()

    @firestore.transactional
    def apply(write_transaction: Any) -> bool:
        snapshot = job_ref.get(transaction=write_transaction)
        if not getattr(snapshot, 'exists', False):
            return False
        job = snapshot.to_dict() or {}
        existing = job.get('meeting_receipt_intent_id')
        if isinstance(existing, str):
            return existing == intent_id
        now = _now()
        write_transaction.update(
            job_ref,
            {
                'meeting_receipt_intent_id': intent_id,
                'meeting_receipt_intent_persisted_at': now,
                'meeting_receipt_updated_at': now,
            },
        )
        return True

    return apply(transaction)


def mark_meeting_receipt_materialized(
    uid: str,
    conversation_id: str,
    intent_id: str,
    *,
    materialized_at: datetime,
    firestore_client: Any = None,
) -> bool:
    client = _client(firestore_client)
    conversation_ref = _conversation_ref(client, uid, conversation_id)
    transaction = client.transaction()

    @firestore.transactional
    def apply(write_transaction: Any) -> bool:
        conversation_snapshot = conversation_ref.get(transaction=write_transaction)
        if not getattr(conversation_snapshot, 'exists', False):
            return False
        job_id = (conversation_snapshot.to_dict() or {}).get('finalization_job_id')
        if not isinstance(job_id, str) or not job_id:
            return False
        job_ref = _job_ref(client, job_id)
        job_snapshot = job_ref.get(transaction=write_transaction)
        if not getattr(job_snapshot, 'exists', False):
            return False
        job = job_snapshot.to_dict() or {}
        if job.get('meeting_receipt_intent_id') != intent_id:
            return False
        if job.get('meeting_receipt_materialized_at') is None:
            write_transaction.update(
                job_ref,
                {
                    'meeting_receipt_materialized_at': materialized_at,
                    'meeting_receipt_updated_at': materialized_at,
                },
            )
        return True

    return apply(transaction)


def get_meeting_receipt_reconcile_candidates(
    *, limit: int = 100, now: datetime | None = None, firestore_client: Any = None
) -> list[dict[str, Any]]:
    """Return eligible receipts old enough to repair and still missing an intent id."""
    client = _client(firestore_client)
    cutoff = now or _now()
    query = MEETING_RECEIPTS_DUE_QUERY.build(
        client.collection(FINALIZATION_JOBS_COLLECTION),
        {
            'meeting_treatment_eligible': True,
            'meeting_receipt_intent_id': None,
            'meeting_receipt_reconcile_after_at': cutoff,
        },
        field_filter_factory=FieldFilter,
    )
    query = query.limit(max(1, min(limit, 100)))
    candidates: list[dict[str, Any]] = []
    for snapshot in query.stream():
        job = snapshot.to_dict() or {}
        candidates.append(job | {'job_id': snapshot.id})
    return candidates


def get_meeting_receipt_backfill_candidates(
    *,
    limit: int = 100,
    max_scan: int = 2000,
    resume_after_path: str | None = None,
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Scan completed conversations fairly for legacy desktop meetings without receipts."""
    client = _client(firestore_client)
    page_size = max(1, min(limit, 100))
    collected: list[dict[str, Any]] = []
    scanned = 0
    last_path: str | None = None
    exhausted = False
    cursor_snapshot: Any = None
    if resume_after_path:
        fetched = client.document(resume_after_path).get()
        if getattr(fetched, 'exists', False):
            cursor_snapshot = fetched

    while len(collected) < limit and scanned < max_scan:
        query = client.collection_group(CONVERSATIONS_COLLECTION).where(
            filter=firestore.FieldFilter('status', '==', 'completed')
        )
        query = query.limit(page_size)
        if cursor_snapshot is not None:
            query = query.start_after(cursor_snapshot)
        page = list(query.stream())
        if not page:
            exhausted = True
            break
        for snapshot in page:
            scanned += 1
            if scanned > max_scan:
                break
            last_path = snapshot.reference.path
            uid = uid_from_conversation_path(snapshot.reference.path)
            if uid is None:
                continue
            data = snapshot.to_dict() or {}
            external_data = data.get('external_data') or {}
            source = data.get('source')
            source = getattr(source, 'value', source)
            if (
                source != 'desktop'
                or not isinstance(external_data, Mapping)
                or external_data.get('conversation_role') != 'meeting'
                or data.get('meeting_treatment_reason')
            ):
                continue
            collected.append({'uid': uid, 'conversation_id': snapshot.id, 'conversation': data | {'id': snapshot.id}})
            if len(collected) >= limit:
                break
        if scanned > max_scan:
            break
        if len(page) < page_size:
            exhausted = True
            break
        cursor_snapshot = page[-1]

    return {
        'candidates': collected,
        'resume_after_path': None if exhausted else last_path,
        'exhausted': exhausted,
    }


def _claim_finalization_replay_txn(
    transaction: Any,
    job_ref: Any,
    stale_after: timedelta,
    now: datetime,
    projection_collection: Any | None = None,
    byok_only: bool = False,
    conversation_ref_for_job: Callable[[str, str], Any] | None = None,
    max_attempts: int | None = None,
    time_zone_for_uid: Callable[[str], str | None] | None = None,
    terminal_owner_allowed: Callable[[Any, Mapping[str, Any]], bool] | None = None,
    firestore_client: Any = None,
) -> FinalizationIntent:
    begin_terminal_transaction_attempt()
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return {
            'job_id': None,
            'status': 'missing',
            'dispatch_generation': None,
            'requires_byok': False,
            'fanout_key': None,
            'created': False,
        }
    job = snapshot.to_dict() or {}
    if not python_owns_finalization(job):
        return _no_finalization_intent(FINALIZATION_OWNER_REFUSAL)
    status = str(job.get('status') or '')
    if byok_only and not job.get('requires_byok'):
        return _intent_from_job(job_ref.id, job)
    if status == 'blocked_byok' or status in TERMINAL_JOB_STATUSES:
        if 'reconcile_after_at' in job:
            transaction.update(job_ref, {'reconcile_after_at': firestore.DELETE_FIELD, 'updated_at': now})
        return _intent_from_job(job_ref.id, job)
    if job.get('sync_revision_waiting') and status == 'queued':
        started = parse_timestamp(job.get('sync_revision_wait_started_at'))
        if started is not None and now >= started + timedelta(seconds=SYNC_REVISION_MAX_WAIT_SECONDS):
            update = _fenced_finalization_update(now)
            update['last_failure_code'] = 'sync_revision_wait_exhausted'
            transaction.update(job_ref, update)
            _record_projection_delta(transaction, projection_collection, job, queued=-1, completed=1, stale=1)
            logging.getLogger(__name__).info(
                'event=finalization_persistence_fence outcome=terminal reason=sync_revision_wait_exhausted'
            )
            return _intent_from_job(job_ref.id, {**job, **update})
        # Re-observe the revision transactionally. Changes while queued restart
        # the quiet window but cannot extend the absolute wait budget.
        if conversation_ref_for_job is not None:
            row = (
                conversation_ref_for_job(job['uid'], job['conversation_id']).get(transaction=transaction).to_dict()
                or {}
            )
            revision = int(row.get('sync_content_revision') or 0)
            if revision != job.get('sync_revision_observed'):
                due = now + timedelta(seconds=SYNC_REVISION_QUIET_SECONDS)
                transaction.update(
                    job_ref,
                    {
                        'sync_revision_observed': revision,
                        'sync_revision_not_before': due,
                        'reconcile_after_at': due,
                        'updated_at': now,
                    },
                )
                return _intent_from_job(job_ref.id, job)
        not_before = parse_timestamp(job.get('sync_revision_not_before'))
        if not_before is not None and now < not_before:
            return _intent_from_job(job_ref.id, job)
    if status == 'leased':
        lease_expires_at = job.get('lease_expires_at')
        if bool(job.get('requires_byok')) and not isinstance(lease_expires_at, datetime):
            return _intent_from_job(job_ref.id, job)
        if isinstance(lease_expires_at, datetime) and lease_expires_at > now:
            return _intent_from_job(job_ref.id, job)
    if status == 'queued':
        if job.get('last_failure_code') == LIVE_ARCHIVE_UNCOMMITTED:
            due = parse_timestamp(job.get('reconcile_after_at'))
            if due is not None and now < due:
                return _intent_from_job(job_ref.id, job)
        dispatch_requested_at = job.get('dispatch_requested_at')
        if job.get('requires_byok'):
            activity = [
                job.get(field) for field in ('updated_at', 'last_byok_resume_at', 'dispatch_requested_at', 'created_at')
            ]
            activity = [value for value in activity if isinstance(value, datetime)]
            if not activity:
                return _intent_from_job(job_ref.id, job)
            dispatch_requested_at = max(activity)
        if isinstance(dispatch_requested_at, datetime) and dispatch_requested_at > now - stale_after:
            return _intent_from_job(job_ref.id, job)
    if status not in ('queued', 'leased'):
        return _intent_from_job(job_ref.id, job)

    ownership_target_id = job.get('finalization_waiting_on_owner')
    if ownership_target_id:
        due = parse_timestamp(job.get('reconcile_after_at'))
        if (due is not None and now < due) or conversation_ref_for_job is None:
            return _intent_from_job(job_ref.id, job)
        survivor = conversation_ref_for_job(job['uid'], ownership_target_id).get(transaction=transaction).to_dict()
        if survivor is not None and not python_owns_finalization(survivor):
            transaction.update(job_ref, {'reconcile_after_at': now + OWNERSHIP_RECHECK_INTERVAL})
            return _intent_from_job(job_ref.id, job)
    clear_wait = {'finalization_waiting_on_owner': firestore.DELETE_FIELD} if ownership_target_id else {}

    if job.get('requires_byok'):
        transaction.update(
            job_ref,
            {
                'status': 'blocked_byok',
                'blocked_byok_at': now,
                'byok_last_activity_at': _job_last_activity_at(job),
                'updated_at': now,
                'lease_epoch': int(job.get('lease_epoch') or 0) + 1,
                'lease_expires_at': firestore.DELETE_FIELD,
                'reconcile_after_at': firestore.DELETE_FIELD,
                **clear_wait,
            },
        )
        _record_projection_delta(transaction, projection_collection, job, **{status: -1, 'blocked_byok': 1})
        job['status'] = 'blocked_byok'
        return _intent_from_job(job_ref.id, job)

    # Reconciliation does not consume worker claims. Only accepted worker
    # leases do; duplicates, dispatch failures, pusher handoffs, and explicit
    # content/owner deferrals do not manufacture failed processing attempts.
    # Match the worker pre-check conservatively: discount the latest claim.
    failed_attempts = max(int(job.get('attempt_count') or 0), int(job.get('worker_claim_count') or 0) - 1)
    if (
        max_attempts is not None
        and failed_attempts >= max_attempts
        and job.get('fanout_status') != 'completed'
        and (terminal_owner_allowed is None or terminal_owner_allowed(transaction, job))
    ):
        _dead_letter_finalization_job(
            transaction,
            job_ref,
            job,
            failed_attempts,
            now,
            conversation_ref_for_job,
            projection_collection,
            'durable_attempts_exhausted',
            time_zone_for_uid,
            firestore_client=firestore_client,
        )
        return _intent_from_job(job_ref.id, {**job, 'status': 'dead_letter'}, created=True)

    lease_epoch = int(job.get('lease_epoch') or 0)
    unclaimed_dispatches = (
        int(job.get('replay_dispatches_without_claim') or 0)
        if job.get('replay_observed_lease_epoch') == lease_epoch
        else 0
    )
    if unclaimed_dispatches >= MAX_UNCLAIMED_REPLAY_DISPATCHES:
        # Do not manufacture a processing failure, cancel an accepted task, or
        # invalidate its generation. An eventual accepted lease restores its
        # own due marker and advances the epoch, resetting this budget.
        intent = _intent_from_job(job_ref.id, job)
        if not isinstance(job.get('replay_dispatch_suspended_at'), datetime):
            transaction.update(
                job_ref,
                {
                    'reconcile_after_at': firestore.DELETE_FIELD,
                    'replay_dispatch_suspended_at': now,
                    'updated_at': now,
                },
            )
            intent['replay_dispatch_exhausted'] = True
        return intent

    generation = int(job.get('dispatch_generation') or 1) + 1
    transaction.update(
        job_ref,
        {
            'status': 'queued',
            'dispatch_generation': generation,
            'sync_revision_waiting': False,
            'dispatch_requested_at': now,
            'updated_at': now,
            'lease_expires_at': now,
            'reconcile_after_at': now + stale_after,
            'replay_dispatches_without_claim': unclaimed_dispatches + 1,
            'replay_observed_lease_epoch': lease_epoch,
            'replay_dispatch_suspended_at': firestore.DELETE_FIELD,
            **clear_wait,
        },
    )
    if status == 'leased':
        _record_projection_delta(transaction, projection_collection, job, leased=-1, queued=1)
    job['status'] = 'queued'
    job['dispatch_generation'] = generation
    # Only the transaction that minted this generation should enqueue it.
    # A concurrent reconciler that observes its fresh queued row must not
    # report another dispatch of the same named Cloud Task.
    return _intent_from_job(job_ref.id, job, created=True)


def _replay_terminal_owner_allowed(transaction: Any, job: Mapping[str, Any], client: Any) -> bool:
    """Retain worker admission fences before replay writes account-owned data."""
    uid = job.get('uid')
    if not isinstance(uid, str) or not uid:
        # No account binding can be formed. The shared writer closes only the
        # job in this case; malformed jobs must not replay forever.
        return True
    marker = client.collection('account_deletions').document(uid).get(transaction=transaction)
    deletion_status = normalize_account_deletion_status(
        marker_exists=bool(marker.exists), raw_status=(marker.to_dict() or {}).get('wipe_status')
    )
    if account_deletion_blocks_access(deletion_status):
        return False
    if cutover_enforcement_enabled():
        try:
            record = account_cutover_db.get_account_cutover_record(
                uid, firestore_client=client, transaction=transaction
            )
        except MalformedDocError:
            return False
        if background_job_should_skip_account(record):
            return False
    return True


def claim_finalization_replay(
    job_id: str,
    *,
    stale_after: timedelta,
    firestore_client: Any = None,
    byok_only: bool = False,
    max_attempts: int | None = None,
) -> FinalizationIntent:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = track_queue_transaction(firestore.transactional)(_claim_finalization_replay_txn)
    with terminal_title_drop_after_commit(publish_terminal_title_drops):
        intent = transactional(
            transaction,
            _job_ref(client, job_id),
            stale_after,
            _now(),
            client.collection(FINALIZATION_PROJECTION_COLLECTION),
            byok_only,
            lambda uid, cid: _conversation_ref(client, uid, cid),
            max_attempts,
            lambda uid: user_time_zone(client, uid),
            lambda txn, job: _replay_terminal_owner_allowed(txn, job, client),
            client,
        )
    if intent['created'] and intent['status'] == 'dead_letter':
        stop_quiet_checks_for_job(job_id, firestore_client=client)
    return intent


def recover_stranded_byok_jobs(*, limit: int = 50, firestore_client: Any = None) -> dict[str, int]:
    """Rotate through at most 50 rows per active status in creation-time order.

    The candidate-query lever adds ``requires_byok == True`` before the page
    cap; otherwise retain the existing all-payer age query. Persisted CAS cursors prevent a stable non-BYOK prefix from starving legacy
    rows. Candidate reads are advisory; each reclaim rereads ownership inside a
    transaction. Failed rows are revisited on the next rotation.
    """
    client = _client(firestore_client)
    collection = client.collection(FINALIZATION_JOBS_COLLECTION)
    page_size = max(1, min(limit, 50))
    result = {'scanned': 0, 'blocked': 0, 'errors': 0}
    candidate_queries = _candidate_queries_enabled()
    for status in ('queued', 'leased'):
        state_ref = client.collection(STALE_PROCESSING_SWEEP_STATE_COLLECTION).document(f'byok_reclaim_{status}')
        state = state_ref.get().to_dict() or {}
        if candidate_queries:
            query = FINALIZATION_BYOK_RECLAIM_QUERY.build(
                collection, {'status': status, 'requires_byok': True}, field_filter_factory=FieldFilter
            ).order_by('created_at')
        else:
            query = FINALIZATION_OLDEST_NONTERMINAL_QUERY.build(
                collection, {'status': status}, field_filter_factory=FieldFilter
            ).order_by('created_at')
        path = state.get('resume_after_path')
        if isinstance(path, str) and path.startswith(FINALIZATION_JOBS_COLLECTION + '/'):
            cursor = client.document(path).get()
            if cursor.exists and isinstance((cursor.to_dict() or {}).get('created_at'), datetime):
                query = query.start_after(cursor)
        snapshots = list(query.limit(page_size).stream())
        for snapshot in snapshots:
            result['scanned'] += 1
            if not (snapshot.to_dict() or {}).get('requires_byok'):
                continue
            try:
                intent = claim_finalization_replay(
                    snapshot.id,
                    stale_after=get_finalization_reconcile_stale_after(),
                    firestore_client=client,
                    byok_only=True,
                )
                if intent['status'] == 'blocked_byok':
                    result['blocked'] += 1
            except Exception:
                result['errors'] += 1
        next_path = snapshots[-1].reference.path if len(snapshots) == page_size else None
        firestore.transactional(_advance_stale_processing_sweep_cursor_txn)(
            client.transaction(), state_ref, int(state.get('generation', 0)), next_path, _now()
        )
    return result


def _advance_finalization_replay_cursor_txn(
    transaction: Any, ref: Any, generation: int, cursor: dict[str, Any] | None
) -> bool:
    state = ref.get(transaction=transaction).to_dict() or {}
    if int(state.get('generation', 0)) != generation:
        return False
    transaction.set(ref, {'generation': generation + 1, 'cursor': cursor, 'updated_at': _now()})
    return True


def get_finalization_replay_candidates(*, limit: int = 100, firestore_client: Any = None) -> list[dict[str, Any]]:
    """Rotate a bounded due page even when every selected worker fails to advance.

    Persist the original ordered values, not a document snapshot re-read after
    mutation. A repaired/deleted last row must not rewind or skip the next page.
    Freeze each sweep cutoff so recurring successors cannot keep the window
    full forever. CAS fences competing scans. A crash after reservation delays
    these rows until bounded wrap; it never removes the durable obligation.
    """
    client = _client(firestore_client)
    try:
        safe_limit = max(1, min(int(limit), 2000))
    except (ValueError, TypeError):
        safe_limit = 100
    state_ref = client.collection('conversation_recovery_state').document('finalization_replay')
    state = state_ref.get().to_dict() or {}
    cursor = state.get('cursor')
    cutoff = cursor.get('cutoff') if isinstance(cursor, dict) else None
    if not isinstance(cutoff, datetime):
        cutoff = _now()
    query = (
        client.collection(FINALIZATION_JOBS_COLLECTION)
        .where('reconcile_after_at', '<=', cutoff)
        .order_by('reconcile_after_at')
        .order_by('__name__')
    )
    # The SDK only adds implicit name ordering for snapshot cursors. With a
    # value dict it silently drops name unless that order is explicit.
    if (
        isinstance(cursor, dict)
        and isinstance(cursor.get('reconcile_after_at'), datetime)
        and isinstance(cursor.get('job_id'), str)
    ):
        query = query.start_after(
            {
                'reconcile_after_at': cursor['reconcile_after_at'],
                '__name__': client.collection(FINALIZATION_JOBS_COLLECTION).document(cursor['job_id']),
            }
        )
    snapshots = list(query.limit(safe_limit).stream())
    next_cursor = None
    if len(snapshots) == safe_limit:
        last = snapshots[-1]
        next_cursor = {
            'reconcile_after_at': (last.to_dict() or {})['reconcile_after_at'],
            'job_id': last.id,
            'cutoff': cutoff,
        }
    firestore.transactional(_advance_finalization_replay_cursor_txn)(
        client.transaction(), state_ref, int(state.get('generation', 0)), next_cursor
    )
    logging.getLogger(__name__).info(
        'event=finalization_replay_page project=%s database=%s selected=%s quiet=%s resumed=%s',
        getattr(client, 'project', 'injected'),
        getattr(client, '_database', '(default)'),
        len(snapshots),
        sum((snapshot.to_dict() or {}).get('kind') == 'listen_quiet_check' for snapshot in snapshots),
        bool(cursor),
    )
    return [
        row | {'job_id': snapshot.id}
        for snapshot in snapshots
        if python_owns_finalization(row := snapshot.to_dict() or {})
    ]


def get_finalization_replay_oldest_overdue_age_seconds(*, firestore_client: Any = None) -> float:
    """Measure the true head independently of the rotating replay window."""
    now = _now()
    query = (
        _client(firestore_client)
        .collection(FINALIZATION_JOBS_COLLECTION)
        .where('reconcile_after_at', '<=', now)
        .order_by('reconcile_after_at')
        .limit(1)
    )
    for snapshot in query.stream():
        return max(0.0, (now - (snapshot.to_dict() or {})['reconcile_after_at']).total_seconds())
    return 0.0


def defer_finalization_replay(candidate: dict[str, Any], *, firestore_client: Any = None) -> bool:
    """Back off only the exact overdue snapshot that failed to make progress."""
    client = _client(firestore_client)
    ref = client.collection(FINALIZATION_JOBS_COLLECTION).document(candidate['job_id'])

    @firestore.transactional
    def defer(transaction: Any) -> bool:
        current = ref.get(transaction=transaction).to_dict() or {}
        if not python_owns_finalization(current):
            return False
        now = _now()
        due = current.get('reconcile_after_at')
        if not isinstance(due, datetime) or due > now:
            return False
        if any(
            current.get(key) != candidate.get(key) for key in ('status', 'dispatch_generation', 'reconcile_after_at')
        ):
            return False
        updates: dict[str, Any] = {'reconcile_after_at': now + timedelta(seconds=60), 'updated_at': now}
        if current.get('kind') != 'listen_quiet_check' and (
            current.get('status') in TERMINAL_JOB_STATUSES or current.get('status') == 'blocked_byok'
        ):
            updates['reconcile_after_at'] = firestore.DELETE_FIELD
        transaction.update(ref, updates)
        return True

    return defer(transaction_with_safe_rollback(client.transaction()))


def get_stale_processing_orphan_candidates(
    *,
    stale_after: timedelta,
    limit: int = 100,
    max_scan: int = 2000,
    resume_after_path: str | None = None,
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Return a bounded window of processing orphans, including terminal-job rows.

    Only Python-owned, non-deferred rows with no job or a terminal job qualify.
    Use the server's processing_admitted_at fence, never caller-controlled created_at.
    Skip fresh admissions and return stale ones with legacy=False for one terminal.
    A missing admission stamp means legacy=True. Stamp the fence on first sight
    before considering that row for terminalization.

    The cross-user sweep is a single-equality ``collection_group`` query on
    ``status == 'processing'``. A single-field equality query is served by
    Firestore's automatic single-field index, so no composite index is registered
    or deployed and the query is deliberately not collection-scoped. Because
    client-side exclusion (deferred / durable-job-owned / fresh / legacy) happens
    after the page cap, the sweep pages with a ``start_after`` cursor so a stable
    first page of excluded rows cannot starve a later eligible orphan.

    Eventual discovery is guaranteed by a **persisted, rotated sweep cursor**.
    Each invocation resumes from ``resume_after_path`` (the last-examined row) and
    examines at most ``max_scan`` rows; when the collection is exhausted the
    cursor wraps (``exhausted=True``), so a stable excluded prefix larger than any
    per-invocation bound cannot permanently hide a later orphan — repeated bounded
    sweeps cover the whole collection. The caller persists ``resume_after_path``
    (or ``None`` once ``exhausted``) between invocations.

    Returns ``{'candidates', 'resume_after_path', 'exhausted'}``.
    """
    client = _client(firestore_client)
    cutoff = _now() - stale_after
    try:
        safe_limit = max(1, min(int(limit), 500))
    except (ValueError, TypeError):
        safe_limit = 100
    try:
        safe_max_scan = max(1, min(int(max_scan), 10000))
    except (ValueError, TypeError):
        safe_max_scan = 2000
    page_size = max(1, min(safe_limit, 100))
    collected: list[dict[str, Any]] = []
    scanned = 0
    last_path: str | None = None
    exhausted = False

    cursor_snapshot: Any = None
    if resume_after_path:
        fetched = client.document(resume_after_path).get()
        if getattr(fetched, 'exists', False):
            cursor_snapshot = fetched  # resume the collection-group scan
        # A vanished cursor document wraps the sweep back to the top (safe re-scan).

    while len(collected) < safe_limit and scanned < safe_max_scan:
        query = client.collection_group(CONVERSATIONS_COLLECTION).where(
            filter=firestore.FieldFilter('status', '==', 'processing')
        )
        query = query.limit(page_size)
        if cursor_snapshot is not None:
            query = query.start_after(cursor_snapshot)
        page = list(query.stream())
        if not page:
            exhausted = True  # reached the tail of the collection from the cursor
            break
        for snapshot in page:
            scanned += 1
            if scanned > safe_max_scan:
                break
            last_path = snapshot.reference.path
            uid = uid_from_conversation_path(snapshot.reference.path)
            if uid is None:
                continue
            data = snapshot.to_dict() or {}
            if (
                recording_state.owns_audio(data)
                or not python_owns_finalization(data)
                or any(data.get(key) for key in ('deleted', 'discarded', 'deferred'))
            ):
                continue
            admitted_at = parse_timestamp(data.get('processing_admitted_at'))
            if admitted_at is not None and admitted_at > cutoff:
                continue
            job_id = data.get('finalization_job_id')
            if job_id:
                job = _job_ref(client, job_id).get().to_dict() or {}
                if job.get('status') not in TERMINAL_JOB_STATUSES:
                    continue
            collected.append(
                {
                    'uid': uid,
                    'conversation_id': snapshot.id,
                    'processing_admitted_at': admitted_at,
                    'legacy': admitted_at is None,
                    'idle_open_claim_at': idle_open_claim_at(data, snapshot.id),
                }
            )
            if len(collected) >= safe_limit:
                break
        if scanned > safe_max_scan:
            break  # bounded work for this invocation; the cursor persists progress
        if len(page) < page_size:
            exhausted = True  # partial page => reached the tail
            break
        cursor_snapshot = page[-1]

    return {
        'candidates': collected,
        'resume_after_path': None if exhausted else last_path,
        'exhausted': exhausted,
    }


STALE_PROCESSING_SWEEP_STATE_COLLECTION = 'conversation_recovery_state'
STALE_PROCESSING_SWEEP_STATE_DOC = 'stale_processing_sweep'
MEETING_RECEIPT_SWEEP_STATE_DOC = 'meeting_receipt_backfill_sweep'
BYOK_ABANDONMENT_SWEEP_STATE_DOC = 'byok_abandonment_sweep'
IN_PROGRESS_CONTENT_SWEEP_STATE_DOC = 'in_progress_content_sweep'
IN_PROGRESS_QUIET_SWEEP_STATE_DOC = 'in_progress_quiet_sweep'
SELFHEAL_MAX_PENDING_VERIFICATIONS = 100


def scan_in_progress_conversations(
    *,
    page_size: int = 100,
    max_scan: int = 2000,
    resume_after_path: str | None = None,
    finished_before: datetime | None = None,
    firestore_client: Any = None,
    content_due_before: datetime | None = None,
) -> dict[str, Any]:
    """Return a bounded window of ``status == 'in_progress'`` conversation rows.

    The default-off path preserves the status-only scan and main's explicit
    content-bearing due scan. With the candidate-query lever and a caller cutoff,
    the status-only scan instead pushes ``finished_at <= finished_before`` into
    the query. The content-bearing fast recovery scan retains its own cutoff,
    predicates and cursor behavior regardless of the candidate-query lever.
    Lease and admission guards remain transactional.

    The pushdown is admission-equivalent only while no uid can serve lifecycle
    v2: ``recovery_admission_refusal`` clocks v2-serving uids by
    ``last_speech_at or finished_at`` (``speech_clock``), and v2 serving
    suppresses legacy ``finished_at`` writes, so a v2-serving uid can hold a
    missing or fresh ``finished_at`` with a stale ``last_speech_at``. Such a row
    must stay reachable by this status-only catch-all (it is the only
    ``finished_at``-agnostic recovery owner), so while any v2 serve cohort can
    exist (``LIFECYCLE_V2_MODE=serve`` or a configured shadow cohort) the
    candidate shape is withheld and the status-only scan runs.

    Returns ``{'rows', 'scanned', 'resume_after_path', 'exhausted'}`` where each
    row is ``{'uid', 'conversation_id', 'path', 'data'}``.
    """
    client = _client(firestore_client)
    candidate_queries = (
        content_due_before is None
        and _candidate_queries_enabled()
        and finished_before is not None
        and not cohort_configured(LIFECYCLE_V2_MODE_ENV)
    )
    if finished_before is not None and finished_before.tzinfo is None:
        finished_before = finished_before.replace(tzinfo=timezone.utc)
    page_size = max(1, min(page_size, 100))
    rows: list[dict[str, Any]] = []
    scanned = 0
    last_path: str | None = None
    exhausted = False

    cursor_snapshot: Any = None
    if resume_after_path:
        fetched = client.document(resume_after_path).get()
        if getattr(fetched, 'exists', False):
            # A status-only cursor from before rollout can lack the range
            # field. Such a snapshot cannot seed the new ordered query.
            if not candidate_queries or isinstance((fetched.to_dict() or {}).get('finished_at'), datetime):
                cursor_snapshot = fetched

    while scanned < max_scan:
        if candidate_queries:
            query = (
                FINALIZATION_STALE_IN_PROGRESS_QUERY.build(
                    client.collection_group(CONVERSATIONS_COLLECTION),
                    {'status': 'in_progress', 'finished_before': finished_before},
                    field_filter_factory=FieldFilter,
                )
                .order_by('finished_at')
                .limit(page_size)
            )
        else:
            query = (
                client.collection_group(CONVERSATIONS_COLLECTION)
                .where(filter=firestore.FieldFilter('status', '==', 'in_progress'))
                .limit(page_size)
            )
            if content_due_before is not None:
                query = (
                    query.where(filter=firestore.FieldFilter('has_content', '==', True))
                    .where(filter=firestore.FieldFilter('finished_at', '<=', content_due_before))
                    .order_by('finished_at')
                )
        if cursor_snapshot is not None:
            query = query.start_after(cursor_snapshot)
        page = list(query.stream())
        if not page:
            exhausted = True
            break
        for snapshot in page:
            scanned += 1
            if scanned > max_scan:
                break
            last_path = snapshot.reference.path
            uid = uid_from_conversation_path(snapshot.reference.path)
            if uid is None:
                continue
            rows.append(
                {
                    'uid': uid,
                    'conversation_id': snapshot.id,
                    'path': snapshot.reference.path,
                    'data': snapshot.to_dict() or {},
                }
            )
        if scanned > max_scan:
            break
        if len(page) < page_size:
            exhausted = True
            break
        cursor_snapshot = page[-1]

    return {
        'rows': rows,
        'scanned': scanned,
        'resume_after_path': None if exhausted else last_path,
        'exhausted': exhausted,
    }


def get_in_progress_content_sweep_cursor(*, quiet: bool = False, firestore_client: Any = None) -> dict[str, Any]:
    """Read the CAS cursor and bounded job identities with optional ``admitted_at`` deadlines."""
    client = _client(firestore_client)
    snapshot = (
        client.collection(STALE_PROCESSING_SWEEP_STATE_COLLECTION)
        .document(IN_PROGRESS_QUIET_SWEEP_STATE_DOC if quiet else IN_PROGRESS_CONTENT_SWEEP_STATE_DOC)
        .get()
    )
    if not getattr(snapshot, 'exists', False):
        return {'resume_after_path': None, 'generation': 0, 'pending_verifications': []}
    data = snapshot.to_dict() or {}
    path = data.get('resume_after_path')
    pending = data.get('pending_verifications')
    if not isinstance(pending, list):
        pending = []
    entries: list[dict[str, Any]] = []
    for entry in pending[:SELFHEAL_MAX_PENDING_VERIFICATIONS]:
        if not isinstance(entry, Mapping):
            continue
        uid = entry.get('uid')
        conversation_id = entry.get('conversation_id')
        job_id = entry.get('job_id')
        if isinstance(uid, str) and isinstance(conversation_id, str) and isinstance(job_id, str):
            clean_entry: dict[str, Any] = {'uid': uid, 'conversation_id': conversation_id, 'job_id': job_id}
            admitted_at = entry.get('admitted_at')
            if isinstance(admitted_at, datetime):
                clean_entry['admitted_at'] = admitted_at
            entries.append(clean_entry)
    return {
        'resume_after_path': path if isinstance(path, str) else None,
        'generation': int(data.get('generation', 0)),
        'pending_verifications': entries,
        'updated_at': data.get('updated_at'),
    }


def _advance_in_progress_content_sweep_cursor_txn(
    transaction: Any,
    doc_ref: Any,
    expected_generation: int,
    new_resume_after_path: str | None,
    pending_verifications: list[dict[str, Any]],
    now: datetime,
) -> bool:
    """CAS-update the self-heal sweep cursor and pending-verification list atomically.

    Same generation fence as ``_advance_stale_processing_sweep_cursor_txn``; a
    losing writer returns ``False`` and its pending list is not persisted, so
    the next tick re-admits nothing the winner already claimed (the admission
    transaction itself is the real fence — this list is verification state).
    """
    snapshot = doc_ref.get(transaction=transaction)
    current_generation = 0
    if getattr(snapshot, 'exists', False):
        current_generation = int((snapshot.to_dict() or {}).get('generation', 0))
    if current_generation != expected_generation:
        return False
    transaction.set(
        doc_ref,
        {
            'resume_after_path': new_resume_after_path,
            'generation': current_generation + 1,
            'updated_at': now,
            'pending_verifications': pending_verifications[:SELFHEAL_MAX_PENDING_VERIFICATIONS],
        },
    )
    return True


def advance_in_progress_content_sweep_cursor(
    expected_generation: int,
    new_resume_after_path: str | None,
    *,
    pending_verifications: list[dict[str, Any]] | None = None,
    quiet: bool = False,
    firestore_client: Any = None,
) -> bool:
    """Atomically advance the self-heal sweep cursor; ``False`` on a CAS loss."""
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = firestore.transactional(_advance_in_progress_content_sweep_cursor_txn)
    return transactional(
        transaction,
        client.collection(STALE_PROCESSING_SWEEP_STATE_COLLECTION).document(
            IN_PROGRESS_QUIET_SWEEP_STATE_DOC if quiet else IN_PROGRESS_CONTENT_SWEEP_STATE_DOC
        ),
        expected_generation,
        new_resume_after_path,
        pending_verifications or [],
        _now(),
    )


def get_stale_processing_sweep_cursor(*, firestore_client: Any = None) -> dict[str, Any]:
    """Return the persisted sweep cursor and its CAS generation.

    Returns ``{'resume_after_path': str | None, 'generation': int}``. The
    generation is the compare-and-swap token a caller must hold to advance the
    cursor; ``0`` when the document has never been written. Multiple backend-listen
    pods share this single cursor, so the generation prevents a delayed scan from
    rewinding another pod's advance.
    """
    client = _client(firestore_client)
    state_ref = client.collection(STALE_PROCESSING_SWEEP_STATE_COLLECTION).document(STALE_PROCESSING_SWEEP_STATE_DOC)
    snapshot = state_ref.get()
    if not getattr(snapshot, 'exists', False):
        return {'resume_after_path': None, 'generation': 0}
    data = snapshot.to_dict() or {}
    path = data.get('resume_after_path')
    return {
        'resume_after_path': path if isinstance(path, str) else None,
        'generation': int(data.get('generation', 0)),
    }


def _advance_stale_processing_sweep_cursor_txn(
    transaction: Any, doc_ref: Any, expected_generation: int, new_resume_after_path: str | None, now: datetime
) -> bool:
    """CAS-update the sweep cursor inside a Firestore transaction.

    Returns ``True`` only when the persisted generation still equals
    ``expected_generation`` — proving no other pod advanced the cursor between
    this pod's read and write. On success the cursor advances and the generation
    bumps, so a delayed competing writer holding the old generation is fenced out
    (``False``) and cannot rewind progress.
    """
    snapshot = doc_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        current_generation = 0
    else:
        current_generation = int((snapshot.to_dict() or {}).get('generation', 0))
    if current_generation != expected_generation:
        return False
    transaction.set(
        doc_ref,
        {'resume_after_path': new_resume_after_path, 'generation': current_generation + 1, 'updated_at': now},
    )
    return True


def advance_stale_processing_sweep_cursor(
    expected_generation: int, new_resume_after_path: str | None, *, firestore_client: Any = None
) -> bool:
    """Atomically advance the sweep cursor; ``None`` rotates the next sweep to the top.

    Returns ``False`` when another pod already advanced the cursor (the CAS
    generation changed). The caller's sweep work is still valid — the exact-
    generation fence in ``complete_orphan_conversation`` prevents double-terminalization
    — but the cursor does not advance from this pod's perspective, so the next sweep
    safely re-scans the same window.
    """
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = firestore.transactional(_advance_stale_processing_sweep_cursor_txn)
    return transactional(
        transaction,
        client.collection(STALE_PROCESSING_SWEEP_STATE_COLLECTION).document(STALE_PROCESSING_SWEEP_STATE_DOC),
        expected_generation,
        new_resume_after_path,
        _now(),
    )


def get_meeting_receipt_backfill_cursor(*, firestore_client: Any = None) -> dict[str, Any]:
    client = _client(firestore_client)
    snapshot = (
        client.collection(STALE_PROCESSING_SWEEP_STATE_COLLECTION).document(MEETING_RECEIPT_SWEEP_STATE_DOC).get()
    )
    if not getattr(snapshot, 'exists', False):
        return {'resume_after_path': None, 'generation': 0}
    data = snapshot.to_dict() or {}
    path = data.get('resume_after_path')
    return {
        'resume_after_path': path if isinstance(path, str) else None,
        'generation': int(data.get('generation', 0)),
    }


def advance_meeting_receipt_backfill_cursor(
    expected_generation: int, new_resume_after_path: str | None, *, firestore_client: Any = None
) -> bool:
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = firestore.transactional(_advance_stale_processing_sweep_cursor_txn)
    return transactional(
        transaction,
        client.collection(STALE_PROCESSING_SWEEP_STATE_COLLECTION).document(MEETING_RECEIPT_SWEEP_STATE_DOC),
        expected_generation,
        new_resume_after_path,
        _now(),
    )


def _renew_processing_lease_txn(transaction: Any, conversation_ref: Any, now: datetime) -> bool:
    """Refresh the admission lease on a still-processing row owned by a live processor."""
    snapshot = conversation_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return False
    data = snapshot.to_dict() or {}
    if not python_owns_finalization(data) or data.get('status') != 'processing' or data.get('discarded'):
        return False
    transaction.update(conversation_ref, {'processing_admitted_at': now})
    return True


def renew_processing_lease(uid: str, conversation_id: str, *, firestore_client: Any = None) -> bool:
    """Renew the server-owned admission lease so recovery cannot mistake a live processor for a crash."""
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = firestore.transactional(_renew_processing_lease_txn)
    return transactional(transaction, _conversation_ref(client, uid, conversation_id), _now())


def _reacquire_deferred_processing_txn(
    transaction: Any, conversation_ref: Any, now: datetime, idle_first_open=False
) -> bool:
    """Only the opener that clears deferred can renew the lease and stamp the first-open receipt.
    A completed deferred row can be reacquired after an earlier enrichment failure.
    """
    snapshot = conversation_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return False
    data = snapshot.to_dict() or {}
    if not deferred_reacquirable(data):
        return False
    updates = {'status': 'processing', 'deferred': False, 'processing_admitted_at': now}
    if idle_first_open != idle_open_available(data, conversation_ref.id):
        return False
    if idle_first_open:
        updates['idle_backlog.opened_at'] = now
    transaction.update(conversation_ref, updates)
    return True


def reacquire_deferred_processing(
    uid: str,
    conversation_id: str,
    *,
    admitted_at: datetime | None = None,
    idle_first_open: bool = False,
    firestore_client: Any = None,
) -> bool:
    """Atomically claim deferred ownership and renew the lease in one transaction."""
    client = _client(firestore_client)
    ref = _conversation_ref(client, uid, conversation_id)
    claim = firestore.transactional(_reacquire_deferred_processing_txn)
    return claim(client.transaction(), ref, admitted_at or _now(), idle_first_open)


def recover_deferred_processing_failure(
    uid: str,
    conversation_id: str,
    *,
    expected_admitted_at: datetime | None = None,
    expected_idle_open_at: datetime | None = None,
    firestore_client: Any = None,
) -> bool:
    """Atomically re-arm deferred enrichment without exposing a stuck processing row."""
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = firestore.transactional(recover_deferred_processing_failure_txn)
    completed = transactional(
        transaction, _conversation_ref(client, uid, conversation_id), expected_admitted_at, expected_idle_open_at
    )
    if completed:
        stop_quiet_check_for_conversation(uid, conversation_id, firestore_client=client)
    return completed


def _job_last_activity_at(job: Mapping[str, Any]) -> datetime | None:
    """Return the most recent server-owned activity instant on a job."""
    for field in ('byok_last_activity_at', 'updated_at', 'created_at'):
        parsed = parse_timestamp(job.get(field))
        if parsed is not None:
            return parsed
    return None


def get_abandoned_byok_job_candidates(
    *,
    abandoned_after: timedelta,
    limit: int = 100,
    max_scan: int = 2000,
    resume_after_path: str | None = None,
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Return a bounded window of BYOK jobs that no consumer can ever claim again.

    The sweep never executes finalization or reads credentials. Its bounded
    default single-field query selects all BYOK rows, including blocked_byok; eligibility
    is checked after pagination and again in the terminal transaction:

    * ``status`` in ``queued`` / ``leased`` / ``blocked_byok``.
    * no live lease, if ``leased``.
    * last live activity older than ``abandoned_after``. Prompt reclaim preserves
      that instant in ``byok_last_activity_at`` before updating bookkeeping;
      reconnect clears it and refreshes activity. Unknown age fails closed.

    With the lever off, the sweep is a single-equality query on
    ``requires_byok == True``, served by Firestore's automatic single-field index
    (no composite index is registered or deployed). Because exclusion happens
    after the page cap, the sweep pages with a ``start_after`` cursor and stops
    after ``max_scan`` rows; the caller persists ``resume_after_path`` (or
    ``None`` once ``exhausted``) so repeated bounded sweeps cover the whole
    collection and a stable terminal prefix cannot starve a later stranded row.

    With ``finjob_candidate_queries`` enabled the same name-ordered sweep
    additionally filters to active statuses, excluding terminal history before
    the page cap. Age stays client-side: BYOK activity takes precedence over
    bookkeeping ``updated_at`` and legacy rows fall back to ``created_at``.

    Returns ``{'candidates', 'resume_after_path', 'exhausted'}``.
    """
    client = _client(firestore_client)
    candidate_queries = _candidate_queries_enabled()
    now = _now()
    cutoff = now - abandoned_after
    try:
        safe_limit = max(1, min(int(limit), 500))
    except (ValueError, TypeError):
        safe_limit = 100
    try:
        safe_max_scan = max(1, min(int(max_scan), 10000))
    except (ValueError, TypeError):
        safe_max_scan = 2000
    page_size = max(1, min(safe_limit, 100))
    collection = client.collection(FINALIZATION_JOBS_COLLECTION)
    collected: list[dict[str, Any]] = []
    scanned = 0
    last_path: str | None = None
    exhausted = False

    cursor_snapshot: Any = None
    if resume_after_path:
        fetched = client.document(resume_after_path).get()
        if getattr(fetched, 'exists', False):
            cursor_snapshot = fetched
        # A vanished cursor document wraps the sweep back to the top (safe re-scan).

    while len(collected) < safe_limit and scanned < safe_max_scan:
        if candidate_queries:
            query = FINALIZATION_BYOK_ABANDONMENT_QUERY.build(
                collection,
                {'requires_byok': True, 'statuses': ['queued', 'leased', 'blocked_byok']},
                field_filter_factory=FieldFilter,
            )
        else:
            query = collection.where(filter=firestore.FieldFilter('requires_byok', '==', True))
        query = query.limit(page_size)
        if cursor_snapshot is not None:
            query = query.start_after(cursor_snapshot)
        page = list(query.stream())
        if not page:
            exhausted = True  # reached the tail of the collection from the cursor
            break
        for snapshot in page:
            scanned += 1
            if scanned > safe_max_scan:
                break
            reference = getattr(snapshot, 'reference', None)
            last_path = getattr(reference, 'path', None) or f'{FINALIZATION_JOBS_COLLECTION}/{snapshot.id}'
            job = snapshot.to_dict() or {}
            status = str(job.get('status') or '')
            if status not in ('queued', 'leased', 'blocked_byok'):
                continue
            if status == 'leased':
                lease_expires_at = parse_timestamp(job.get('lease_expires_at'))
                if lease_expires_at is not None and lease_expires_at > now:
                    continue  # a live worker still owns this lease
            last_activity = _job_last_activity_at(job)
            if last_activity is None or last_activity > cutoff:
                continue  # unknown age, or still inside the reconnect window
            collected.append(job | {'job_id': snapshot.id, 'last_activity_at': last_activity})
            if len(collected) >= safe_limit:
                break
        if scanned > safe_max_scan:
            break  # bounded work for this invocation; the cursor persists progress
        if len(page) < page_size:
            exhausted = True  # partial page => reached the tail
            break
        cursor_snapshot = page[-1]

    return {
        'candidates': collected,
        'resume_after_path': None if exhausted else last_path,
        'exhausted': exhausted,
    }


def _byok_abandonment(status: str, conversation_outcome: str = 'none') -> ByokAbandonment:
    return {'status': status, 'conversation_outcome': conversation_outcome}


def _abandon_byok_finalization_job_txn(
    transaction: Any,
    job_ref: Any,
    expected_status: str,
    expected_dispatch_generation: int,
    expected_lease_epoch: int,
    cutoff: datetime,
    now: datetime,
    conversation_ref_for_job: Callable[[str, str], Any] | None = None,
    projection_collection: Any | None = None,
    time_zone_for_uid: Callable[[str], str | None] | None = None,
) -> ByokAbandonment:
    """Terminalize exactly the scanned unownable BYOK generation, fencing every live owner.

    Verified inside the transaction, immediately before the write: the job still
    requires BYOK, is still queued, leased, or blocked_byok, still carries
    the scanned status / dispatch generation / lease epoch (so a live session
    that resumed or claimed it in the meantime wins), holds no unexpired lease,
    and is still older than the abandonment cutoff. Any divergence is an expected
    CAS fencing, never a terminalization of live work.

    The terminal is honest: ``dead_letter`` with ``last_failure_code``
    ``byok_session_abandoned``, distinct from ``final_attempt_failed``. No
    finalization is attempted and no fanout is delivered.

    The bound conversation is read before the first write, so its terminal (when
    it is still ``processing``) commits atomically with the job's. It is moved to
    ``completed`` rather than ``failed``/``discarded``: exactly the choice
    ``complete_orphan_conversation`` makes, so the user's recording stays
    retrievable and reprocessable with their own keys instead of being hidden.
    """
    begin_terminal_transaction_attempt()
    snapshot = job_ref.get(transaction=transaction)
    if not getattr(snapshot, 'exists', False):
        return _byok_abandonment('missing')
    job = snapshot.to_dict() or {}
    status = str(job.get('status') or '')
    if not python_owns_finalization(job) or not job.get('requires_byok'):
        return _byok_abandonment('fenced')
    if status not in ('queued', 'leased', 'blocked_byok') or status != expected_status:
        return _byok_abandonment('fenced')
    if int(job.get('dispatch_generation') or 1) != expected_dispatch_generation:
        return _byok_abandonment('fenced')
    if int(job.get('lease_epoch') or 0) != expected_lease_epoch:
        return _byok_abandonment('fenced')
    if status == 'leased':
        lease_expires_at = parse_timestamp(job.get('lease_expires_at'))
        if lease_expires_at is not None and lease_expires_at > now:
            return _byok_abandonment('fenced')
    last_activity = _job_last_activity_at(job)
    if last_activity is None or last_activity > cutoff:
        return _byok_abandonment('fenced')

    uid = job.get('uid')
    conversation_id = job.get('conversation_id')
    conversation_ref = None
    conversation: Any = None
    if (
        conversation_ref_for_job is not None
        and isinstance(uid, str)
        and uid
        and isinstance(conversation_id, str)
        and conversation_id
    ):
        # Read the bound conversation before the first transaction write: the
        # customer must never be left on `processing` by a crash between two
        # independent writes.
        conversation_ref = conversation_ref_for_job(uid, conversation_id)
        conversation_snapshot = conversation_ref.get(transaction=transaction)
        conversation = conversation_snapshot.to_dict() if getattr(conversation_snapshot, 'exists', False) else None

    if isinstance(conversation, Mapping) and not python_owns_finalization(conversation):
        return _byok_abandonment('fenced')

    closes_conversation = (
        conversation_ref is not None
        and isinstance(uid, str)
        and isinstance(conversation, Mapping)
        and conversation.get('finalization_job_id') == job_ref.id
        and conversation.get('finalization_revision') == job.get('finalization_revision')
        and conversation.get('status') == 'processing'
        and not conversation.get('discarded')
        and not conversation.get('deferred')
    )
    # Pure decode of the snapshot already held; no transactional read after a write.
    terminal: dict[str, Any] = {'status': 'completed', 'finalization_status': 'dead_letter'}
    if closes_conversation and isinstance(uid, str) and isinstance(conversation, Mapping):
        terminal = kept_row_terminal_update(
            uid,
            conversation,
            conversation_ref,
            terminal,
            time_zone_for_uid,
            path='byok_abandoned',
            transaction=transaction,
        )

    transaction.update(
        job_ref,
        {
            'status': 'dead_letter',
            'updated_at': now,
            'terminal_at': now,
            'expires_at': now + FINALIZATION_HISTORY_TTL,
            'terminal_outcome': 'failure',
            'finalization_outcome': BYOK_ABANDONED_FAILURE_CODE,
            'lease_expires_at': now,
            'reconcile_after_at': firestore.DELETE_FIELD,
            # Nothing was ever delivered to an external integration.
            'fanout_status': 'fenced',
            'fanout_fenced_at': now,
            'last_failure_code': BYOK_ABANDONED_FAILURE_CODE,
        },
    )
    stage_queue_rows(transaction, 'finalization_dead_letters', 'parked')
    _record_projection_delta(
        transaction,
        projection_collection,
        job,
        queued=-1 if status == 'queued' else 0,
        leased=-1 if status == 'leased' else 0,
        blocked_byok=-1 if status == 'blocked_byok' else 0,
        dead_letter=1,
        failure=1,
    )

    if conversation_ref is None or not isinstance(conversation, Mapping):
        return _byok_abandonment('abandoned', 'missing')
    if conversation.get('finalization_job_id') != job_ref.id or conversation.get('finalization_revision') != job.get(
        'finalization_revision'
    ):
        return _byok_abandonment('abandoned', 'unbound')
    if conversation.get('status') != 'processing' or conversation.get('discarded'):
        # The inline pusher lane already finalized this conversation; the job row
        # was orphaned bookkeeping, so only the job needed a terminal.
        return _byok_abandonment('abandoned', 'already_terminal')
    if conversation.get('deferred'):
        # A desktop lazy row intentionally stays on `processing` and is owned by
        # its own lane, exactly as the bare-`processing` sweep treats it.
        return _byok_abandonment('abandoned', 'deferred')
    if closes_conversation:
        transaction.update(conversation_ref, terminal)
    return _byok_abandonment('abandoned', 'closed')


@refresh_terminal_visibility_after_commit
def abandon_byok_finalization_job(
    job_id: str,
    *,
    expected_status: str,
    expected_dispatch_generation: int,
    expected_lease_epoch: int,
    abandoned_after: timedelta,
    firestore_client: Any = None,
) -> ByokAbandonment:
    """Close one unownable BYOK job through its generation/ownership fence."""
    client = _client(firestore_client)
    now = _now()
    transaction = client.transaction()
    transactional = track_queue_transaction(firestore.transactional)(_abandon_byok_finalization_job_txn)
    with terminal_title_drop_after_commit(publish_terminal_title_drops):
        result = transactional(
            transaction,
            _job_ref(client, job_id),
            expected_status,
            expected_dispatch_generation,
            expected_lease_epoch,
            now - abandoned_after,
            now,
            lambda uid, conversation_id: _conversation_ref(client, uid, conversation_id),
            client.collection(FINALIZATION_PROJECTION_COLLECTION),
            lambda uid: user_time_zone(client, uid),
        )
    if result['status'] == 'abandoned':
        stop_quiet_checks_for_job(job_id, firestore_client=client)
    return result


def get_byok_abandonment_sweep_cursor(*, firestore_client: Any = None) -> dict[str, Any]:
    """Return the persisted BYOK sweep cursor and its CAS generation."""
    client = _client(firestore_client)
    state_ref = client.collection(STALE_PROCESSING_SWEEP_STATE_COLLECTION).document(BYOK_ABANDONMENT_SWEEP_STATE_DOC)
    snapshot = state_ref.get()
    if not getattr(snapshot, 'exists', False):
        return {'resume_after_path': None, 'generation': 0}
    data = snapshot.to_dict() or {}
    path = data.get('resume_after_path')
    return {
        'resume_after_path': path if isinstance(path, str) else None,
        'generation': int(data.get('generation', 0)),
    }


def advance_byok_abandonment_sweep_cursor(
    expected_generation: int, new_resume_after_path: str | None, *, firestore_client: Any = None
) -> bool:
    """Atomically advance the BYOK sweep cursor; ``None`` rotates the next sweep to the top."""
    client = _client(firestore_client)
    transaction = client.transaction()
    transactional = firestore.transactional(_advance_stale_processing_sweep_cursor_txn)
    return transactional(
        transaction,
        client.collection(STALE_PROCESSING_SWEEP_STATE_COLLECTION).document(BYOK_ABANDONMENT_SWEEP_STATE_DOC),
        expected_generation,
        new_resume_after_path,
        _now(),
    )


def get_finalization_job_summary(*, firestore_client: Any = None) -> dict[str, float | int]:
    """Publish generation-scoped outcomes and all-generation terminal inventory.

    Only this startup/periodic summary performs the two server-side COUNTs;
    no job documents are downloaded for stock or the rolling abandonment count.
    Other totals retain fixed shard reads. Ages read one indexed row per status.
    """
    client = _client(firestore_client)
    now = _now()
    jobs_collection = client.collection(FINALIZATION_JOBS_COLLECTION)
    projection_collection = client.collection(FINALIZATION_PROJECTION_COLLECTION)
    totals = {
        name: 0
        for name in (
            'accepted',
            'queued',
            'leased',
            'blocked_byok',
            'completed',
            'dead_letter',
            'success',
            'failure',
            'stale',
        )
    }
    for shard in range(FINALIZATION_PROJECTION_SHARD_COUNT):
        snapshot = projection_collection.document(_projection_shard_id(FINALIZATION_PROJECTION_GENERATION, shard)).get()
        if not getattr(snapshot, 'exists', False):
            continue
        data = snapshot.to_dict() or {}
        # A malformed or stale document cannot contaminate this generation's
        # denominator. The writer is the sole producer of matching documents.
        if data.get('generation') != FINALIZATION_PROJECTION_GENERATION or data.get('shard') != shard:
            continue
        for name in totals:
            value = data.get(name, 0)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                try:
                    f_val = float(value)
                    if not math.isnan(f_val) and not math.isinf(f_val):
                        totals[name] += int(f_val)
                except (ValueError, TypeError, OverflowError):
                    pass

    # Include legacy rows without projection_generation; do not stream the stock.
    dead_letter_stock = (
        FINALIZATION_DEAD_LETTER_STOCK_QUERY.build(
            jobs_collection, {'status': 'dead_letter'}, field_filter_factory=FieldFilter
        )
        .count()
        .get()
    )
    abandoned_last_24h = (
        FINALIZATION_BYOK_ABANDONED_WINDOW_QUERY.build(
            jobs_collection,
            {
                'status': 'dead_letter',
                'failure_code': BYOK_ABANDONED_FAILURE_CODE,
                'after': now - timedelta(days=1),
                'before': now,
            },
            field_filter_factory=FieldFilter,
        )
        .count()
        .get()
    )

    # Ordered by age, independent of terminal history.
    oldest_nonterminal_age_seconds = 0.0
    oldest_blocked_byok_age_seconds = 0.0
    oldest_dead_letter_age_seconds = 0.0
    for status in ('queued', 'leased', 'blocked_byok', 'dead_letter'):
        clock = 'terminal_at' if status == 'dead_letter' else 'created_at'
        spec = (
            FINALIZATION_OLDEST_DEAD_LETTER_QUERY if status == 'dead_letter' else FINALIZATION_OLDEST_NONTERMINAL_QUERY
        )
        oldest_query = (
            spec.build(jobs_collection, {'status': status}, field_filter_factory=FieldFilter).order_by(clock).limit(1)
        )
        for snapshot in oldest_query.stream():
            clock_at = parse_timestamp((snapshot.to_dict() or {}).get(clock))
            if clock_at is not None:
                age = max(0.0, (now - clock_at).total_seconds())
                if status in ('queued', 'leased'):
                    oldest_nonterminal_age_seconds = max(oldest_nonterminal_age_seconds, age)
                elif status == 'blocked_byok':
                    oldest_blocked_byok_age_seconds = max(oldest_blocked_byok_age_seconds, age)
                else:
                    oldest_dead_letter_age_seconds = max(oldest_dead_letter_age_seconds, age)
    return {
        'accepted': totals['accepted'],
        'success': totals['success'],
        'failure': totals['failure'],
        'stale': totals['stale'],
        'nonterminal': totals['queued'] + totals['leased'],
        'queued': totals['queued'],
        'leased': totals['leased'],
        'blocked_byok': totals['blocked_byok'],
        'completed': totals['completed'],
        'dead_letter': int(dead_letter_stock[0][0].value),
        'byok_abandoned_last_24h': int(abandoned_last_24h[0][0].value),
        # Every admitted generation terminal transition writes an outcome.
        # Historical terminals are intentionally out of this bounded generation.
        'terminal_unknown': 0,
        'oldest_blocked_byok_age_seconds': oldest_blocked_byok_age_seconds,
        'oldest_dead_letter_age_seconds': oldest_dead_letter_age_seconds,
        'oldest_nonterminal_age_seconds': oldest_nonterminal_age_seconds,
    }
