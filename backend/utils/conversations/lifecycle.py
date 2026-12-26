"""The exclusive owner of conversation lifecycle mutations.

Drivers submit typed intents here; this module owns lifecycle state changes and
the durable finalization handoff. Database helpers remain storage primitives,
including the atomic outbox transaction, but no router or processor may mutate
lifecycle fields directly.
"""

from __future__ import annotations

from utils.observability.sync_phases import sync_phase
from config.batch_pipeline import live_record_enabled_for, record_capture_eligible
from config import listen_reconnect, record_partial, server_batch
from config.refactor_modes import default_on
from config.home import home_transcription_deadline_seconds
from config.policy import resolve_batch_policy
from database.batch_ramp import ramp_admission_policy

import logging
import httpx
import os
import threading
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from typing import Any, Mapping, Optional

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import FirestoreStore
from utils.sync.stage import current_stage
from database.helpers import set_data_protection_level
from database import conversation_finalization_jobs as jobs_db
from database.conversation_terminal_title import title_transcript_only_upload
from utils.conversations import merge_conversations_job

from database import conversations as conversations_db
from database import no_speech_terminal as no_speech_terminal_db
from database import pipeline_ledger
from database._client import get_firestore_client
from utils.conversations.no_speech_restore import restore_no_speech_capture as restore_no_speech_capture
from database import oversized_conversation_terminal as oversized_terminal_db
from database import recording_sessions as recording_sessions_db
from database import sync_cap_recovery
from database import stuck_backfill as stuck_backfill_db
from database.firestore_read_metrics import FirestoreReadSite
from database.firestore_transaction_retry import FirestoreContentionExhausted
from models.conversation_enums import ConversationStatus
from utils.conversations import finalization_status
from utils.cloud_tasks import (
    enqueue_listen_finalization_job,
    is_listen_finalization_dispatch_configured,
    is_listen_finalization_dispatch_enabled,
)
from utils.conversations.finalization_decision import (
    FinalizationDecisionState,
    FinalizationEvent,
    LifecyclePhase,
    decide_finalization,
)
from utils.conversations.processing_trigger import is_recovery_trigger
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.sync import bridge_wake
from utils.conversations.terminal_relevance import stamp_terminal_decision
from utils.conversations import terminal_settled
from utils.llm.gateway_error_contract import (
    is_byok_account_state_http_exception,
    is_own_key_timeout,
    is_retryable_processing_http_exception,
)
from utils.observability.fallback import record_fallback
from utils.observability.transcription import record_sync_intake_outcome
from utils.other.request_deadline import take_unused_upload_attempt
from utils.other.storage import count_retained_raw_conversation_objects
from utils.journey_metrics_contract import bounded_client_kind
from utils.observability.journeys import record_client_journey_accepted, record_journey_accepted
from utils.conversation_shape import observe_completed_conversation_shape
from utils.product_metrics import record_product_event

logger = logging.getLogger(__name__)
merge_jobs = merge_conversations_job

_STATUS_TRANSITIONS = {
    ConversationStatus.in_progress.value: {
        ConversationStatus.processing.value,
        ConversationStatus.merging.value,
        ConversationStatus.failed.value,
    },
    ConversationStatus.processing.value: {
        ConversationStatus.completed.value,
        ConversationStatus.failed.value,
    },
    ConversationStatus.merging.value: {ConversationStatus.completed.value, ConversationStatus.failed.value},
    # Merge admission rejects every status except completed (validate_merge_compatibility), so
    # completed is the only status that can reach begin_merge. Without this edge every accepted
    # merge raises LifecycleTransitionError. The merging -> completed edge above is its rollback.
    ConversationStatus.completed.value: {ConversationStatus.merging.value},
}


class LifecycleTransitionError(ValueError):
    """Raised when an intent would reopen or otherwise violate a terminal lifecycle."""


class RestoredRecordingRegistrationUnavailable(RuntimeError):
    """Restore could not safely complete its recording obligation and metadata."""


class FinalizationDispatchUnavailable(RuntimeError):
    """A caller cannot be admitted to the durable finalization path safely."""


RECORDING_SESSION_MODES = frozenset({'shadow', 'dual_write', 'enforce'})
_TERMINAL_RECORDING_SESSION_PHASES = frozenset({'completed', 'failed', 'discarded'})


def recording_session_mode() -> str:
    """Return the bounded recording-session rollout mode, defaulting to dual write."""
    configured = os.getenv('RECORDING_SESSION_MODE', 'dual_write').strip().lower()
    return configured if configured in RECORDING_SESSION_MODES else 'dual_write'


def _status_value(status: ConversationStatus | str | None) -> str:
    if isinstance(status, ConversationStatus):
        return status.value
    if isinstance(status, str):
        return status
    raise LifecycleTransitionError('conversation status is required')


def _require_status(data: Mapping[str, Any], *allowed: ConversationStatus) -> None:
    status = _status_value(data.get('status'))
    if status not in {candidate.value for candidate in allowed}:
        raise LifecycleTransitionError(f'lifecycle persistence rejects status={status}')


@set_data_protection_level(data_arg_name='conversation_data')
def _reserve_batch_live_capture(
    uid: str,
    conversation_data: dict[str, Any],
    *,
    server_batch_requested: bool = False,
    server_batch_continuation: bool = False,
) -> None:
    # Resolve privacy at the existing write boundary before deciding ownership.
    # The downstream DB decorator sees the resolved value and performs no second lookup.
    if conversation_data.get('record_lane_owner'):
        return
    policy = resolve_batch_policy(uid)
    if server_batch_requested and server_batch.eligible(
        conversation_data, uid, batch_admitted=policy.batch_enabled or server_batch_continuation
    ):
        conversation_data['record_lane_owner'] = 'batch_live_v1'
        conversation_data['server_batch_audio_received'] = False
        conversation_data['external_data'] = {
            **(conversation_data.get('external_data') or {}),
            server_batch.MARKER: True,
        }
        return
    if (
        record_capture_eligible(uid, conversation_data, policy=policy)
        and ramp_admission_policy(uid, policy).live_record_enabled
    ):
        conversation_data['record_lane_owner'] = 'batch_live_v1'


def create_in_progress_conversation(
    uid: str,
    conversation_data: dict[str, Any],
    *,
    idempotent: bool = False,
    server_batch_requested: bool = False,
    server_batch_continuation: bool = False,
    v3_continuation: bool = False,
) -> bool:
    """Create the one durable in-progress resource for a recording generation.

    ``v3_continuation``: the successor a v3 rotation opens for a live recording; v3 intake treats it
    as the same capture (a held-out owner's capture in flight does not split into a legacy row).
    """
    _require_status(conversation_data, ConversationStatus.in_progress)
    from utils.conversations.v3.triggers import mark_new

    mark_new(uid, conversation_data, continuation=v3_continuation)
    if server_batch_requested:
        # The decorated reservation resolves a missing/None privacy level first.
        _reserve_batch_live_capture(
            uid, conversation_data, server_batch_requested=True, server_batch_continuation=server_batch_continuation
        )
    elif live_record_enabled_for(uid):
        _reserve_batch_live_capture(uid, conversation_data)
    if idempotent:
        return conversations_db.create_conversation_if_absent_with_lifecycle(uid, conversation_data)
    conversations_db.upsert_conversation_with_lifecycle(uid, conversation_data)
    return True


