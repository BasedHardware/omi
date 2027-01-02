"""Shared persisted-conversation finalizer for pusher and Cloud Tasks workers.

This is intentionally not callable from the listen WebSocket as a local
fallback.  Callers must first own a durable finalization job lease.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal
from enum import Enum

from fastapi import HTTPException
from config import historical_tier, listen_reconnect
from utils.llm import structure_flex
from config.batch_pipeline import RecordOwnerContention
from config.merge_before_processing import enabled as merge_before_processing_enabled
from utils.llm.background_flex import MEMORY_FEATURES, background_flex
from utils.enrichment.admission import ConversationAbsorbed
from config.server_batch import owned as server_batch_owned
from config.server_batch import has_audio as server_batch_has_audio
from config.server_batch import has_retained_audio as server_batch_has_retained_audio
from config.server_batch import live_audio_uncommitted as server_batch_live_audio_uncommitted
from config.server_batch import no_live_audio_evidence, producer_drained
from config.server_batch import proven_empty as server_batch_proven_empty
from config.rollout_cohorts import warm_rollout_cohorts

from utils.conversations import recording_state
from models.finalization_owner import REFUSAL as FINALIZATION_OWNER_REFUSAL
from models.finalization_owner import FinalizationOwnedElsewhere, python_owns_finalization
from utils.sync.processing_hold import ProcessingDeferred
from database.firestore_workload import Workload, firestore_workload
from database import conversations as conversations_db
from database import conversation_tombstones
from database import finalization_tasks, server_batch_audio
from database.conversation_effect_fence import ConversationEffectFenced, UndeletedConversation
from database.audio_timeline import chunk_span, span_valid
from utils.other.storage import list_audio_chunks
from database import conversation_finalization_jobs as finalization_jobs_db
from database.firestore_read_metrics import FirestoreReadSite
from database.go_conversation_purge import GO_SESSION_BINDING, go_bound
from database.redis_db import get_cached_user_geolocation
from models.conversation_enums import ConversationStatus
from models.geolocation import Geolocation
from utils.app_integrations import trigger_external_integrations
from utils.conversations.deleted_upload import remove_deleted_upload
from utils.conversations import speaker_budget
from utils.conversations.factory import deserialize_conversation
from utils.conversations.duplicate_capture import link_duplicate_captures
from utils.conversations.location import async_resolve_geolocation
from utils.conversations.processing_trigger import is_recovery_trigger
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.selfheal_pilot_accounting import cost_row_scope
from utils.conversations.recovery import recovery_minimum_terminal_enabled, sealed_native_capture_owes_transcript
from utils.conversations.smart_merge import (
    _INCOMPLETE_CODES,  # pyright: ignore[reportPrivateUsage] — the closed incomplete-code set this boundary must reuse, never re-declare
    SmartMergeIncomplete,
    _incomplete_cause,  # pyright: ignore[reportPrivateUsage]
    smart_merge_step,
)
from utils.conversations.sync_hold_completion import complete_explicit
from utils.conversations.smart_merge_policy import is_donor
from utils.conversations.meeting_evidence_admission import await_meeting_evidence
from utils.conversations.meeting_receipt import record_finalized_meeting_receipt
from utils.conversations.minimum_derived import is_server_minimum
from utils.conversations.process_conversation import (
    DerivedEffectsDisposition,
    TERMINAL_NO_DERIVED_EFFECTS_FIELD,
    extract_memories,
    process_conversation,
    replay_finalization_tasks,
    save_structured_vector,
)
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations.lifecycle_clocks import overlap_snapshot
from utils.conversations.summary_delivery import finalization_pending, python_ordinary_sync_source
from utils.executors import db_executor, lifecycle_executor, run_blocking, storage_executor
from utils.metrics import OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL
from utils.llm.gateway_error_contract import (
    GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL,
    is_retryable_processing_http_exception,
)
from utils.observability.finalization import (
    RECORD_LIVE_AUDIO_MISSING,
    RECORD_REGISTER_REFUSED,
    classify_finalization_failure,
    finalization_diagnostic_id,
    record_finalization_failure,
)
from utils.conversations.capture_group_notes_refresh import refresh_primary_notes
from utils.speaker_learning_jobs import schedule_person_voice_learning_retry
from services.conversation_keyframes import ensure_conversation_keyframe_job, reconcile_conversation_keyframe_jobs

from utils.retrieval.frame_request_authority import resolve_frame_request_authority
from utils.observability.fallback import record_fallback
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.batch_pipeline.live import register_recording, reserve_recording

logger = logging.getLogger(__name__)


def _save_summary_vector_fail_soft(uid: str, conversation) -> None:
    """Provider errors are counted by the writer; never propagate to finalization."""
    if historical_tier.is_historical(conversation):
        return
    if is_server_minimum(conversation):
        OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='skipped_server_minimum').inc()
        return
    if getattr(conversation, 'processing_deferred', False) is True:
        OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='skipped_processing_deferred').inc()
        return
    try:
        if save_structured_vector(uid, conversation) is False:
            # The writer counts a missing index as error. Keep that bounded outcome.
            logger.warning('summary_vector outcome=error exception_type=IndexUnavailable')
            record_fallback(
                component='conversation_finalization',
                from_mode='none',
                to_mode='none',
                reason='other',
                outcome='degraded',
                log=logger,
            )
    except Exception as error:
        logger.warning('summary_vector outcome=error exception_type=%s', type(error).__name__)
        record_fallback(
            component='conversation_finalization',
            from_mode='none',
            to_mode='none',
            reason='other',
            outcome='degraded',
            log=logger,
        )


class ServerBatchArchiveNotClosed(RuntimeError):
    """The batch producer has not published the archive-close barrier."""


class ConversationFinalizationError(RuntimeError):
    """A persisted-conversation failure classified by its owning entrypoint.

    Generic processing_failed wrappers retain their exception chain; absent
    evidence of a transient cause, entrypoints apply the deterministic cap.
    """

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class ConversationFinalizationDisposition(str, Enum):
    completed = 'completed'
    fenced = 'fenced'
    deferred = 'deferred'
    discarded = 'discarded'


def _go_holds_only_audio(row: dict[str, Any]) -> bool:
    """True when a Go upload holds this recording's only audio and no live audio can still be committed.

    ``server_batch_audio_received`` alone is not proof: a refused first-frame mark leaves it false while the
    listen session holds frames. The reconnect producer is: once its row leaves ``in_progress``, the archive
    transactions require a durable first-frame mark for a first commit. Unacknowledged frames stay on the phone.
    """
    return bool(
        row.get(GO_SESSION_BINDING)
        and listen_reconnect.producer(row)
        and row.get('record_audio_closed') is True
        and no_live_audio_evidence(row)
    )


def _record_registration_required(row: dict[str, Any]) -> bool:
    """Retain required audio obligations; discarded, proven-empty and Go-only rows have none."""
    return (
        row.get('record_lane_owner') == 'batch_live_v1'
        and not row.get('uses_custom_stt')
        and not row.get('discarded')
        and not server_batch_proven_empty(row)
        and not _go_holds_only_audio(row)
        and not (
            isinstance(row.get('live_archive_repair'), dict)
            and row['live_archive_repair'].get('state') == 'completed'
            and row.get('has_content') is True
        )
    )


# The listen session commits the audio it holds with the next frame after its rollover, or at teardown.
LIVE_ARCHIVE_COMMIT_WAIT_SECONDS = 3.0
LIVE_ARCHIVE_COMMIT_POLL_SECONDS = 0.5


async def _await_live_archive_commit(uid: str, conversation_id: str, conversation_data: dict) -> dict:
    """Wait for the live session to commit the audio of a recording finished inside its first archive window.

    Returns the newest row. A row deleted mid-wait returns the last one seen; the deferred replay's
    admission read then applies the missing-row handling.
    """
    deadline = asyncio.get_running_loop().time() + LIVE_ARCHIVE_COMMIT_WAIT_SECONDS
    while server_batch_live_audio_uncommitted(conversation_data) and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(LIVE_ARCHIVE_COMMIT_POLL_SECONDS)
        latest = await run_blocking(
            db_executor,
            conversations_db.get_conversation,
            uid,
            conversation_id,
            read_site=FirestoreReadSite.FINALIZER_JOB_REPLAY,
        )
        if not latest:
            break
        conversation_data = latest
    return conversation_data


async def _upload_was_deleted(uid: str, conversation_id: str, conversation_data: dict) -> bool:
    """A delete of an uploaded recording wins, by row id or by client session id.

    A tombstoned row id is left for the delete that owns it. Only the session id has no owner
    for the row, so this removes it. An unreadable legal hold raises: the job retries and nothing
    is erased.
    """
    session_id = (conversation_data.get('external_data') or {}).get('from_segments_client_session_id')
    if not session_id:
        return False

    def delete_wins() -> bool:
        if conversation_tombstones.is_deleted(uid, conversation_id):
            return True
        if not conversation_tombstones.is_deleted(uid, session_id):
            return False
        remove_deleted_upload(uid, conversation_id)
        return True

    return await run_blocking(db_executor, delete_wins)


def _live_archive_bounds(uid, cid):
    """One fresh inventory, including raw originals whose projection never landed."""
    skipped = []
    chunks = list_audio_chunks(
        uid,
        cid,
        timeout=10,
        max_count=4096,
        require_archive=True,
        include_raw=True,
        strict_raw=True,
        strict_refresh=True,
        skipped=skipped,
    )
    if not chunks:
        if skipped:
            raise ValueError('unresolved archive objects')
        return None
    spans = []
    for chunk in chunks:
        span = chunk_span(chunk)
        if not span:
            raise ValueError('missing archive bounds')
        start = span['start']
        end = start + span['samples'] / span['sample_rate']
        if not span_valid(start, end):
            raise ValueError('invalid archive bounds')
        spans.append((start, end))
    return min(a for a, _ in spans), max(b for _, b in spans)


async def _archive_window(uid, cid, row, job_id, generation, epoch, *, words=False, go_session_id=None):
    if row.get('finalization_job_id') != job_id:
        return 'wait'
    job = await run_blocking(db_executor, finalization_jobs_db.get_finalization_job, job_id)
    if not job or not finalization_jobs_db.live_archive_expired(row, job):
        return 'wait'
    try:
        bounds = await run_blocking(storage_executor, _live_archive_bounds, uid, cid)
    except Exception as error:
        logger.warning('event=live_archive_expiry outcome=lookup_failed type=%s', type(error).__name__)
        return 'wait'
    if not bounds and words:
        if not await run_blocking(
            db_executor,
            server_batch_audio.close_missing_window,
            uid,
            cid,
            job_id,
            generation,
            epoch,
            go_session_id=go_session_id,
            drained=producer_drained(row),
        ):
            return 'wait'
        return 'expired'
    outcome = await run_blocking(
        db_executor, finalization_jobs_db.resolve_live_archive, uid, cid, job_id, generation, epoch, row, bounds
    )
    logger.info('event=live_archive_expiry outcome=%s recording_hash=%s', outcome, finalization_diagnostic_id(cid))
    if outcome == 'changed':
        return 'wait'
    if outcome == 'salvaged':
        return 'ready'
    return outcome


async def _registration_window(
    uid, conversation_id, row, job_id, generation, epoch
) -> Literal['ready', 'wait', 'expired', 'protected']:
    """Wait before processing words. Audio-only captures keep their separate recovery path."""

    if not (
        _record_registration_required(row)
        and server_batch_owned(row)
        and row.get('private_cloud_sync_enabled')
        and not row.get('deleted')
        and not row.get('is_locked')
    ):
        return 'ready'

    go_session_id = None
    if row.get('server_batch_audio_received') is True:
        if server_batch_has_retained_audio(row) or (
            row.get('server_batch_audio_closed') and not row.get('transcript_segments')
        ):
            return 'ready'
    elif row.get('transcript_segments') and row.get(GO_SESSION_BINDING) and no_live_audio_evidence(row):
        # The normal close may still arrive. Without a reconnect producer even
        # a closed recording needs the archive fence before we can skip registration.
        go_session_id = row[GO_SESSION_BINDING]
    else:
        return 'ready'

    outcome = await _archive_window(
        uid, conversation_id, row, job_id, generation, epoch, words=True, go_session_id=go_session_id
    )
    if outcome == 'ready':
        return 'ready'
    if outcome == 'wait':
        return 'wait'
    if outcome != 'expired':
        return 'protected'
    if go_session_id:
        record_fallback(
            component='conversation_finalization',
            from_mode='none',
            to_mode='none',
            reason='timeout',
            outcome='recovered',
            log=logger,
        )
    RECORD_LIVE_AUDIO_MISSING.inc()
    logger.warning('event=server_batch_finalization outcome=missing_first_window')
    return 'expired'


async def _wait_for_audio(
    job_id: str, dispatch_generation: int, lease_epoch: int
) -> ConversationFinalizationDisposition:
    """Yield the lease without spending an attempt; the job and the held audio stay untouched."""
    yielded = await run_blocking(
        db_executor,
        finalization_jobs_db.mark_finalization_retryable,
        job_id,
        dispatch_generation,
        lease_epoch,
        finalization_jobs_db.LIVE_ARCHIVE_UNCOMMITTED,
        count_attempt=False,
    )
    return ConversationFinalizationDisposition.deferred if yielded else ConversationFinalizationDisposition.fenced


async def finalize_persisted_conversation(
    uid: str,
    conversation_id: str,
    language: str | None = None,
    *,
    finalization_job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    trigger: ProcessingTrigger = ProcessingTrigger.CAPTURE_END,
    selfheal_pilot_id: str | None = None,
    final_attempt: bool = False,
    background_flex_eligible: bool = False,
    background_structure: bool = False,
) -> ConversationFinalizationDisposition:
    """Finalize persisted data once the caller has acquired the job lease.

    The pusher WebSocket request already installs request-scoped BYOK context
    before calling this helper.  Cloud Tasks never does, so it cannot silently
    substitute platform credentials for a BYOK job.

    `final_attempt` says the job has no retry left, so a failed external
    integration delivery is dropped rather than dead-lettering the whole
    conversation for a third-party endpoint that is down.
    """
    fenced, conversation_data, conversation = await _load_admitted_conversation(
        uid, conversation_id, finalization_job_id, dispatch_generation, lease_epoch, trigger
    )
    if fenced is not None:
        return fenced
    workload = (
        Workload.PYTHON_ORDINARY_SYNC
        if trigger is ProcessingTrigger.SYNC_UPDATE
        and python_ordinary_sync_source(conversation_data, status='completed')
        else Workload.OTHER
    )
    with cost_row_scope(selfheal_pilot_id, uid, conversation_id), firestore_workload(workload):
        return await _finalize_admitted_conversation(
            uid,
            conversation_id,
            language,
            finalization_job_id,
            dispatch_generation,
            lease_epoch,
            trigger,
            final_attempt,
            background_flex_eligible,
            background_structure,
            conversation_data,
            conversation,
        )


def _extract_memories_until_deleted(uid: str, conversation, conversation_id: str) -> None:
    extract_memories(uid, conversation, effect_source=UndeletedConversation(conversation_id))


async def _finalize_admitted_conversation(
    uid,
    conversation_id,
    language,
    finalization_job_id,
    dispatch_generation,
    lease_epoch,
    trigger,
    final_attempt,
    background_flex_eligible,
    background_structure,
    conversation_data,
    conversation,
) -> ConversationFinalizationDisposition:
    if (
        trigger is ProcessingTrigger.CAPTURE_END
        and sealed_native_capture_owes_transcript(conversation_data)
        and conversation_data.get('_recovery_transcript_decoded') is True
        and not conversation.transcript_segments
        and not getattr(conversation, 'photos', None)
    ):
        completion = await run_blocking(
            db_executor,
            lifecycle_service.complete_server_batch_capture,
            uid,
            conversation_id,
            conversation_data,
            finalization_job_id,
            dispatch_generation,
            lease_epoch,
            register_sealed_native=True,
        )
        if completion == 'completed':
            return ConversationFinalizationDisposition.completed
        if completion == 'capture_changed':
            queued = await run_blocking(
                db_executor,
                finalization_jobs_db.mark_finalization_retryable,
                finalization_job_id,
                dispatch_generation,
                lease_epoch,
                'record_owner_contention',
                count_attempt=False,
            )
            if queued:
                return ConversationFinalizationDisposition.deferred
        return ConversationFinalizationDisposition.fenced
    if (
        server_batch_owned(conversation_data)
        and not conversation.transcript_segments
        and not getattr(conversation, 'photos', None)
    ):
        wait_for_archive = (
            trigger is ProcessingTrigger.CLIENT_FINALIZE
            and not conversation_data.get('discarded')
            and server_batch_live_audio_uncommitted(conversation_data)
        )
        if wait_for_archive:
            conversation_data = await _await_live_archive_commit(uid, conversation_id, conversation_data)
        if conversation_data.get('discarded'):
            if not await run_blocking(
                db_executor,
                lifecycle_service.complete_discarded_server_batch_fanout,
                uid,
                conversation_id,
                finalization_job_id,
                dispatch_generation,
                lease_epoch,
            ):
                raise ConversationFinalizationError('fanout_completion_conflict')
            logger.info('event=server_batch_finalization outcome=discarded')
            return ConversationFinalizationDisposition.discarded
        if wait_for_archive and (conversation_data.get('transcript_segments') or conversation_data.get('photos')):
            # The model predates the poll. Re-enter through transcript admission.
            return await _wait_for_audio(finalization_job_id, dispatch_generation, lease_epoch)
        if not server_batch_has_audio(conversation_data) and (
            not conversation_data.get('server_batch_audio_closed')
            or conversation_data.get('server_batch_audio_received')
            or conversation_data.get(GO_SESSION_BINDING)
        ):
            window = await _archive_window(
                uid, conversation_id, conversation_data, finalization_job_id, dispatch_generation, lease_epoch
            )
            if window == 'wait':
                if not wait_for_archive and not conversation_data.get('server_batch_audio_closed'):
                    raise ServerBatchArchiveNotClosed('server batch archive is not closed')
                return await _wait_for_audio(finalization_job_id, dispatch_generation, lease_epoch)
            if window in ('empty', 'protected'):
                return ConversationFinalizationDisposition.fenced
        if not server_batch_has_audio(conversation_data):
            if not await run_blocking(
                db_executor,
                lifecycle_service.delete_empty_recording_conversation,
                uid,
                conversation_id,
                (conversation_data.get('external_data') or {}).get('recording_session_id'),
                allow_empty_server_batch=True,
            ):
                if await run_blocking(db_executor, go_bound, uid, conversation_id):
                    # Go still transcribes an upload for this row. A recheck finds its words, or an unbound empty row.
                    return await _wait_for_audio(finalization_job_id, dispatch_generation, lease_epoch)
                raise RuntimeError('server batch empty cleanup fenced')
            return ConversationFinalizationDisposition.fenced
        # No preview to enrich. Reserve batch before terminalizing this generation;
        # its upload barrier still prevents work until pusher has committed the tail.
        if not await run_blocking(db_executor, register_recording, uid, conversation_data):
            raise RuntimeError('desktop batch registration refused')
        completion = await run_blocking(
            db_executor,
            lifecycle_service.complete_server_batch_capture,
            uid,
            conversation_id,
            conversation_data,
            finalization_job_id,
            dispatch_generation,
            lease_epoch,
        )
        if completion in {'fenced', 'lease_conflict'}:
            return ConversationFinalizationDisposition.fenced
        if completion != 'completed':
            raise RuntimeError('desktop batch completion fenced')
        return ConversationFinalizationDisposition.completed
    silent_backfill = trigger is ProcessingTrigger.SILENT_BACKFILL

    if not silent_backfill and conversation.status != ConversationStatus.completed:
        outcome = await await_meeting_evidence(uid, conversation_id, conversation_data, trigger=trigger)
        if outcome != 'not_applicable':
            # Transcript tail segments can land during the wait. Process the durable row as it
            # is now, never the pre-wait snapshot: stale segments would be summarized and could
            # overwrite the newer live transcript on persist.
            fenced, conversation_data, conversation = await _load_admitted_conversation(
                uid, conversation_id, finalization_job_id, dispatch_generation, lease_epoch, trigger
            )
            if fenced is not None:
                return fenced

    window = await _registration_window(
        uid, conversation_id, conversation_data, finalization_job_id, dispatch_generation, lease_epoch
    )
    if window == 'protected':
        return ConversationFinalizationDisposition.fenced
    if window == 'wait':
        return await _wait_for_audio(finalization_job_id, dispatch_generation, lease_epoch)

    stage = 'geolocation'
    try:
        if is_donor(conversation_data) and not silent_backfill:
            # Resume precedes the fanout fence, but never the job ownership fence.
            # A worker can wake after expiry/reclaim or after the job terminalizes.
            stage = 'donor_resume_admission'
            job = await run_blocking(db_executor, finalization_jobs_db.get_finalization_job, finalization_job_id)
            if not job or (
                job.get('status') != 'leased'
                or job.get('dispatch_generation') != dispatch_generation
                or job.get('lease_epoch') != lease_epoch
                or job.get('uid') != uid
                or job.get('conversation_id') != conversation_id
                or conversation_data.get('finalization_job_id') != finalization_job_id
                or conversation_data.get('finalization_revision') != job.get('finalization_revision')
            ):
                return ConversationFinalizationDisposition.fenced
            if job.get('fanout_status') == 'completed':
                return ConversationFinalizationDisposition.completed
            # A retry of a committed smart-merge absorb whose cleanup or survivor
            # refresh failed. The donor is discarded, so the fanout claim fences it;
            # finish the absorb first. A failure raises and stays retryable. Only
            # the claim transaction closes a job whose earlier attempt leased fanout.
            stage = 'smart_merge'
            await smart_merge_step(uid, conversation_id, conversation_data, trigger=trigger, owner=finalization_job_id)
            stage = 'fanout_claim'
            fanout = await run_blocking(
                db_executor,
                lifecycle_service.claim_finalization_fanout,
                finalization_job_id,
                dispatch_generation,
                lease_epoch,
            )
            if fanout['status'] == 'claimed':
                # Not admitted for a discarded row; close as the absorbing attempt does.
                stage = 'fanout_completion'
                if not await run_blocking(
                    db_executor,
                    lifecycle_service.complete_finalization_fanout,
                    finalization_job_id,
                    dispatch_generation,
                    lease_epoch,
                ):
                    raise ConversationFinalizationError('fanout_completion_conflict')
                return ConversationFinalizationDisposition.completed
            if fanout['status'] in {'completed', 'fenced'}:
                return ConversationFinalizationDisposition(fanout['status'])
            raise ConversationFinalizationError('fanout_lease_conflict')

        # A location persisted with the recording session or WAL is the
        # canonical start-time snapshot. Redis remains only a compatibility
        # fallback for clients released before that contract.
        persisted_geolocation = getattr(conversation, 'geolocation', None)
        if isinstance(persisted_geolocation, Geolocation) and not silent_backfill:
            conversation.geolocation = await async_resolve_geolocation(persisted_geolocation)
        elif not silent_backfill:
            geolocation = await run_blocking(db_executor, get_cached_user_geolocation, uid)
            if geolocation:
                record_fallback(
                    component='conversation_finalization',
                    from_mode='conversation_snapshot',
                    to_mode='redis_user_cache',
                    reason='other',
                    outcome='degraded',
                    log=logger,
                )
                cached_geo = Geolocation.deserialize_safe(geolocation)
                if cached_geo:
                    conversation.geolocation = await async_resolve_geolocation(cached_geo)
                else:
                    logger.warning('Skipping malformed cached user geolocation for uid=%s', uid)

        resolved_language = language or getattr(conversation, 'language', None) or 'en'
        stage = 'processing'
        if conversation.status != ConversationStatus.completed:
            await warm_rollout_cohorts(uid)
        # Processing decides discard/revival. Register the retained snapshot
        # once, before the coordinator can write its result.
        registered = False

        def registration_refused():
            RECORD_REGISTER_REFUSED.inc()
            logger.warning('event=register_refused owner=batch_live_v1')
            raise ConversationFinalizationError('record_registration_refused')

        def register_retained(result):
            nonlocal registered, stage
            if (
                registered
                or window == 'expired'
                or not _record_registration_required(
                    {**conversation_data, 'discarded': getattr(result, 'discarded', False)}
                )
            ):
                return
            stage = 'record_registration'
            if not register_recording(uid, {**conversation_data, **result.model_dump()}):
                registration_refused()
            registered = True
            stage = 'processing'

        persistence: dict[str, bool] = {'owned': True}
        derived_effects: list = []
        derived_disposition: list[DerivedEffectsDisposition] = [DerivedEffectsDisposition.RUN]
        if conversation.status != ConversationStatus.completed or finalization_pending(
            conversation_data, uid, finalization_job_id
        ):
            with (
                structure_flex.background_close(background_flex_eligible or background_structure),
                speaker_budget.path('end' if trigger is ProcessingTrigger.CLIENT_FINALIZE else 'finalization'),
            ):
                conversation = await run_blocking(
                    lifecycle_executor(uid),
                    process_conversation,
                    uid,
                    resolved_language,
                    conversation,
                    trigger=trigger,
                    user_kept=bool(conversation_data.get('sync_relevance_user_kept')),
                    recovery_transcript_decoded=conversation_data.get('_recovery_transcript_decoded') is True,
                    defer_derived_effects=True,
                    before_persist=register_retained,
                    finalization_fence=(finalization_job_id, dispatch_generation, lease_epoch),
                    recovery_final_attempt=final_attempt or recovery_minimum_terminal_enabled(),
                    persistence_observer=lambda owned: persistence.__setitem__('owned', owned),
                    derived_effects_observer=derived_effects.append,
                    derived_effects_disposition_observer=lambda d: derived_disposition.__setitem__(0, d),
                )
        elif conversation_data.get(TERMINAL_NO_DERIVED_EFFECTS_FIELD) or conversation_data.get('recording'):
            # The coordinator persisted a no-effects result (including budget waiting).
            # That write is durable; this request-scoped default is not. A
            # completed replay skips process_conversation, so restore the
            # disposition from the unmodeled marker before the empty-bundle
            # memory-extraction fallback can run.
            derived_disposition[0] = DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS
        # If lifecycle persistence lost to discard/terminal state, no canonical
        # memory or derived side effect may happen.  process_conversation
        # reports this through the observer and returns without side effects;
        # the finalizer must honour that result before touching memories.
        if not persistence['owned']:
            if conversation_data.get('finalization_job_id') == finalization_job_id and await run_blocking(
                db_executor,
                finalization_jobs_db.defer_sync_revision_fence,
                finalization_job_id,
                dispatch_generation,
                lease_epoch,
                conversation_data.get('sync_content_revision'),
            ):
                logger.info('event=finalization_persistence_fence outcome=redispatch reason=sync_revision_advanced')
                return ConversationFinalizationDisposition.deferred
            logger.info('event=finalization_persistence_fence outcome=terminal reason=lifecycle_changed')
            logger.info(
                'persisted conversation finalization fenced: lifecycle persistence lost uid=%s conversation=%s',
                uid,
                conversation_id,
            )
            return ConversationFinalizationDisposition.fenced

        # A delete that committed while the notes were written still wins: no derived effects.
        if await _upload_was_deleted(uid, conversation_id, conversation_data):
            return ConversationFinalizationDisposition.fenced

        # Completed replays skip the coordinator but still owe registration.
        conversation_discarded = bool(getattr(conversation, 'discarded', False))
        if (
            window != 'expired'
            and not registered
            and _record_registration_required({**conversation_data, 'discarded': conversation_discarded})
        ):
            stage = 'record_registration'
            if not await run_blocking(
                db_executor, register_recording, uid, {**conversation_data, **conversation.model_dump()}
            ):
                registration_refused()

        # Ownership fence before any canonical side effect.  The lifecycle
        # transaction re-reads the durable conversation together with the job
        # lease, so a discard or superseding generation cannot slip between a
        # stale pre-read and the derived-effect bundle.  This fence must
        # precede every derived effect (calendar, usage/app, vector,
        # action/goal, audio, webhook, memory) so a losing finalizer produces
        # zero canonical side effects (#10468 r5).
        stage = 'fanout_claim'
        claim_kwargs = {'expected_discarded': True} if conversation_discarded else {}
        fanout = await run_blocking(
            db_executor,
            lifecycle_service.claim_finalization_fanout,
            finalization_job_id,
            dispatch_generation,
            lease_epoch,
            **claim_kwargs,
        )
        if silent_backfill or historical_tier.is_historical(conversation):
            if fanout['status'] == 'completed':
                return ConversationFinalizationDisposition.completed
            if fanout['status'] == 'fenced':
                return ConversationFinalizationDisposition.fenced
            if fanout['status'] != 'claimed':
                raise ConversationFinalizationError('fanout_lease_conflict')
            if not await run_blocking(
                db_executor,
                lifecycle_service.complete_finalization_fanout,
                finalization_job_id,
                dispatch_generation,
                lease_epoch,
            ):
                raise ConversationFinalizationError('fanout_completion_conflict')
            return ConversationFinalizationDisposition.completed
        if fanout['status'] == 'claimed' and not merge_before_processing_enabled():
            # Folding into the preceding conversation happens behind the claim and
            # before any derived effect of this one; a donor skips all of them.
            stage = 'smart_merge'
            if await smart_merge_step(
                uid, conversation_id, conversation_data, trigger=trigger, owner=finalization_job_id
            ):
                stage = 'fanout_completion'
                if not await run_blocking(
                    db_executor,
                    lifecycle_service.complete_finalization_fanout,
                    finalization_job_id,
                    dispatch_generation,
                    lease_epoch,
                ):
                    raise ConversationFinalizationError('fanout_completion_conflict')
                return ConversationFinalizationDisposition.completed
        stage = 'duplicate_capture'
        if fanout['status'] in {'claimed', 'completed'}:
            await run_blocking(
                db_executor, link_duplicate_captures, uid, overlap_snapshot(uid, conversation, conversation_data)
            )
            # Grouping may have delivered meeting identity (member calendar
            # context, screen evidence) that the primary's already-generated
            # notes lack; regenerate them once per group revision. Never fails
            # finalization: the step swallows its own errors.
            await run_blocking(lifecycle_executor(uid), refresh_primary_notes, uid, conversation_id)
        if fanout['status'] == 'completed':
            schedule_person_voice_learning_retry(uid, conversation_id)
            # Re-finalization of a row whose fanout already completed (e.g.
            # server_recovery picking up a row finalized elsewhere). The
            # summary-vector emission below the claim branch is unreachable on
            # this path, so run the same fail-soft freshness guard here; a
            # summary-vector failure never fails finalization (#21111 gap).
            try:
                latest_data = await run_blocking(db_executor, conversations_db.get_conversation, uid, conversation_id)
                latest = deserialize_conversation(latest_data) if latest_data else None
                if (
                    latest
                    and latest_data is not None
                    and not latest_data.get('deleted', False)
                    and not getattr(latest, 'discarded', False)
                    and getattr(latest, 'recording', False) is not True
                    and getattr(latest, 'structured', None)
                    and latest.structured == getattr(conversation, 'structured', None)
                ):
                    await run_blocking(lifecycle_executor(uid), _save_summary_vector_fail_soft, uid, latest)
                else:
                    OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='skipped_no_structured').inc()
            except Exception as error:
                OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='error').inc()
                logger.warning('summary_vector outcome=error exception_type=%s', type(error).__name__)
            return ConversationFinalizationDisposition.completed
        if fanout['status'] == 'fenced':
            logger.info(
                'persisted conversation finalization fenced before memory extraction uid=%s conversation=%s',
                uid,
                conversation_id,
            )
            return ConversationFinalizationDisposition.fenced
        if fanout['status'] != 'claimed':
            raise ConversationFinalizationError('fanout_lease_conflict')

        # Run the processing bundle or replay memory and pending task capture
        # only behind the winning claim. Summary indexing is independent of intelligence.
        # TERMINAL_NO_DERIVED_EFFECTS suppresses only that intelligence bundle,
        # the empty-bundle memory fallback, and third-party app webhooks. Capture
        # receipt, keyframes, and arrival intent are not derived intelligence
        # (§1.7) and must still run so a free-tier desktop meeting wakes Chat.
        skip_derived_effects = (
            bool(conversation_data.get('recording') or conversation_data.get('v3_quiet_repair'))
            or derived_disposition[0] == DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS
        )
        stage = 'derived_effects'
        # Index enriched notes behind the winning claim, independently of apps.
        # Await fail-soft so worker exit cannot strand an embedding request.
        try:
            latest_data = await run_blocking(db_executor, conversations_db.get_conversation, uid, conversation_id)
            latest = deserialize_conversation(latest_data) if latest_data else None
            if (
                latest
                and latest_data is not None
                and not latest_data.get('deleted')
                and not getattr(latest, 'discarded', False)
                and getattr(latest, 'recording', False) is not True
                and getattr(latest, 'structured', None)
            ):
                # The claim does not return its document. Re-read after claim/merge;
                # compare summary content as well as the durable merge revision so an
                # older snapshot cannot overwrite a refresh that won during admission.
                if latest.structured != conversation.structured or latest_data.get(
                    'smart_merge'
                ) != conversation_data.get('smart_merge'):
                    OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='skipped_stale').inc()
                else:
                    await run_blocking(lifecycle_executor(uid), _save_summary_vector_fail_soft, uid, latest)
        except Exception as error:
            OMI_CONVERSATION_SUMMARY_VECTOR_UPSERTS_TOTAL.labels(outcome='error').inc()
            logger.warning('summary_vector outcome=error exception_type=%s', type(error).__name__)
            record_fallback(
                component='conversation_finalization',
                from_mode='none',
                to_mode='none',
                reason='other',
                outcome='degraded',
                log=logger,
            )
        if skip_derived_effects:
            logger.info(
                'persisted conversation finalization terminal with suppressed intelligence uid=%s conversation=%s',
                uid,
                conversation_id,
            )
        elif derived_effects:
            with background_flex(
                conversation.finished_at if background_flex_eligible else None,
                features=MEMORY_FEATURES | {'conv_app_result'},
                after_deadline=True,
            ):
                await run_blocking(lifecycle_executor(uid), derived_effects[0])
        elif not getattr(conversation, 'discarded', False):
            # A finalization job owns a durable lease. Keep canonical memory
            # extraction inside that lease so a temporary fail-closed gate
            # leaves the job retryable instead of dropping the source.
            stage = 'memory_extraction'
            with background_flex(
                conversation.finished_at if background_flex_eligible else None,
                features=MEMORY_FEATURES,
                after_deadline=True,
            ):
                try:
                    await run_blocking(
                        lifecycle_executor(uid),
                        _extract_memories_until_deleted,
                        uid,
                        conversation,
                        conversation_id,
                    )
                except ConversationEffectFenced:
                    return ConversationFinalizationDisposition.fenced  # Deleted: nothing is owed any more.
            if conversation_data.get(finalization_tasks.PENDING_JOB) == finalization_job_id:
                stage = 'task_capture'
                await run_blocking(
                    lifecycle_executor(uid), replay_finalization_tasks, uid, conversation, trigger, finalization_job_id
                )
        stage = 'integrations'
        if not skip_derived_effects:
            await trigger_external_integrations(
                uid,
                conversation,
                idempotency_key=fanout['fanout_key'],
                require_delivery=True,
                last_delivery_attempt=final_attempt,
            )
        # Record the meeting treatment verdict; automatic Chat intents are retired.
        stage = 'meeting_receipt'
        await run_blocking(
            db_executor,
            record_finalized_meeting_receipt,
            uid,
            conversation,
            finalization_job_id=finalization_job_id,
        )
        # This is a metadata-only durable outbox write. Pixels remain local and
        # an offline desktop can satisfy it on a later screen-sync recovery.
        stage = 'keyframes'
        if not getattr(conversation, 'discarded', False):
            decision = await resolve_frame_request_authority(uid)
            if decision.enabled and decision.account_generation is not None:
                keyframe_eligible = await run_blocking(
                    db_executor,
                    ensure_conversation_keyframe_job,
                    uid,
                    conversation,
                )
                device_id = str(getattr(conversation, 'client_device_id', None) or '').strip()
                if keyframe_eligible and device_id:
                    await run_blocking(
                        db_executor,
                        reconcile_conversation_keyframe_jobs,
                        uid,
                        device_id=device_id,
                        account_generation=decision.account_generation,
                    )
        await run_blocking(db_executor, complete_explicit, uid, conversation, trigger)
        stage = 'fanout_completion'
        fanout_completed = await run_blocking(
            db_executor,
            lifecycle_service.complete_finalization_fanout,
            finalization_job_id,
            dispatch_generation,
            lease_epoch,
        )
        if not fanout_completed:
            raise ConversationFinalizationError('fanout_completion_conflict')
        schedule_person_voice_learning_retry(uid, conversation_id)
        return ConversationFinalizationDisposition.completed
    except ConversationAbsorbed:
        # The absorb transaction fenced the job lease and replaced the donor
        # with a redirect. Close via the normal transactional fanout fence.
        fanout = await run_blocking(
            db_executor,
            lifecycle_service.claim_finalization_fanout,
            finalization_job_id,
            dispatch_generation,
            lease_epoch,
        )
        if fanout['status'] not in {'fenced', 'completed'}:
            raise ConversationFinalizationError('absorbed_fanout_conflict')
        return ConversationFinalizationDisposition(fanout['status'])
    except Exception as error:
        if isinstance(error, FinalizationOwnedElsewhere):
            return ConversationFinalizationDisposition.fenced
        if isinstance(error, ProcessingDeferred) and error.reason == FINALIZATION_OWNER_REFUSAL:
            yielded = await run_blocking(
                db_executor,
                finalization_jobs_db.mark_finalization_retryable,
                finalization_job_id,
                dispatch_generation,
                lease_epoch,
                error.reason,
                count_attempt=False,
                **({'ownership_target_id': error.ownership_target_id} if error.ownership_target_id else {}),
            )
            return (
                ConversationFinalizationDisposition.deferred if yielded else ConversationFinalizationDisposition.fenced
            )
        # Provider and validation exceptions can contain transcript excerpts.
        # Collapse them onto a closed operational vocabulary before emitting a
        # metric or log; never include the exception message or user identity.
        # _get_structured wraps provider/parser errors in a safe HTTPException.
        # Its cause retains the original class, but neither message nor
        # traceback is safe to emit because either can contain transcript text.
        # A transient provider fault is answered as the typed retryable 503
        # (SCA-2521); unwrap it the same way so the durable lane keeps
        # classifying it as a provider failure, not a processing bug.
        source_error = (
            error.__cause__
            if isinstance(error, HTTPException)
            and (
                (error.status_code == 500 and error.detail == GENERIC_CONVERSATION_PROCESSING_ERROR_DETAIL)
                or is_retryable_processing_http_exception(error)
            )
            and isinstance(error.__cause__, Exception)
            else error
        )
        if isinstance(source_error, BatchPrivacyBlocked):
            raise source_error
        if isinstance(source_error, ConversationFinalizationError) and isinstance(
            source_error.__cause__, BatchPrivacyBlocked
        ):
            raise source_error.__cause__
        reason = classify_finalization_failure(source_error)
        record_finalization_failure(reason)
        # WARNING, not ERROR: this fires on every failed attempt, including
        # attempts of conversations that later succeed on retry. The
        # authoritative terminality decision lives in the pusher-side handler
        # (utils/pusher_finalization.py), which escalates to ERROR exactly
        # when record_failure reports the attempt budget exhausted. Severity
        # is the fault-origin signal (FC-request-input-rejection-escapes-as-
        # server-fault); logging every retryable attempt at ERROR paged
        # operators for self-healing traffic (2026-09-06: 5-7/30min bursts
        # against ~210-255 healthy processing/30min).
        logger.warning(
            'persisted conversation finalization failed failure=processing_failed reason=%s '
            'stage=%s exception_type=%s job_hash=%s conversation_hash=%s dispatch_generation=%s',
            reason.value,
            stage,
            type(source_error).__name__,
            finalization_diagnostic_id(finalization_job_id),
            finalization_diagnostic_id(conversation_id),
            dispatch_generation,
        )
        # A smart-merge incomplete keeps its bounded fence code so the retry
        # budget, counters, and logs can class it; a non-member code (the
        # generic wrapper stores an exception class name) and any other
        # failure collapse to the generic code, keeping the conversation-row
        # vocabulary and retry affordance byte-identical. Never the exception
        # message (transcript risk).
        incomplete_cause = _incomplete_cause(error) if isinstance(error, SmartMergeIncomplete) else None
        raise ConversationFinalizationError(
            incomplete_cause if incomplete_cause in _INCOMPLETE_CODES else 'processing_failed'
        ) from error


async def _load_admitted_conversation(
    uid: str,
    conversation_id: str,
    finalization_job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    trigger: ProcessingTrigger,
) -> tuple[ConversationFinalizationDisposition | None, Any, Any]:
    """Read the durable conversation and admit it to processing.

    Returns ``(disposition, data, conversation)``; a non-None disposition ends
    finalization (a deleted row, or a row another owner moved on).
    """
    verify_transcript = (
        sealed_native_capture_owes_transcript
        if trigger is ProcessingTrigger.CAPTURE_END
        else is_recovery_trigger(trigger)
    )
    conversation_data = await run_blocking(
        db_executor,
        conversations_db.get_conversation,
        uid,
        conversation_id,
        read_site=FirestoreReadSite.FINALIZER_JOB_REPLAY,
        include_transcript_decode_status=verify_transcript,
    )
    if conversation_data and await _upload_was_deleted(uid, conversation_id, conversation_data):
        return ConversationFinalizationDisposition.fenced, None, None
    if not conversation_data:
        # A prior delivery can have durably completed fanout just before the
        # worker crashes.  Preserve that acknowledgement even if the row is
        # deleted before replay, so the caller can close its current lease.
        fanout = await run_blocking(
            db_executor,
            lifecycle_service.claim_finalization_fanout,
            finalization_job_id,
            dispatch_generation,
            lease_epoch,
        )
        if fanout['status'] == 'completed':
            return ConversationFinalizationDisposition.completed, None, None
        if fanout['status'] != 'fenced':
            raise ConversationFinalizationError('missing_conversation_fanout_claim_conflict')
        # A deleted conversation is a successful no-fanout outcome. Retrying
        # its lease would only risk resurrecting a stale processor result.
        logger.info('persisted conversation finalization fenced because row is missing')
        return ConversationFinalizationDisposition.fenced, None, None

    if recording_state.owns_audio(conversation_data) or not python_owns_finalization(conversation_data):
        return ConversationFinalizationDisposition.fenced, None, None

    if trigger is ProcessingTrigger.SILENT_BACKFILL and conversation_data.get('record_lane_owner'):
        # Historical enrichment must not process a batch-owned row. Preserve
        # that fence, but first retain its deterministic batch obligation.
        window = await _registration_window(
            uid, conversation_id, conversation_data, finalization_job_id, dispatch_generation, lease_epoch
        )
        if window == 'protected':
            return ConversationFinalizationDisposition.fenced, None, None
        if window == 'wait':
            return await _wait_for_audio(finalization_job_id, dispatch_generation, lease_epoch), None, None
        if (
            window != 'expired'
            and _record_registration_required(conversation_data)
            and not await run_blocking(db_executor, register_recording, uid, conversation_data)
        ):
            raise ConversationFinalizationError('record_registration_refused')
        return ConversationFinalizationDisposition.fenced, None, None
    for _ in range(3):
        # A retry can arrive after the lazy transcript commit and before the old
        # job is acknowledged. Completed intake still owes only first-open work.
        if (
            conversation_data.get('deferred') is True
            and not conversation_data.get('record_lane_owner')
            and conversation_data.get('status') == ConversationStatus.completed
        ):
            return ConversationFinalizationDisposition.fenced, None, None
        try:
            owner = (
                None
                if trigger is ProcessingTrigger.SILENT_BACKFILL
                else await run_blocking(db_executor, reserve_recording, uid, conversation_data)
            )
            break
        except RecordOwnerContention:
            # Listen may append between the existing read and CAS. Refresh in
            # this attempt, rather than spending a processing-failure slot.
            conversation_data = await run_blocking(
                db_executor,
                conversations_db.get_conversation,
                uid,
                conversation_id,
                read_site=FirestoreReadSite.FINALIZER_JOB_REPLAY,
                include_transcript_decode_status=verify_transcript,
            )
            if not conversation_data or not python_owns_finalization(conversation_data):
                return ConversationFinalizationDisposition.fenced, None, None
    else:
        deferred = await run_blocking(
            db_executor,
            finalization_jobs_db.mark_finalization_retryable,
            finalization_job_id,
            dispatch_generation,
            lease_epoch,
            'record_owner_contention',
            count_attempt=False,
        )
        if not deferred:
            return ConversationFinalizationDisposition.fenced, None, None
        return ConversationFinalizationDisposition.deferred, None, None
    conversation = deserialize_conversation(conversation_data)
    if owner:
        conversation.record_lane_owner = owner
    if conversation.status != ConversationStatus.completed and conversation.status != ConversationStatus.processing:
        admitted = await run_blocking(db_executor, lifecycle_service.ensure_processing, uid, conversation.id)
        if not admitted:
            return ConversationFinalizationDisposition.fenced, None, None
        conversation.status = ConversationStatus.processing
    return None, conversation_data, conversation