def create_processing_conversation(uid: str, conversation_data: dict[str, Any], *, idempotent: bool = False) -> bool:
    """Create a server/import/merge conversation already admitted to processing."""
    _require_status(conversation_data, ConversationStatus.processing)
    # Stamp the authoritative, server-owned admission fence so the stale
    # reconciler bounds recovery by admission age rather than caller-controlled
    # ``created_at`` (which is the recording start time for from-segments and
    # sync imports, not the processing admission instant). ``setdefault`` keeps a
    # server-owned stamp if the caller already provided one.
    conversation_data.setdefault('processing_admitted_at', datetime.now(timezone.utc))
    if idempotent:
        return conversations_db.create_conversation_if_absent_with_lifecycle(uid, conversation_data)
    conversations_db.upsert_conversation_with_lifecycle(uid, conversation_data)
    return True


def create_unadmitted_conversation(uid: str, conversation_data: dict[str, Any]) -> bool:
    """Store a finished recording before its finalization job is admitted; False if the row exists."""
    _require_status(conversation_data, ConversationStatus.in_progress)
    return conversations_db.create_conversation_if_absent_with_lifecycle(uid, conversation_data)


def create_completed_conversation(uid: str, conversation_data: dict[str, Any], *, idempotent: bool = False) -> bool:
    """Create a terminal intake or processing result without granting processors recreate authority."""
    _require_status(conversation_data, ConversationStatus.completed)
    stamp_terminal_decision(
        conversation_data, path='import' if conversation_data.get('imported') else 'lifecycle_terminal'
    )
    if idempotent:
        created = conversations_db.create_conversation_if_absent_with_lifecycle(uid, conversation_data)
    else:
        conversations_db.upsert_conversation_with_lifecycle(uid, conversation_data)
        created = True
    if created and not conversation_data.get('deferred'):
        observe_completed_conversation_shape(uid, conversation_data)
    return created


@sync_phase('firestore')
def ingest_sync_conversation(
    uid: str, incoming: dict[str, Any], *, candidate_id=None, target_id=None, recovery_checkpoint: dict | None = None
):
    """Admit a retained deterministic sync row and atomically append later chunks.

    Enrichment follows persistence; filler remains recoverable under Show discarded.
    Existing lifecycle fields are preserved by the transactional append.
    """
    _require_status(incoming, ConversationStatus.completed)
    from utils.conversations.v3.triggers import mark_new

    mark_new(uid, incoming)
    checkpoint_hooks: dict[str, Any] = {}
    if recovery_checkpoint is not None:
        before, after = sync_cap_recovery.ingest_hooks(uid, recovery_checkpoint, incoming)
        checkpoint_hooks = {'before_assign': before, 'after_assign': after}
    assigned, created, survivors = conversations_db.assign_sync_conversation(
        uid, incoming, candidate_id=candidate_id, target_id=target_id, **checkpoint_hooks
    )
    if assigned.get('recording'):
        from utils.conversations.v3.triggers import changed

        changed(uid, assigned['id'], source='sync_assign')
    size_bucket = assigned.pop('_sync_projected_size_bucket', None)
    record_sync_intake_outcome(created=created, projected_size_bucket=size_bucket)
    if created:
        observe_completed_conversation_shape(uid, assigned)
    return assigned, created, survivors


@sync_phase('firestore')
def persist_processed_conversation(
    uid: str,
    conversation_data: dict[str, Any],
    *,
    smart_merge_refresh: tuple[int, str] | None = None,
    expected_capture_group: tuple[str, int] | None = None,
    capture_group_notes_refresh: tuple[str, str] | None = None,
    interrupted_notes_fence: tuple[str, int, int] | None = None,
) -> bool:
    """Persist a processing result and report whether the conversation still exists.

    ``False`` means deletion or a newer sync transcript revision. Callers must stop before emitting
    derived side effects such as webhooks or integration fanout.
    """
    _require_status(
        conversation_data,
        ConversationStatus.processing,
        ConversationStatus.completed,
        ConversationStatus.failed,
    )

    stamp_terminal_decision(conversation_data, path='lifecycle_terminal')

    def _observe_first_completion() -> None:
        if not conversation_data.get('deferred'):
            observe_completed_conversation_shape(uid, conversation_data)
        bridge_wake.wake_waiters(uid, conversation_data['id'])

    kwargs: dict[str, Any] = {
        'on_first_completion': _observe_first_completion,
        'smart_merge_refresh': smart_merge_refresh,
    }
    if expected_capture_group is not None:
        kwargs['expected_capture_group'] = expected_capture_group
    if capture_group_notes_refresh is not None:
        kwargs['capture_group_notes_refresh'] = capture_group_notes_refresh
    if interrupted_notes_fence is not None:
        kwargs['interrupted_notes_fence'] = interrupted_notes_fence
    return conversations_db.persist_processing_result_with_lifecycle(uid, conversation_data, **kwargs)


def persist_imported_conversation(uid: str, conversation_data: dict[str, Any]) -> bool:
    """Persist an externally completed immutable import through the lifecycle owner.

    Create-if-absent: returns True when the conversation was created, False when it
    already existed. Re-imports must not overwrite user edits (first import wins).
    """
    _require_status(conversation_data, ConversationStatus.completed)
    # Stamp imported so selective delete can distinguish ZIP imports from source=limitless
    # pendant/sync uploads that share the same ConversationSource.
    conversation_data['imported'] = True
    stamp_terminal_decision(conversation_data, path='import')
    created = conversations_db.create_conversation_if_absent_with_lifecycle(uid, conversation_data)
    if created:
        observe_completed_conversation_shape(uid, conversation_data)
    return created


def transition(
    uid: str,
    conversation_id: str,
    target: ConversationStatus,
    *,
    expected: ConversationStatus,
    extra_updates: dict[str, Any] | None = None,
    expected_fields: dict[str, Any] | None = None,
    allow_discarded: bool = False,
) -> bool:
    """Apply one typed status transition, failing closed on an invalid state.

    Processing admission keeps its discard fence. Explicit user merges may
    include completed discarded sources while preserving their verdict.
    """
    conversation = conversations_db.get_conversation(uid, conversation_id)
    if not conversation:
        raise LifecycleTransitionError(f'conversation {conversation_id} does not exist')
    current = _status_value(conversation.get('status'))
    if current != expected.value:
        return False
    if target.value not in _STATUS_TRANSITIONS.get(current, set()):
        raise LifecycleTransitionError(f'invalid lifecycle transition {current}->{target.value}')
    guards = {}
    if expected_fields is not None:
        guards['expected_fields'] = expected_fields
    if allow_discarded:
        guards['allow_discarded'] = True
    return conversations_db.claim_conversation_status(
        uid, conversation_id, expected, target, extra_updates=extra_updates, **guards
    )


def admit_processing(uid: str, conversation_id: str, *, extra_updates: dict[str, Any] | None = None) -> bool:
    """The single compare-and-swap admission point for finalization processing."""
    updates = dict(extra_updates or {})
    # The synchronous legacy route has no durable job, so a hard crash after
    # admission strands the row on ``processing``. Stamp the admission instant so
    # the stale reconciler can bound recovery to genuine crashes by admission age
    # rather than document-creation age (which is stale for listen-created rows).
    updates.setdefault('processing_admitted_at', datetime.now(timezone.utc))
    return transition(
        uid,
        conversation_id,
        ConversationStatus.processing,
        expected=ConversationStatus.in_progress,
        extra_updates=updates,
    )


def reclaim_stale_processing(
    uid: str, conversation_id: str, *, expected_fields: dict[str, Any], extra_updates: dict[str, Any]
) -> bool:
    """Take over a stale synchronous claim only if its observed lease still matches."""
    return conversations_db.claim_conversation_status(
        uid,
        conversation_id,
        ConversationStatus.processing,
        ConversationStatus.processing,
        extra_updates={'processing_admitted_at': datetime.now(timezone.utc), **extra_updates},
        expected_fields=expected_fields,
    )


def ensure_processing(uid: str, conversation_id: str) -> bool:
    """Make a claimed finalizer's expected state explicit without reopening terminals."""
    conversation = conversations_db.get_conversation(uid, conversation_id)
    if not conversation:
        raise LifecycleTransitionError(f'conversation {conversation_id} does not exist')
    status = _status_value(conversation.get('status'))
    if status == ConversationStatus.processing.value:
        return True
    if status in {ConversationStatus.completed.value, ConversationStatus.failed.value}:
        return False
    return admit_processing(uid, conversation_id)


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
    """Atomically close a zero-preview capture and its leased job."""
    return jobs_db.complete_server_batch_capture(
        uid,
        conversation_id,
        capture,
        job_id,
        dispatch_generation,
        lease_epoch,
        firestore_client=firestore_client,
        register_sealed_native=register_sealed_native,
    )


def complete_orphan_batch_capture(
    transaction: Any,
    conversation_ref: Any,
    current: Mapping[str, Any],
    retained_patch: dict[str, Any],
    *,
    now: datetime,
) -> None:
    """Join a proven orphan's terminal capture to canonical batch registration.

    The operator owns the surrounding transaction's closed-custody, privacy,
    snapshot and job-absence reads. This owner supplies the same relevance and
    Home-pending terminal metadata as normal server-batch finalization, without
    finalization fanout or a second job. Exit: the canonical batch pipeline.
    """
    terminal = {**current, **retained_patch}
    if (
        current.get('status') != 'in_progress'
        or not server_batch.owned(current)
        or current.get('record_audio_closed') is not True
        or current.get('server_batch_audio_closed') is not True
        or current.get('server_batch_audio_received') is not True
        or current.get('record_upload_sessions')
        or current.get('record_upload_failed')
        or any(current.get(key) for key in ('deleted', 'discarded', 'is_locked', 'finalization_job_id'))
        or not server_batch.has_audio(terminal)
    ):
        raise LifecycleTransitionError('orphan capture completion fenced')
    _finish_registered_capture(transaction, conversation_ref, current, retained_patch, terminal, now)


def complete_retry_partial(
    transaction: Any,
    conversation_ref: Any,
    current: Mapping[str, Any],
    retained_patch: dict[str, Any],
    *,
    now: datetime,
    create: bool = False,
) -> None:
    """Publish only the partial generation joined to a fenced retry coordinator."""
    terminal = {**current, **retained_patch}
    producer = listen_reconnect.producer(current)
    if (
        current.get('status') != 'in_progress'
        or not server_batch.owned(current)
        or producer.get('phase') != 'active'
        or producer.get('drained') is not False
        or not record_partial.enabled()
        or not record_partial.partial_barrier(terminal)
        or any(
            current.get(k)
            for k in (
                'deleted',
                'discarded',
                'is_locked',
                'finalization_job_id',
                'record_upload_sessions',
                'record_upload_failed',
                'record_audio_partial',
                'record_audio_closed',
                'server_batch_audio_closed',
            )
        )
        or terminal.get('record_audio_closed') is not False
        or terminal.get('server_batch_audio_closed')
        or not server_batch.has_audio(terminal)
    ):
        raise LifecycleTransitionError('partial retry completion fenced')
    retained_patch = {
        **retained_patch,
        listen_reconnect.FIELD: {**producer, 'phase': 'ended', 'deadline_at': now, 'lease_expires_at': now},
    }
    _finish_registered_capture(transaction, conversation_ref, current, retained_patch, terminal, now, create=create)


def _finish_registered_capture(transaction, conversation_ref, current, retained_patch, terminal, now, *, create=False):
    terminal = {**terminal, 'status': 'completed'}
    stamp_terminal_decision(terminal, path='lifecycle_terminal')
    updates = {
        **retained_patch,
        'status': 'completed',
        'relevance_decision': terminal['relevance_decision'],
        'home_transcription_pending_at': now,
        'home_transcription_deadline_at': now + timedelta(seconds=home_transcription_deadline_seconds()),
        **terminal_settled.settle(
            current,
            now=now,
            enabled=terminal_settled.serving(
                jobs_db.uid_from_conversation_path(str(getattr(conversation_ref, 'path', ''))) or ''
            ),
        ),
    }
    if create:
        transaction.create(conversation_ref, {**current, **updates})
    else:
        transaction.update(conversation_ref, updates)


def complete(uid: str, conversation_id: str) -> bool:
    """Close an admitted processing or merge generation exactly once."""
    if conversations_db.claim_conversation_status(
        uid,
        conversation_id,
        ConversationStatus.processing,
        ConversationStatus.completed,
    ):
        bridge_wake.wake_waiters(uid, conversation_id)
        return True
    return conversations_db.claim_conversation_status(
        uid,
        conversation_id,
        ConversationStatus.merging,
        ConversationStatus.completed,
        allow_discarded=True,
    )


def close_oversized_in_progress_conversation(
    uid: str,
    conversation_id: str,
    *,
    quiet_for: timedelta | None = None,
    firestore_client: Any = None,
    recovery_fences: bool = False,
    recovery_cutoff: datetime | None = None,
) -> str:
    """Close a live-capture row that can never be finalized because it is at Firestore's 1 MiB ceiling.

    The only lifecycle edge from ``in_progress`` straight to ``completed``, and
    only for this case: the finalization binding grows the document, so the
    normal ``in_progress -> processing`` admission is rejected on every attempt
    and the row would stay invisible while each reconnect retried it. Content is
    kept as-is; the row becomes a visible conversation without a generated
    summary. Returns a bounded outcome token (``OversizedInProgressOutcome``).
    """
    return oversized_terminal_db.complete_oversized_in_progress_conversation(
        uid,
        conversation_id,
        quiet_for=quiet_for,
        firestore_client=firestore_client,
        recovery_fences=recovery_fences,
        recovery_cutoff=recovery_cutoff,
    )


OWN_KEY_AUTOMATIC_NOTES_TRIES = 5


def settle_own_key_upload_failure(
    uid: str,
    conversation_id: str,
    error: BaseException | None,
    *,
    admitted_at: datetime,
    prior_failures: int,
    started: bool = True,
    expected_metadata: dict | None = None,
    expected_updated_at: datetime | None = None,
) -> bool:
    """Only the upload that owns this admission may stop or release it."""
    from database.segment_upload_guard import current_upload

    # Live processors must still own the original session and words. A retry
    # has no live context and must instead pin its checked document revision.
    if current_upload(uid, conversation_id) is None and (expected_updated_at is None or expected_metadata is None):
        return False
    # No error object survives a lost settlement. A stale reserved attempt is
    # uncertain and must never be automatically dispatched again.
    failures = prior_failures + int(started)
    # An HTTP error or a dropped response can follow a billable request.
    # A failed connection is the only automatic retry after entering processing.
    retry_connect = (
        isinstance(error, httpx.ConnectError)
        and failures < OWN_KEY_AUTOMATIC_NOTES_TRIES
        and take_unused_upload_attempt()
    )
    stop = started and not retry_connect
    return conversations_db.claim_conversation_status(
        uid,
        conversation_id,
        ConversationStatus.processing,
        ConversationStatus.completed if stop else ConversationStatus.in_progress,
        prepare_terminal=title_transcript_only_upload if stop else None,
        guard_upload=True,
        **({'expected_updated_at': expected_updated_at} if expected_updated_at is not None else {}),
        expected_fields={
            'processing_admitted_at': admitted_at,
            **(
                {'external_data': expected_metadata, 'finalization_job_id': None}
                if expected_metadata is not None
                else {}
            ),
            'deleted': False,
            'is_locked': False,
            'deferred': False,
        },
        extra_updates={
            'external_data.from_segments_own_key_attempt': False,
            'external_data.own_key_notes_failures': failures,
            **({'external_data.from_segments_transcript_only': True} if stop else {}),
        },
    )


def finish_deferred_upload(uid: str, conversation_id: str, row: dict[str, Any], *, personal: bool) -> bool:
    """Preserve managed first-open enrichment when acknowledging a deferred recording."""
    revision = row.get('updated_at')
    if not isinstance(revision, datetime):
        return False
    updates: dict[str, Any] = {}
    if personal:
        updates.update({'deferred': False, 'external_data.from_segments_transcript_only': True})
    if job_id := row.get('finalization_job_id'):
        # Fenced jobs are terminal even when their projection still says processing.
        # A new admission must change the conversation revision below.
        job = jobs_db.get_finalization_job(job_id) or {}
        if job.get('status') != 'completed' or job.get('uid') != uid or job.get('conversation_id') != conversation_id:
            return False
        updates['finalization_status'] = 'completed'
    if not personal and row['status'] in ('processing', 'completed'):
        return True
    return conversations_db.claim_conversation_status(
        uid,
        conversation_id,
        ConversationStatus(row['status']),
        ConversationStatus.completed,
        expected_updated_at=revision,
        prepare_terminal=title_transcript_only_upload if personal else None,
        guard_upload=True,
        expected_fields={'deferred': True, 'deleted': False, 'is_locked': False, 'recording': False},
        extra_updates=updates,
    )


def rollback_processing_admission(uid: str, conversation_id: str) -> bool:
    """Return a failed synchronous finalization's admission to in_progress.

    The HTTP finalize endpoints admit processing and then run the processor
    inside the request itself, with no durable job for the reconciler to
    replay. If that processor raises, the admission must be undone — otherwise
    the conversation is stranded on ``processing`` forever and every client
    shows a stuck "Processing" card. The compare-and-swap only rolls back a
    generation that is still processing, so a concurrent completion, discard,
    or newer generation always wins.
    """
    return conversations_db.claim_conversation_status(
        uid,
        conversation_id,
        ConversationStatus.processing,
        ConversationStatus.in_progress,
    )


def _processing_lease_renewal_interval() -> float:
    """Seconds between admission-lease renewals for a live synchronous processor.

    Renewed well within the crash-orphan recovery floor, so a processor that is
    still alive always looks fresh to the sweep and can never be terminalized,
    while a hard-crashed processor stops renewing and its lease ages out.
    """
    stale_after = jobs_db.get_stale_processing_orphan_after()
    return max(60.0, stale_after.total_seconds() / 4.0)


def _run_processing_lease_heartbeat(
    uid: str,
    conversation_id: str,
    *,
    stop_event: threading.Event,
    wait,
    renew,
    interval: float,
) -> None:
    """Renew the admission lease until the guarded block signals stop.

    ``wait`` is ``stop_event.wait``: it returns ``True`` the moment the processor
    finishes (or raises), so the loop exits without a trailing renewal. Returning
    ``False`` means the interval elapsed with no stop signal -> renew the lease.
    A persistent renewal error stops the heartbeat so a failing write cannot hot-loop.
    """
    while not stop_event.is_set():
        if wait(interval):
            return
        try:
            renew(uid, conversation_id)
        except Exception:
            logger.exception('processing lease renewal failed uid=%s conversation=%s', uid, conversation_id)
            return


@contextmanager
def processing_admission_guard(
    uid: str, conversation_id: str, *, rollback_on_failure: bool = True, log_errors: bool = True
):
    """Guard an inline (in-request) processing run against stranding its admission.

    Wrap the synchronous ``process_conversation`` call with this; if it raises,
    the lifecycle owner rolls the admission back to ``in_progress`` and re-raises.
    A rollback error (e.g. the conversation was deleted mid-processing) is
    logged instead of replacing the original processing exception.
    With rollback disabled, a producer that logs its own failure can also
    disable this guard's error log.

    While the guarded block runs, a daemon heartbeat renews the server-owned
    admission lease (``processing_admitted_at``). A live — even slow — processor
    therefore always looks fresh to the crash-orphan sweep and can never be
    terminalized; only a processor that hard-crashes stops renewing, so its lease
    ages out and the row becomes a recoverable orphan. The exact-generation fence
    in ``complete_orphan_conversation`` is the second layer of defense.
    """
    stop_event = threading.Event()
    interval = _processing_lease_renewal_interval()
    thread = threading.Thread(
        target=_run_processing_lease_heartbeat,
        args=(uid, conversation_id),
        kwargs={
            'stop_event': stop_event,
            'wait': stop_event.wait,
            'renew': jobs_db.renew_processing_lease,
            'interval': interval,
        },
        name=f'processing-lease-{conversation_id}',
        daemon=True,
    )
    thread.start()
    try:
        yield
    except BaseException as error:
        # The composition boundary already logged a typed BYOK account-state halt
        # or a retryable transient provider halt by its bounded class; a
        # traceback here would re-emit the chained provider error body for a
        # fault the caller is expected to retry.
        log_failure = (
            logger.warning
            if (
                not isinstance(error, Exception)
                or is_byok_account_state_http_exception(error)
                or is_retryable_processing_http_exception(error)
            )
            else logger.exception
        )
        if rollback_on_failure:
            try:
                rolled_back = rollback_processing_admission(uid, conversation_id)
            except Exception as rollback_error:
                # Same bounded-class selection: while an account-state halt is
                # being handled, an exception traceback here would format the
                # rollback error's implicit __context__ chain back to the
                # original HTTPException and its provider error body.
                log_failure(
                    'processing admission rollback failed uid=%s conversation=%s rollback_error=%s: %s',
                    uid,
                    conversation_id,
                    type(rollback_error).__name__,
                    rollback_error,
                )
                rolled_back = False
            log_failure(
                'synchronous conversation processing failed uid=%s conversation=%s rolled_back=%s',
                uid,
                conversation_id,
                rolled_back,
            )
        elif log_errors:
            log_failure(
                'synchronous conversation processing failed uid=%s conversation=%s (no rollback: producer owns recovery)',
                uid,
                conversation_id,
            )
        raise
    finally:
        stop_event.set()
        thread.join(timeout=max(5.0, interval))


def fail_and_discard_processing(uid: str, conversation_id: str) -> bool:
    """Atomically close a still-current failed finalization generation.

    A worker can exhaust its durable delivery budget while its conversation is
    processing. The compare-and-swap fences a stale worker from hiding a newer
    or already-completed generation.
    """
    claimed = conversations_db.claim_conversation_status(
        uid,
        conversation_id,
        ConversationStatus.processing,
        ConversationStatus.failed,
        extra_updates={'discarded': True},
    )
    if claimed:
        # This path flips `discarded` outside update_conversation /
        # set_conversation_as_discarded, so their index hooks never run.
        try:
            from utils.conversations.typesense_index import sync_conversation_index_after_write

            sync_conversation_index_after_write(uid, conversation_id)
        except Exception:
            logger.warning('failed-finalization Typesense sync failed uid=%s conversation_id=%s', uid, conversation_id)
    return claimed


def reacquire_deferred_processing(uid: str, conversation_id: str, admitted_at: datetime | None = None) -> bool:
    """Atomically claim deferred ownership and renew the admission lease.

    ``deferred=True`` is also the ownership fence, so two concurrent first
    opens cannot both launch enrichment. A completed deferred row is an
    explicit failed-attempt terminal and may be reopened for retry.
    """
    return jobs_db.reacquire_deferred_processing(uid, conversation_id, admitted_at=admitted_at)


def recover_deferred_processing_failure(
    uid: str,
    conversation_id: str,
    *,
    expected_admitted_at: datetime | None = None,
    expected_idle_open_at: datetime | None = None,
    error: BaseException | None = None,
) -> bool:
    """Atomically re-arm deferred enrichment and expose a non-spinning terminal.

    A timed-out call on the person's own key is not re-armed: every open would charge them again.

    The paired status/flag mutation belongs here rather than in a router so a
    partial recovery write cannot strand a row in ``processing`` while the
    stale sweep intentionally excludes deferred conversations.
    """
    return jobs_db.recover_deferred_processing_failure(
        uid,
        conversation_id,
        expected_admitted_at=expected_admitted_at,
        expected_idle_open_at=expected_idle_open_at,
        **({'rearm': False} if is_own_key_timeout(error) else {}),
    )


def begin_merge(uid: str, conversation_id: str) -> bool:
    return transition(
        uid,
        conversation_id,
        ConversationStatus.merging,
        expected=ConversationStatus.completed,
        expected_fields={'deleted': False, 'is_locked': False},
        allow_discarded=True,
    )


def discard(uid: str, conversation_id: str) -> None:
    """Discard is terminal and deliberately cannot be undone by a generic write."""
    conversations_db.set_conversation_as_discarded(uid, conversation_id)


def rule_discard_outcome(
    uid: str,
    conversation_id: str,
    relevance_decision: dict[str, Any],
    *,
    expected_sync_content_revision: Optional[int] = None,
) -> str:
    """Report whether the rule discard wrote, was already stored, or was refused."""
    return conversations_db.rule_discard_outcome(
        uid,
        conversation_id,
        relevance_decision,
        expected_sync_content_revision=expected_sync_content_revision,
    )


def discard_by_relevance(
    uid: str,
    conversation_id: str,
    relevance_decision: dict[str, Any],
    *,
    expected_sync_content_revision: Optional[int] = None,
) -> bool:
    """A relevance verdict reached after the fact; never overrides a restore."""
    return conversations_db.discard_by_relevance(
        uid,
        conversation_id,
        relevance_decision,
        expected_sync_content_revision=expected_sync_content_revision,
    )


def restore_discarded(uid: str, conversation_id: str) -> bool:
    """Register recording debt before an explicit restore makes the row visible."""

    # Raw document read: the pre-read needs only the row's own fields, and the
    # photo-attaching getter would add a query this path does not need.
    snapshot = (
        conversations_db.db.collection('users')
        .document(uid)
        .collection(conversations_db.conversations_collection)
        .document(conversation_id)
        .get()
    )
    current = snapshot.to_dict() if snapshot.exists else None
    if not current or conversations_db.is_soft_deleted(current):
        return False

    def register(tx):
        from utils.batch_pipeline.live import register_recording

        current = tx.get('conversations', f'{uid}/{conversation_id}')
        if not current or conversations_db.is_soft_deleted(current):
            return None
        if current.get('record_lane_owner') != 'batch_live_v1':
            return True
        # The finalizer's proven-empty predicate, plus the capture's own audio-closed
        # gate: an open archive still registers, because the batch drain owns its
        # upload barrier.
        if server_batch.proven_empty(current) and current.get('record_audio_closed') is True:
            return True
        # A projected row was already fulfilled. Its receipt expires after 45 days,
        # and register_recording dedupes only against the job, so a new obligation
        # here would transcribe the audio again. record_projection_revision is the
        # projected marker (utils/conversations/phase.py).
        if current.get('record_projection_revision'):
            return True
        current['id'] = conversation_id
        return register_recording(uid, current, transaction=tx, restoring=True)

    if current.get('record_lane_owner') == 'batch_live_v1':
        try:
            registered = FirestoreStore(f'batch_pipeline_{current_stage()}').run(register)
        except BatchPrivacyBlocked as error:
            raise RestoredRecordingRegistrationUnavailable('recording registration refused; retry restore') from error
        if registered is None:
            return False
        if not registered:
            raise RestoredRecordingRegistrationUnavailable('recording registration refused; retry restore')
    # A crash here leaves at most one idempotent obligation parked behind the
    # discarded row. Seal/partial workers refuse it until metadata commits.
    try:
        return conversations_db.restore_conversation_from_discarded(uid, conversation_id)
    except Exception as error:
        raise RestoredRecordingRegistrationUnavailable('restore metadata unavailable; retry restore') from error


def open_recording_session(
    uid: str,
    recording_session_id: str,
    proposed_conversation_id: str,
    *,
    firestore_client: Any = None,
    include_conversation_snapshot: bool = False,
) -> dict[str, Any]:
    """Open or resume a durable session through the single lifecycle owner.

    Shadow mode observes binding conflicts while preserving the legacy proposed
    route. Enforce mode fails closed to the canonical durable conversation.
    """
    try:
        binding = recording_sessions_db.create_or_get_recording_session(
            uid,
            recording_session_id,
            proposed_conversation_id,
            firestore_client=firestore_client,
            include_conversation_snapshot=include_conversation_snapshot,
        )
    except Exception:
        if recording_session_mode() == 'enforce':
            raise
        record_fallback(
            component='other',
            from_mode='recording_session',
            to_mode='legacy_pointer',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        logger.exception(
            'recording session persistence failed; retaining shadow legacy route uid=%s session=%s',
            uid,
            recording_session_id,
        )
        return {
            'recording_session_id': recording_session_id,
            'conversation_id': proposed_conversation_id,
            'lifecycle_version': None,
            'lifecycle_phase': None,
            'lifecycle_sequence': None,
            'mapping_conflict': False,
        }
    if binding['mapping_conflict']:
        record_fallback(
            component='other',
            from_mode='legacy_pointer',
            to_mode='recording_session',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        logger.warning(
            'recording session binding conflict uid=%s session=%s proposed=%s canonical=%s',
            uid,
            recording_session_id,
            proposed_conversation_id,
            binding['conversation_id'],
        )
        if recording_session_mode() in {'shadow', 'dual_write'}:
            # Compatibility routing must not borrow the canonical session's
            # ordered envelope for a different legacy conversation. The
            # client receives the pre-envelope route until enforce cutover.
            return dict(binding) | {
                'conversation_id': proposed_conversation_id,
                'lifecycle_version': None,
                'lifecycle_phase': None,
                'lifecycle_sequence': None,
            }
    return dict(binding)


def record_recording_session_event(
    uid: str,
    recording_session_id: str,
    conversation_id: str,
    phase: recording_sessions_db.RecordingPhase,
    *,
    firestore_client: Any = None,
) -> dict[str, Any] | None:
    """Persist and return an ordered client envelope, discarding stale callbacks."""
    try:
        event = recording_sessions_db.record_lifecycle_event(
            uid,
            recording_session_id,
            conversation_id,
            phase,
            firestore_client=firestore_client,
        )
    except Exception:
        if recording_session_mode() == 'enforce':
            raise
        record_fallback(
            component='other',
            from_mode='recording_session',
            to_mode='legacy_pointer',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        logger.exception(
            'recording session event persistence failed; emitting shadow legacy event uid=%s session=%s',
            uid,
            recording_session_id,
        )
        return {
            'recording_session_id': recording_session_id,
            'conversation_id': conversation_id,
            'lifecycle_version': None,
            'lifecycle_phase': None,
            'lifecycle_sequence': None,
        }
    if event['accepted']:
        return dict(event)
    record_fallback(
        component='other',
        from_mode='recording_session',
        to_mode='event_discarded',
        reason='other',
        outcome='degraded',
        log=logger,
    )
    logger.warning(
        'recording session event discarded uid=%s session=%s conversation=%s reason=%s',
        uid,
        recording_session_id,
        conversation_id,
        event['discard_reason'],
    )
    if recording_session_mode() in {'shadow', 'dual_write'}:
        # Dual-write continues the legacy route on an identity mismatch. The
        # canonical session has correctly rejected this event, but suppressing
        # the legacy envelope would strand the current desktop completion flow.
        return {
            'recording_session_id': recording_session_id,
            'conversation_id': conversation_id,
            'lifecycle_version': None,
            'lifecycle_phase': None,
            'lifecycle_sequence': None,
        }
    return None


def renew_live_recording_session_lease(
    uid: str,
    recording_session_id: str,
    conversation_id: str,
    *,
    firestore_client: Any = None,
) -> bool:
    """Keep an actively audio-producing recording fenced from stale recovery."""
    try:
        return recording_sessions_db.renew_recording_session_lease(
            uid,
            recording_session_id,
            conversation_id,
            firestore_client=firestore_client,
        )
    except Exception:
        if recording_session_mode() == 'enforce':
            raise
        logger.exception(
            'recording session lease renewal failed uid=%s session=%s conversation=%s',
            uid,
            recording_session_id,
            conversation_id,
        )
        return False


def tombstone_recording_session(
    uid: str,
    recording_session_id: str,
    conversation_id: str,
    *,
    firestore_client: Any = None,
) -> dict[str, Any] | None:
    """Terminally close an empty listen generation before its row is deleted."""
    return record_recording_session_event(
        uid,
        recording_session_id,
        conversation_id,
        'discarded',
        firestore_client=firestore_client,
    )


def delete_empty_recording_conversation(
    uid: str,
    conversation_id: str,
    recording_session_id: str | None,
    *,
    recovery_cutoff: datetime | None = None,
    require_expired_recording_lease: bool = False,
    firestore_client: Any = None,
    allow_empty_server_batch: bool = False,
    transaction_guard: Any = None,
) -> bool:
    """Delete only a still-empty listen generation and tombstone it atomically."""
    recovery_guards: dict[str, Any] = {}
    if require_expired_recording_lease:
        recovery_guards = dict(recovery_cutoff=recovery_cutoff, require_expired_recording_lease=True)
    if firestore_client is not None:
        recovery_guards['firestore_client'] = firestore_client
    if transaction_guard is not None:
        recovery_guards['transaction_guard'] = transaction_guard
    if allow_empty_server_batch:
        recovery_guards['allow_empty_server_batch'] = True
    deleted = recording_sessions_db.tombstone_and_delete_empty_conversation(
        uid,
        conversation_id,
        recording_session_id,
        **recovery_guards,
    )
    if deleted:
        # Remove the search projection before photo cleanup: a later
        # cleanup failure must not leave the deleted conversation indexed.
        # This path deletes the Firestore row in its own transaction inside
        # recording_sessions_db, so conversations_db.delete_conversation's
        # index cleanup never runs.
        try:
            from utils.conversations.typesense_index import delete_conversation_index_doc

            delete_conversation_index_doc(uid, conversation_id)
        except Exception:
            logger.warning('empty-recording Typesense delete failed uid=%s conversation_id=%s', uid, conversation_id)
        # Parent deletion is transactionally fenced with content writes; photos
        # are a subcollection and need their physical cleanup afterwards.
        conversations_db.delete_conversation_photos(uid, conversation_id)
        _log_retained_empty_recording_audio(uid, conversation_id)
    return deleted


def _log_retained_empty_recording_audio(uid: str, conversation_id: str) -> None:
    """System-initiated teardown preserves audio independently of row contents."""
    if default_on('RECORD_READ_CUT_ENABLED'):
        logger.info('Retained audio for empty conversation retained_raw_objects=unmeasured count_error=none')
        return
    count: int | str = 'unknown'
    count_error = 'none'
    try:
        count = count_retained_raw_conversation_objects(uid, conversation_id)
    except Exception as error:
        # The row is already gone. A failed inventory cannot change that outcome.
        count_error = type(error).__name__
    logger.info(
        'Retained audio for empty conversation uid=%s conversation_id=%s retained_raw_objects=%s count_error=%s',
        uid,
        conversation_id,
        count,
        count_error,
    )


def open_live_recording_session(
    uid: str,
    recording_session_id: str,
    proposed_conversation_id: str,
    *,
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Open a live binding or require a fresh generation for a missing old row.

    A recording-session document can outlive a deliberately deleted empty
    conversation. Such a binding is a tombstone, never an authority to create
    the old conversation ID again.
    """
    existing = recording_sessions_db.get_recording_session(
        uid,
        recording_session_id,
        firestore_client=firestore_client,
    )
    binding = open_recording_session(
        uid,
        recording_session_id,
        proposed_conversation_id,
        firestore_client=firestore_client,
        include_conversation_snapshot=True,
    )
    transactional_conversation_known = bool(binding.get('conversation_snapshot_known'))
    transactional_conversation = binding.get('conversation_snapshot')
    if existing is None:
        result = dict(binding) | {'requires_rollover': False}
        if transactional_conversation_known:
            result['conversation_snapshot'] = transactional_conversation
            result['conversation_snapshot_known'] = True
        return result

    conversation = transactional_conversation
    if not transactional_conversation_known:
        conversation = conversations_db.get_conversation(
            uid, existing['conversation_id'], read_site=FirestoreReadSite.LIFECYCLE_OPEN_LIVE_SESSION_BINDING
        )
    if conversation is not None:
        return dict(binding) | {
            'requires_rollover': False,
            'conversation_snapshot': conversation,
            'conversation_snapshot_known': True,
        }

    if existing['lifecycle_phase'] not in _TERMINAL_RECORDING_SESSION_PHASES:
        tombstone_recording_session(
            uid,
            recording_session_id,
            existing['conversation_id'],
            firestore_client=firestore_client,
        )
    return dict(binding) | {'requires_rollover': True}


def _finalization_decision_state(conversation: Mapping[str, Any], conversation_id: str) -> FinalizationDecisionState:
    if conversation.get('discarded'):
        return FinalizationDecisionState(phase=LifecyclePhase.DISCARDED, terminal_outcome=LifecyclePhase.DISCARDED)
    status = str(conversation.get('status') or ConversationStatus.in_progress.value)
    revision = int(conversation.get('finalization_revision') or 0) + 1
    fanout_key = f'conversation:{conversation_id}:finalization:{revision}'
    if status == ConversationStatus.completed.value:
        return FinalizationDecisionState(phase=LifecyclePhase.COMPLETED, terminal_outcome=LifecyclePhase.COMPLETED)
    if status == ConversationStatus.failed.value:
        return FinalizationDecisionState(phase=LifecyclePhase.FAILED, terminal_outcome=LifecyclePhase.FAILED)
    if status == ConversationStatus.processing.value:
        return FinalizationDecisionState(
            phase=LifecyclePhase.PROCESSING,
            emitted_fanout_keys=frozenset({fanout_key}),
        )
    return FinalizationDecisionState()


def _finalization_admission(
    conversation: Mapping[str, Any],
    conversation_id: str,
) -> jobs_db.FinalizationAdmission:
    """Run the pure reducer against the transaction's authoritative snapshot."""
    revision = int(conversation.get('finalization_revision') or 0) + 1
    fanout_key = f'conversation:{conversation_id}:finalization:{revision}'
    decision = decide_finalization(
        _finalization_decision_state(conversation, conversation_id),
        FinalizationEvent.FINALIZE,
        conversation_id=conversation_id,
        fanout_key=fanout_key,
    )
    return {
        'accepted': decision.fanout_key is not None,
        'terminal': decision.reason == 'terminal',
        'reason': decision.reason,
        'fanout_key': decision.fanout_key,
    }


def claim_finalization_fanout(
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    *,
    expected_discarded: bool = False,
    firestore_client: Any = None,
) -> jobs_db.FinalizationFanoutClaim:
    """Claim the durable external-integration fanout through the lifecycle owner."""
    return jobs_db.claim_finalization_fanout(
        job_id,
        dispatch_generation,
        lease_epoch,
        expected_discarded=expected_discarded,
        firestore_client=firestore_client,
    )


def complete_finalization_fanout(
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
) -> bool:
    """Persist completion only after the idempotency-keyed fanout succeeds."""
    return jobs_db.mark_finalization_fanout_completed(
        job_id,
        dispatch_generation,
        lease_epoch,
    )


def complete_discarded_server_batch_fanout(
    uid: str,
    conversation_id: str,
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
) -> bool:
    """Close a discarded zero-preview fanout; the still-bound parent leaves processing."""
    return jobs_db.mark_discarded_server_batch_fanout_completed(
        uid,
        conversation_id,
        job_id,
        dispatch_generation,
        lease_epoch,
    )


def complete_fenced_finalization(job_id: str, dispatch_generation: int, lease_epoch: int) -> bool:
    """Close a current finalization lease when durable state fenced its fanout."""
    return jobs_db.mark_finalization_fenced(job_id, dispatch_generation, lease_epoch)


def request_finalization(
    uid: str,
    conversation_id: str,
    *,
    has_byok_keys: bool,
    listen_local_byok: bool = False,
    trigger: ProcessingTrigger = ProcessingTrigger.CAPTURE_END,
    extra_updates: Mapping[str, Any] | None = None,
    require_cloud_tasks: bool = False,
    client_kind: object = 'unknown',
    app_build: object = 'unknown',
    recovery_cutoff: datetime | None = None,
    require_expired_recording_lease: bool = False,
    firestore_client: Any = None,
    expected_update_time: datetime | None = None,
    backfill_run_id: str | None = None,
    expected_session_revision: str | None = None,
    allow_pilot_clock_fallback: bool = False,
    selfheal_pilot_id: str | None = None,
) -> dict[str, Any]:
    """Atomically admit finalization and choose its sole durable handoff route."""
    if trigger is ProcessingTrigger.SILENT_BACKFILL and not require_cloud_tasks:
        raise FinalizationDispatchUnavailable('silent backfill requires durable Cloud Tasks')
    if require_cloud_tasks and not (
        is_listen_finalization_dispatch_configured() and is_listen_finalization_dispatch_enabled()
    ):
        # A REST request has no pusher session to execute an inline handoff.
        # Reject before mutating the conversation instead of persisting work
        # that this deployment cannot recover or dispatch.
        raise FinalizationDispatchUnavailable('durable conversation finalization worker is not configured')

    backfill_fence: jobs_db.BackfillAdmissionFence = {}
    if trigger is ProcessingTrigger.SILENT_BACKFILL:
        backfill_fence = {
            'expected_update_time': expected_update_time,
            'backfill_run_id': backfill_run_id,
            'expected_session_revision': expected_session_revision,
        }
    try:
        intent = jobs_db.create_or_get_finalization_intent(
            uid,
            conversation_id,
            requires_byok=has_byok_keys,
            finalization_admission=lambda conversation: _finalization_admission(conversation, conversation_id),
            trigger=trigger,
            extra_updates=extra_updates,
            recovery_cutoff=recovery_cutoff if is_recovery_trigger(trigger) else None,
            firestore_client=firestore_client,
            **backfill_fence,
            require_expired_recording_lease=require_expired_recording_lease,
            allow_pilot_clock_fallback=allow_pilot_clock_fallback,
            selfheal_pilot_id=selfheal_pilot_id,
        )
    except FirestoreContentionExhausted as error:
        # An exhausted contention budget is a clean retry boundary: no outbox
        # mutation committed, so callers must not fall back to inline work.
        raise FinalizationDispatchUnavailable('durable finalization admission is temporarily contended') from error
    # The outbox transaction is the authoritative acceptance boundary. Count
    # only newly-created jobs so an idempotent re-dispatch cannot inflate traffic.
    if intent.get('created'):
        _record_ledger_end(uid, conversation_id, trigger, firestore_client)
        record_journey_accepted('capture_finalization')
        record_client_journey_accepted(
            'conversation_finalization',
            bounded_client_kind(client_kind),
        )
        record_product_event(
            'conversation_finalized',
            client_kind=bounded_client_kind(client_kind),
            app_build=app_build if isinstance(app_build, str) else None,
            outcome='ok',
        )
    status = intent['status']
    if intent['job_id'] is None or status in {'missing', 'no_content', 'deferred', 'completed', 'dead_letter'}:
        return dict(intent) | {'route': 'noop'}

    if intent['requires_byok']:
        if not has_byok_keys:
            record_fallback(
                component='pusher',
                from_mode='cloud_tasks',
                to_mode='blocked_byok',
                reason='byok',
                outcome='degraded',
                log=logger,
            )
            return dict(intent) | {'route': 'blocked_byok'}
        resumed = jobs_db.resume_blocked_byok_job_for_live_session(intent['job_id'], firestore_client=firestore_client)
        if listen_local_byok:
            route = 'listen_local' if resumed['job_id'] and resumed['dispatch_generation'] is not None else 'noop'
            return dict(resumed) | {'route': route}
        return dict(resumed) | {'route': 'pusher'}

    if not is_listen_finalization_dispatch_enabled():
        return dict(intent) | {'route': 'pusher'}

    try:
        from utils.conversations.demand_processing import schedule
        from utils.cloud_tasks import listen_finalization_binding

        generation = int(intent['dispatch_generation'] or 1)
        if schedule(
            uid,
            intent['job_id'],
            {'job_id': intent['job_id'], 'dispatch_generation': generation},
            listen_finalization_binding(),
            f"listen-finalization-{intent['job_id']}-{generation}",
        ):
            return dict(intent) | {'route': 'cloud_tasks'}
        enqueue_listen_finalization_job(intent['job_id'], generation)
    except Exception:
        record_fallback(
            component='pusher',
            from_mode='cloud_tasks',
            to_mode='durable_queued',
            reason='enqueue_failed',
            outcome='degraded',
            log=logger,
        )
        logger.exception('listen finalization enqueue failed job=%s', intent['job_id'])
        return dict(intent) | {'route': 'queued'}
    return dict(intent) | {'route': 'cloud_tasks'}


def get_finalization_status(uid: str, conversation_id: str) -> dict[str, Any] | None:
    conversation = conversations_db.get_conversation(uid, conversation_id)
    return finalization_status.project(uid, conversation_id, conversation)


# The end that fired, typed for the ledger. A bare capture end (a socket
# closing) is not user intent and stays unknown; only an explicit client
# finalize is the user's, and server recovery is the silence backstop.
_TRIGGER_END_TYPES = {
    ProcessingTrigger.CLIENT_FINALIZE: 'user_initiated',
    ProcessingTrigger.SERVER_RECOVERY: 'silence_backstop',
    ProcessingTrigger.CAPTURE_END: 'unknown',
}


def _record_ledger_end(uid: str, conversation_id: str, trigger: Any, firestore_client: Any) -> None:
    """Stamp the ledger with the server-known end at the instant its intent is accepted."""
    end_type = _TRIGGER_END_TYPES.get(trigger)
    if end_type is None:
        return  # Reprocess, merge and backfill triggers are not ends of a recording.
    now = datetime.now(timezone.utc).timestamp()
    pipeline_ledger.record_end(
        uid, conversation_id, end_type=end_type, end_at=now, end_observed_at=now, firestore_client=firestore_client
    )


def _ledger_terminal(
    uid: str, conversation_id: str, stage: str, *, firestore_client: Any = None, **fields: Any
) -> None:
    """Record a reversible hide as the capture's ledger terminal, after the real close commits.

    Fenced like every ledger write: nothing is written for a conversation
    deleted since the close, or for an account being wiped. A later restore
    needs no ledger undo: the restored capture's next real transition re-opens
    the row with its own higher source revision.
    """
    client = firestore_client or get_firestore_client()
    user_ref = client.collection('users').document(uid)
    pipeline_ledger.advance(
        uid,
        conversation_id,
        stage,
        reason=stage,
        source_ref=user_ref.collection('conversations').document(conversation_id),
        owner_ref=user_ref,
        firestore_client=client,
        **fields,
    )


def close_stuck_backfill_noise(
    uid: str,
    conversation_id: str,
    *,
    expected_revision: str,
    cutoff: datetime,
    expected_session_revision: str | None,
    run_id: str,
    firestore_client: Any = None,
) -> str:
    """Lifecycle owner for the operator's approved metadata-only close."""
    committed = stuck_backfill_db.close_noise(
        uid,
        conversation_id,
        expected_revision=expected_revision,
        cutoff=cutoff,
        expected_session_revision=expected_session_revision,
        run_id=run_id,
        firestore_client=firestore_client,
    )
    _ledger_terminal(uid, conversation_id, pipeline_ledger.NOISE, firestore_client=firestore_client)
    return committed


def restore_stuck_backfill_noise(
    uid: str,
    conversation_id: str,
    *,
    expected_closed_revision: str,
    run_id: str,
    firestore_client: Any = None,
) -> None:
    """Restore only the unchanged metadata generation closed by this run."""
    stuck_backfill_db.restore_noise(
        uid,
        conversation_id,
        expected_closed_revision=expected_closed_revision,
        run_id=run_id,
        firestore_client=firestore_client,
    )


def close_no_speech_capture(
    uid: str,
    conversation_id: str,
    *,
    expected_revision: str,
    run_id: str,
    speech_seconds: float,
    audio_seconds: float,
    firestore_client: Any = None,
    expected_privacy_generation: int | None = None,
) -> str:
    """Lifecycle owner for the reversible no-speech terminal.

    The caller has already proven strict-VAD speech below ten seconds on the
    retained audio. Audio and content are untouched; the marker records the
    prior lifecycle fields for the operator undo.
    """
    committed = no_speech_terminal_db.close_no_speech(
        uid,
        conversation_id,
        expected_revision=expected_revision,
        run_id=run_id,
        speech_seconds=speech_seconds,
        audio_seconds=audio_seconds,
        firestore_client=firestore_client,
        expected_privacy_generation=expected_privacy_generation,
    )
    _ledger_terminal(
        uid,
        conversation_id,
        pipeline_ledger.NO_SPEECH,
        firestore_client=firestore_client,
        speech_seconds=speech_seconds,
        has_speech=False,
        speech_basis='vad',
    )
    return committed


def commit_v3_projection(
    uid,
    token,
    recordings,
    existing,
    rows,
    cache,
    *,
    clear_pending=True,
    remove=(),
    removed_ids=None,
    retire=None,
    settle=None,
    key='builder',
    bounded_pending_limit=None,
    unlocked_page=None,
):
    """The lifecycle owner delegates the atomic derived-row/claim transaction."""
    from database import conversations_v3

    return conversations_v3.commit_projection(
        uid,
        token,
        recordings,
        existing,
        rows,
        cache,
        clear_pending=clear_pending,
        remove=remove,
        removed_ids=removed_ids,
        retire=retire,
        key=key,
        **({'settle': settle} if settle else {}),
        **({'bounded_pending_limit': bounded_pending_limit} if bounded_pending_limit is not None else {}),
        **({'unlocked_page': unlocked_page} if unlocked_page is not None else {}),
    )
