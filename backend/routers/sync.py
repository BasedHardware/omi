"""Offline capture sync surface: manifest admission, /v2/sync-local-files intake,
the OIDC sync/audio-merge job runners, and playback URL serving.

Fresh and backfill traffic are deliberately split -- backfill never falls back
into fresh/inline capacity and fresh keeps only a bounded inline fallback -- and
job polling is window-admitted because an unbounded reconciler drain produced the
2026-10 edge 429 storm (app/docs/sync-poll-storm.md documents the mechanism).
"""

from database import sync_redrive
from database.sync_snapshot_resolve_cache import sync_snapshot_resolve_job
from database.legal_holds import DestructiveOperationInProgress
from utils import backfill_hours_cap
from utils.sync import future_capture_request, minimal_redrive, redrive_policy, playback_build
from utils.sync.future_capture_request import Outcome as FutureCaptureOutcome
from utils.other.playback_identity import PlaybackSourceChanged
from utils.capture.coverage_endpoint import router as coverage_router
from utils.sync.owner_cancel_endpoint import router as owner_cancel_router
from utils.observability.sync_phases import sync_attempt, set_sync_metrics_lane
from utils.observability.sync_upload import compare_recovery_label, observe_hold_age
import asyncio
import json
import logging
import os
import shutil
import threading
import time
import uuid as _uuid
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from utils.sync.detached_tasks import consume_detached_outcome as _consume_detached_outcome
from config.request_clock import context_fields, parse_upload_age_ms, started_at
from utils.batch_pipeline import upload_entitlement
from fastapi import APIRouter, UploadFile, File, Depends, HTTPException, Query, Request, Response, Header
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from config.summary_guarantee import repair_enabled as summary_repair_enabled
from services import summary_debt_repair
from config.policy import resolve_batch_policy
from config.reliability_experiments import enabled as experiment, warm as warm_experiments
from config.policy.ramp import audio_span
from database.batch_ramp import ramp_admission_policy
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.sync.recovery_source import recovery_source_conversation
from utils.sync.deleted_conversation import deleted_conversation_result, is_conversation_deleted
from utils.sync import designed_refusal
from database.batch_privacy_attempt import with_batch_privacy_attempt
from utils.batch_pipeline.go_engine import GO_STATUS_PREFIX as GO_BATCH_STATUS_PREFIX
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.batch_pipeline.intake import (
    accept_upload as accept_batch_upload,
    get_durable_job_status,
    repair_upload_owner_matches,
    privacy_blocked_response,
)
from utils.batch_pipeline.intake_outcome import (
    IntakeRouteEvidence,
    legacy_landing_outcome,
    record_upload_outcome,
)
from models.sync_job_status import (
    SyncJobStartResponse,
    SyncReceiptsWaitRequest,
    SyncReceiptsWaitResponse,
    SyncJobStatusResponse,
    SyncCaptureManifestRequest,
    SyncCaptureManifestResponse,
    SyncCaptureEndRequest,
    SyncCaptureEndResponse,
    SyncUploadHoldReleaseResponse,
)
from routers.enrichment import enrichment_response
from database import conversations as conversations_db
from utils.conversations import end_checkpoint
from database import record_audio as record_audio_db
from config import record_seal_rules as record_lease
from utils.sync import record_token_lease as custody_lease
from utils.sync import capture_end
from database import capture_end as capture_end_db
from database import pipeline_ledger
from database import fair_use as fair_use_db
from database import sync_dead_letters, sync_backfill_sequencer
from database import users as users_db
from database.memories import historical_scan_memo_scope
from database.firestore_transaction_retry import is_transaction_retry_failure, transaction_retry_deadline_scope
from database.person_aliases import people_scan_attempt
from database.firestore_read_metrics import FirestoreReadSite
from database.firestore_read_origin import read_origin
from database.sync_jobs import (
    SyncLedgerFenceMode,
    TERMINAL_STATUSES,
    RUN_LOCK_TTL_SECONDS,
    QUEUED_DISPATCH_STALE_SECONDS,
    create_sync_job,
    delete_sync_job,
    delete_sync_job_run_lock_epoch,
    fenced_mark_job_queued_for_retry,
    get_sync_ledger_fence_mode,
    sync_ledger_fence_standby_configured,
    get_sync_job,
    is_sync_job_stale,
    mark_job_completed,
    mark_job_failed,
    mark_job_queued_for_retry,
    sync_job_uses_ledger_fence,
    try_acquire_sync_job_run_lock,
    try_acquire_job_run_lock,
    release_job_run_lock,
    release_job_run_lock_strict,
    update_sync_job,
)
from database.sync_ledger import (
    claim_sync_content,
    release_sync_content_claim,
    release_sync_content_claim_after_job_retired,
)
from models.conversation_enums import ConversationSource
from models.sync_contract import SYNC_LOCAL_FILES_V2_RESPONSES
from models.geolocation import geolocation_from_private_header
from models.sync_audio import AudioPrecacheResponse, AudioUrlsResponse
from routers.listen.contracts import persisted_started_seconds
from config.stt_cap_dispatch import offline_admission_enabled as cap_dispatch_enabled
from utils.sync.cap_hold import hold_capture_if_exhausted
from utils.sync.admission_responses import (
    owner_cancelled_response,
    sync_content_in_progress_response,
    sync_finalization_retrying,
)
from utils.sync.assignment_errors import SyncAssignmentSuperseded
from utils.analytics import record_sync_v1_usage as record_usage
from utils.other import endpoints as auth
from utils.account_cutover.access import should_skip_background_account_mutation
from utils.other.storage import (
    delete_rejected_upload_archives,
    archive_mobile_batch_raw_files,
    link_archive_captures,
    get_playback_artifact_signed_url,
    upload_playback_artifact,
    mark_playback_unavailable,
    compute_audio_files_fingerprint,
    get_conversation_playback_signed_url,
    mark_conversation_playback_unavailable,
)
from utils.byok import has_byok_keys
from google.api_core import exceptions as google_api_exceptions
from utils.cloud_tasks import (
    DISPATCH_DEADLINE_SECONDS,
    enqueue_sync_job,
    enqueue_sync_job_budget_replacement,
    enqueue_audio_merge_job_deferred,
    get_sync_tasks_max_attempts,
    is_cloud_tasks_dispatch_enabled,
    verify_audio_merge_cloud_tasks_oidc,
    verify_cloud_tasks_oidc,
)
from utils.executors import (
    critical_executor,
    db_executor,
    postprocess_executor,
    storage_executor,
    sync_executor,
    run_blocking,
    start_background_task,
)
from utils.fair_use import (
    FAIR_USE_ENABLED,
    FAIR_USE_RESTRICT_DAILY_DG_MS,
    check_soft_caps,
    get_enforcement_stage,
    get_hard_restriction_status,
    get_rolling_speech_ms,
    is_daily_audio_ceiling_exceeded,
    is_dg_budget_exhausted,
    record_dg_usage_ms,
    record_speech_ms,
    trigger_classifier_if_needed,
)
from utils.observability.fallback import record_fallback
from utils.observability.reasons import ReasonFamily, SyncDispatchFailureReason, reason_label
from utils.multipart import MultipartMaxPartSizeRoute, SYNC_AUDIO_MAX_PART_SIZE, max_part_size
from utils.metrics import (
    OMI_SYNC_COVERAGE_MULTIPART_WAITS_TOTAL,
    OMI_SYNC_COVERAGE_PRECHECK_AVOIDED_AUDIO_BYTES_TOTAL,
    OMI_SYNC_COVERAGE_PRECHECK_DEFERRALS_TOTAL,
    OMI_SYNC_DISPATCH_ATTEMPTS_TOTAL,
    OMI_SYNC_DISPATCH_FAILURES_TOTAL,
    OMI_SYNC_JOB_POLL_REQUESTS_TOTAL,
    OMI_SYNC_JOB_POLL_THROTTLED_TOTAL,
    OMI_SYNC_LANE_JOBS_TOTAL,
    OMI_SYNC_LANE_ADMISSIONS_TOTAL,
    OMI_SYNC_QUEUE_WAIT_SECONDS,
    OMI_SYNC_RECORDING_AGE_SECONDS,
)
from utils.sync.poll_limit import SYNC_POLL_WINDOW_SECONDS, admit_sync_job_poll, with_custody_hold_poll_hint
from utils.sync.retired_handle_ack import acknowledge_retired_handle
from config.repeat_work import playback_on_demand
from contextlib import nullcontext
from utils.sync.repeat_work_metrics import (
    PLAYBACK_WRITES,
    PLAYBACK_BUILD_SECONDS,
    PLAYBACK_BUILDS,
    record_demand_playback_outcome,
    record_playback_ready,
)
from utils.product_metrics import record_product_event, sanitize_app_build
from utils.journey_metrics_contract import resolve_client_kind
from utils.client_device import resolve_client_device, resolve_client_device_from_request
from config.firestore_read_levers import lever_enabled
from utils.subscription import (
    TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS,
    has_transcription_credits,
    resolve_transcription_allowance,
)
from utils.sync import playback as sync_playback
from utils.sync.input_limits import (
    BackfillInputLimitExceeded,
    BackfillStoragePressure,
    validate_backfill_uploads,
    validate_backfill_paths,
)
from config.rollout_cohorts import warm_rollout_cohorts
from utils.sync.recording_lineage import parse_s1_upload_claims
from utils.batch_pipeline.record_wal_positions import observe_upload
from utils.sync.files import (
    decode_files_to_wav,
    detect_source_from_filenames,
    get_timestamp_from_path,
    get_wav_duration,
    retrieve_file_paths,
)
from utils.sync.pipeline import (
    _OrderedTurnstile,
    _cleanup_files,
    delete_staged_blobs_async,
    download_staged_files,
    _finalize_sync_job_failure,
    finalize_sync_job_failure_now,
    finalize_sync_job_superseded,
    SyncJobRunLeaseLost,
    bind_or_converge_sync_ledger_completion,
    _finalize_sync_audio_files,
    _reprocess_merged_conversations,
    _RESPONSE_FENCED_CONVERSATION_IDS,
    _retrieve_file_paths_v2,
    _record_capture_time_admission,
    run_full_pipeline_background_async,
    _stage_files_to_gcs,
    build_person_embeddings_cache,
    process_segment,
    retrieve_vad_segments,
    SyncConversationPersistenceFenced,
)
from utils.sync.empty_upload import EmptySyncUpload, prepare_sync_uploads, nonempty_manifest_claims
from utils.sync.job_retry_policy import terminal_repeat_failure_kwargs
from utils.sync.capture_clock import (
    INVALID_CAPTURE_TIME_CODE,
    INVALID_CAPTURE_TIME_DETAIL,
    SyncCaptureTimeRejected,
    capture_clock_offset,
    capture_time_rejection,
    future_capture_clamp_enabled,
    is_early_capture_time,
    is_implausible_future_capture_time,
)
from utils.sync.clock_run import capture_clock_run_from_path
from utils.sync.receipt_clock import (
    POLICY as RECEIPT_CLOCK_POLICY,
    ESTIMATED_POLICY,
    FutureCaptureRefused,
    require_future_upload,
    retained_source_offsets,
)
from utils.stt.outcomes import TranscriptionOutcome, sync_failure_from_exception
from utils.speaker_learning_jobs import schedule_person_voice_learning_retries
from utils.sync.rate_limit import (
    FAIR_USE_RATE_LIMIT_CODE,
    bounded_fair_use_retry_after,
    build_sync_rate_limit_event,
    emit_sync_rate_limit_event,
    fair_use_rate_limit_headers,
    retry_after_until_next_utc_day,
    validated_correlation_id,
)
from utils.sync.backfill import (
    release_backfill_slot,
    reserve_backfill_speech,
    retry_after_next_utc_day,
)
from config.batch_pipeline_coverage_wait import (
    coverage_precheck_enabled,
    coverage_recovery_enabled,
    coverage_wait_memo_enabled,
    coverage_wait_retry_after_seconds,
)
from database.record_custody_append import resolve_target
from database.sync_record_wait_cache import (
    cached_coverage_wait,
    coverage_wait_remaining_seconds,
    first_recovery_wait,
    remember_recovery_waits,
)
from utils.batch_pipeline.live_upload import (
    RecordUploadRoute,
    has_conversation_wait_hint,
    memoized_record_wait,
    registered_record_response,
)
from utils.sync.content_id import compute_sync_content_id, compute_sync_content_ids, sync_content_id_from_claims
from utils.sync.failure_reason import stamped_failure_kwargs
from utils.sync.capture_manifest import (
    COVERAGE_TICKET_SECONDS,
    RECOVERY_HEADER,
    is_coverage_recovery_handle,
    issue_coverage_recovery_handle,
    coverage_names_supported,
    issue_coverage_ticket,
    verify_coverage_ticket,
    claim_conversation_manifest,
    issue_capture_manifest,
    issue_retry_handle,
    valid_retry_handle,
    validate_file_claims,
    manifest_claims_match_paths,
    verify_capture_manifest,
)
from utils.sync.lanes import CaptureTimeTrust, SyncLane, classify_sync_lane
from utils.sync import backfill_cutover, legacy_dark, stage as sync_stage, uid_sequencer
from config.sync_owner_concurrency import preparation_width
from utils.sync.owner_prefetch import warm_owner
from utils.sync.provenance import capture_matches_server_conversation as _capture_matches_server_conversation

from utils.sync import batch_census, cap_hold_redrive

logger = logging.getLogger(__name__)

# Give short account-operation fences a chance to clear before asking the
# client to pause. Persistent holds use a short, bounded in-request recheck.
SYNC_DISPATCH_HOLD_RETRY_AFTER_SECONDS = 60
SYNC_DISPATCH_HOLD_RECHECK_SECONDS = 2.0
SYNC_DISPATCH_HOLD_RECHECK_INTERVAL_SECONDS = 0.1


async def _stage_files_to_gcs_with_hold_recheck(paths: List[str]) -> None:
    deadline = time.monotonic() + SYNC_DISPATCH_HOLD_RECHECK_SECONDS
    while True:
        try:
            await run_blocking(sync_executor, _stage_files_to_gcs, paths)
            return
        except DestructiveOperationInProgress:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            await asyncio.sleep(min(SYNC_DISPATCH_HOLD_RECHECK_INTERVAL_SECONDS, remaining))


# Audio constants
AUDIO_SAMPLE_RATE = 16000

_V1_DEPRECATION_HEADERS = {'Deprecation': 'true', 'Link': '</v2/sync-local-files>; rel="successor-version"'}

# How far past the newest admitted filename start a claimed session end may
# run: one live-capture chunk of trailing audio, mirroring the trailing
# allowance recording-session binding itself grants (recording_session_target).
# Decode has not run at the staging seam, so the last file's duration is the
# one admitted-audio fact this slack stands in for.
SESSION_CLAIM_TRAILING_SLACK_SECONDS = 60.0


async def _offer_shadow_upload(**kwargs) -> None:
    # The shadow is best effort: its import or handoff must never fail a legacy upload.
    try:
        from utils.batch_pipeline.shadow_intake import offer_upload

        await offer_upload(**kwargs)
    except Exception as error:
        logger.info('event=batch_shadow_intake outcome=error exception_type=%s', type(error).__name__)


router = APIRouter(route_class=MultipartMaxPartSizeRoute, dependencies=[Depends(sync_stage.require_http_stage)])
router.include_router(coverage_router)
router.include_router(owner_cancel_router)


async def _renew_custody_lease(uid, conversation_id):
    if not record_lease.token_lease_serving(uid):
        return
    try:
        await run_blocking(
            db_executor,
            record_audio_db.renew_record_token_lease,
            uid,
            conversation_id,
            source='custody_append',
        )
    except Exception as error:
        logger.warning('event=record_token_lease_renewal outcome=unavailable exception_type=%s', type(error).__name__)
        raise HTTPException(status_code=503, detail='Retain local audio and retry custody admission') from error


@router.post('/v2/sync-capture-manifest', response_model=SyncCaptureManifestResponse)
async def create_sync_capture_manifest(
    payload: SyncCaptureManifestRequest,
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_device_id_hash: Optional[str] = Header(None, alias='X-Device-Id-Hash'),
    x_app_version: Optional[str] = Header(None, alias='X-App-Version'),
    retry_handle: Optional[str] = Header(None, alias='X-Omi-Wal-Retry', include_in_schema=False),
):
    device = resolve_client_device(
        x_app_platform=x_app_platform,
        x_device_id_hash=x_device_id_hash,
        x_app_version=x_app_version,
    )
    filenames = [item.name for item in payload.files]
    trusted = await run_blocking(
        db_executor,
        _capture_matches_server_conversation,
        uid,
        payload.conversation_id,
        filenames,
        device.client_device_id,
    )
    if not trusted:
        raise HTTPException(status_code=403, detail='Fresh capture provenance could not be verified')
    await _renew_custody_lease(uid, payload.conversation_id)
    claims = [item.model_dump() for item in payload.files]
    try:
        claimed = await run_blocking(
            db_executor,
            claim_conversation_manifest,
            uid,
            payload.conversation_id,
            claims,
        )
    except Exception as e:
        logger.error('sync capture manifest claim unavailable uid=%s error=%s', uid, type(e).__name__)
        raise HTTPException(status_code=503, detail='Fresh capture provenance is temporarily unavailable') from e
    if not claimed:
        raise HTTPException(status_code=409, detail='Conversation fresh content was already claimed')
    manifest = issue_capture_manifest(
        uid,
        device.client_device_id,
        payload.conversation_id,
        claims,
    )
    record_product_event(
        'sync_job_enqueued',
        client_kind=resolve_client_kind(x_app_platform=x_app_platform, user_agent=None),
        app_build=sanitize_app_build(x_app_version),
        uid=uid,
    )
    # This service may differ from backend-sync. Invite a probe only while a
    # memo exists. All manifest effects above still happen on their normal route.
    if valid_retry_handle(retry_handle, uid, device.client_device_id, payload.conversation_id, claims):
        try:
            if await has_conversation_wait_hint(uid, payload.conversation_id):
                return JSONResponse(content={'manifest': manifest}, headers={'X-Omi-Wal-Retry': 'check'})
        except Exception:
            pass
    return SyncCaptureManifestResponse(manifest=manifest)


@router.put(
    '/v2/sync-local-files',
    status_code=204,
    response_class=Response,
    responses={503: {'description': 'Only a typed record_capture_pending response defers the multipart upload'}},
)
async def check_sync_retry(
    payload: SyncCaptureManifestRequest,
    recording_session_id: Optional[str] = Query(None, include_in_schema=False),
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_device_id_hash: Optional[str] = Header(None, alias='X-Device-Id-Hash'),
    retry_handle: Optional[str] = Header(None, alias='X-Omi-Wal-Retry'),
    coverage_ticket: Optional[str] = Header(None, alias='X-Omi-Wal-Coverage', include_in_schema=False),
    recovery_request: Optional[str] = Header(None, alias=RECOVERY_HEADER, include_in_schema=False),
):
    """Check a live wait after manifest admission. A 204 directs the client to upload."""
    device = resolve_client_device(x_app_platform=x_app_platform, x_device_id_hash=x_device_id_hash)
    claims = [item.model_dump() for item in payload.files]
    if recovery_request == 'prepare':
        if device.client_device_id and len(claims) == 1 and coverage_recovery_enabled(uid):
            try:
                claim = validate_file_claims(claims)[0]
                name = claim['name']
                capture_at = get_timestamp_from_path(name)
                session = recording_session_id.strip() if isinstance(recording_session_id, str) else None
                explicit_target = None if payload.conversation_id == '-' else payload.conversation_id
                target = await run_blocking(db_executor, resolve_target, uid, explicit_target, session)
                if not target or target == '-':
                    return Response(status_code=204)
                content_id = sync_content_id_from_claims(uid, [(name, claim['sha256'])])
                first_wait = await run_blocking(
                    db_executor, first_recovery_wait, device.client_device_id, target, content_id
                )
                now = time.time()
                if first_wait is not None and 0 < first_wait <= now:
                    due = min(first_wait + 86400, capture_at + 28 * 86400)
                    if not is_early_capture_time(capture_at) and now >= due:
                        grant = issue_coverage_recovery_handle(uid, device.client_device_id, target, claim)
                        return Response(status_code=204, headers={RECOVERY_HEADER: grant})
            except (ValueError, RuntimeError):
                pass
        return Response(status_code=204)
    if isinstance(coverage_ticket, str):
        if coverage_precheck_enabled(uid) and coverage_wait_memo_enabled():
            proof = verify_coverage_ticket(
                coverage_ticket, uid, device.client_device_id, payload.conversation_id, claims
            )
            if proof is not None:
                key, size, expires = proof
                if await run_blocking(db_executor, cached_coverage_wait, key):
                    retry = min(int(expires - time.time()), coverage_wait_retry_after_seconds())
                    if retry > 0:
                        OMI_SYNC_COVERAGE_PRECHECK_DEFERRALS_TOTAL.inc()
                        OMI_SYNC_COVERAGE_PRECHECK_AVOIDED_AUDIO_BYTES_TOTAL.inc(size)
                        return JSONResponse(
                            status_code=503,
                            headers={'X-Omi-Wal-Coverage': 'wait'},
                            content={'code': 'record_capture_pending', 'retry_after_seconds': retry},
                        )
        return Response(status_code=204)
    if valid_retry_handle(retry_handle, uid, device.client_device_id, payload.conversation_id, claims):
        try:
            wait = await memoized_record_wait(uid, payload.conversation_id)
        except Exception:
            wait = None
        if wait is not None and valid_retry_handle(
            retry_handle, uid, device.client_device_id, payload.conversation_id, claims
        ):
            return wait
    return Response(status_code=204)


def _store_capture_end(uid: str, recording_session_id: str, marker: dict) -> str:
    outcome, conversation_id = capture_end_db.store(uid, recording_session_id, marker)
    if outcome == 'stored' and conversation_id:
        # Fail-open measurement: the marker is already durable on the session.
        pipeline_ledger.record_end(
            uid,
            conversation_id,
            end_type=marker['end_type'],
            end_at=marker['end_at'],
            end_observed_at=marker['end_observed_at'],
            last_speech_at=marker['last_speech_at'],
        )
    return outcome


@router.post('/v2/sync-capture-end', response_model=SyncCaptureEndResponse)
async def record_sync_capture_end(
    payload: SyncCaptureEndRequest,
    uid: str = Depends(auth.get_current_user_uid),
):
    """The phone states that a recording ended and how much of it is uploaded.

    Stored on the recording's own session document. It lets notes start once
    the recording's speech has landed, without the arrival-quiet wait. It never
    changes custody and never deletes or finalizes anything itself.
    """
    if not capture_end.enabled():
        capture_end.record_received(payload.end_type, 'disabled')
        return SyncCaptureEndResponse(accepted=False)
    try:
        marker = capture_end.normalize(
            end_type=payload.end_type,
            last_speech_at=payload.last_speech_at,
            end_decided_at=payload.end_decided_at,
            sent_at=payload.sent_at,
            pending_wals=payload.pending_wals,
            received_at=time.time(),
        )
    except ValueError as e:
        capture_end.record_received(payload.end_type, 'invalid')
        raise HTTPException(status_code=422, detail='Invalid capture end') from e
    try:
        outcome = await run_blocking(db_executor, _store_capture_end, uid, payload.recording_session_id, marker)
    except Exception as e:
        logger.error('sync capture end unavailable uid=%s error=%s', uid, type(e).__name__)
        raise HTTPException(status_code=503, detail='Capture end is temporarily unavailable') from e
    capture_end.record_received(marker['end_type'], outcome)
    # No session yet: no upload for this recording has been bound. The phone's
    # resend after its last accepted file covers that case.
    return SyncCaptureEndResponse(accepted=outcome != 'unbound', retry=outcome == 'unbound')


class AudioDownloadPendingResponse(BaseModel):
    status: str
    poll_after_ms: int


def _get_sync_rate_limit_telemetry_fields(uid: str) -> Dict[str, object]:
    """Load rejection-only account metadata without affecting the response path on read failures."""
    fields: Dict[str, object] = {
        'subscription_plan': 'unknown',
        'subscription_status': 'unknown',
        'fair_use_stage': 'unknown',
        'classifier_type': 'unknown',
    }
    try:
        state = fair_use_db.get_fair_use_state(uid)
        fields['fair_use_stage'] = state.get('stage')
        fields['classifier_type'] = state.get('last_classifier_type')
    except Exception as e:
        logger.warning('sync_rate_limit_telemetry fair_use_state_read_failed error=%s', type(e).__name__)

    try:
        subscription = users_db.get_existing_user_subscription(uid)
        if subscription is None:
            # This is the same effective default as get_user_subscription(), without
            # creating a Firestore record from a telemetry-only rejection path.
            fields['subscription_plan'] = 'basic'
            fields['subscription_status'] = 'active'
        else:
            fields['subscription_plan'] = subscription.plan
            fields['subscription_status'] = subscription.status
    except Exception as e:
        logger.warning('sync_rate_limit_telemetry subscription_read_failed error=%s', type(e).__name__)

    return fields


async def _fair_use_restriction_response(
    *,
    uid: str,
    retry_after: int | None,
    client_platform: object,
    device_hash: object,
    app_version: object,
    request_id: object = None,
    cloud_trace_context: object = None,
    base_headers: Optional[Dict[str, str]] = None,
    extra_content: Optional[Dict[str, object]] = None,
) -> JSONResponse:
    telemetry = await run_blocking(db_executor, _get_sync_rate_limit_telemetry_fields, uid)
    correlation_id = (
        validated_correlation_id(request_id) or validated_correlation_id(cloud_trace_context) or str(_uuid.uuid4())
    )
    safe_retry_after = bounded_fair_use_retry_after(retry_after)
    event = build_sync_rate_limit_event(
        uid=uid,
        device_hash=device_hash,
        app_platform=client_platform,
        app_version=app_version,
        subscription_plan=telemetry['subscription_plan'],
        subscription_status=telemetry['subscription_status'],
        fair_use_stage=telemetry['fair_use_stage'],
        classifier_type=telemetry['classifier_type'],
        retry_after=safe_retry_after,
        backend_revision=os.getenv('K_REVISION') or os.getenv('DD_VERSION'),
        correlation_id=correlation_id,
    )
    try:
        emit_sync_rate_limit_event(event)
    except Exception as e:
        logger.warning('sync_rate_limit_telemetry emit_failed error=%s', type(e).__name__)

    headers = fair_use_rate_limit_headers(safe_retry_after, base_headers)
    headers['X-Request-ID'] = correlation_id
    content: Dict[str, object] = {
        'code': FAIR_USE_RATE_LIMIT_CODE,
        'detail': 'Account temporarily restricted due to fair-use policy',
    }
    if extra_content:
        content.update(extra_content)
    return JSONResponse(status_code=429, headers=headers, content=content)


@router.post("/v1/sync/audio/{conversation_id}/precache", response_model=AudioPrecacheResponse, tags=['v1'])
def precache_conversation_audio_endpoint(
    conversation_id: str,
    uid: str = Depends(auth.get_current_user_uid),
):
    """
    Warm the audio cache for a conversation.
    Returns immediately - caching happens in background.
    """
    conversation = conversations_db.get_conversation(uid, conversation_id)
    if not conversation or conversation.get('deleted', False):
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")

    return sync_playback.precache_audio_files(
        uid,
        conversation_id,
        conversation.get('audio_files', []),
        **(
            {'playback_epoch': conversation['playback_eager_epoch']} if conversation.get('playback_eager_epoch') else {}
        ),
    )


@router.get("/v1/sync/audio/{conversation_id}/urls", response_model=AudioUrlsResponse, tags=['v1'])
def get_audio_signed_urls_endpoint(
    conversation_id: str,
    uid: str = Depends(auth.get_current_user_uid),
):
    """
    Get signed URLs for all audio files in a conversation.
    Synchronously caches the first uncached file for immediate playback.
    Remaining files are cached in background.

    Returns:
        List of audio file info with signed_url (if cached) or status "pending"
    """
    conversation = conversations_db.get_conversation(
        uid, conversation_id, read_site=FirestoreReadSite.SYNC_AUDIO_URLS_POLL
    )
    if not conversation or conversation.get('deleted', False):
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")

    return sync_playback.get_audio_signed_urls(
        uid, conversation_id, conversation.get('audio_files', []), conversation=conversation
    )


# **********************************************
# ********** AUDIO DOWNLOAD ENDPOINT ***********
# **********************************************


@router.get(
    "/v1/sync/audio/{conversation_id}/{audio_file_id}",
    tags=['v1'],
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "Audio stream.",
            "content": {
                "audio/wav": {"schema": {"type": "string", "format": "binary"}},
                "audio/mpeg": {"schema": {"type": "string", "format": "binary"}},
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
            },
        },
        202: {
            "description": "Audio artifact is being prepared.",
            "model": AudioDownloadPendingResponse,
        },
        206: {
            "description": "Partial audio stream.",
            "content": {
                "audio/wav": {"schema": {"type": "string", "format": "binary"}},
                "audio/mpeg": {"schema": {"type": "string", "format": "binary"}},
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
            },
        },
    },
)
def download_audio_file_endpoint(
    conversation_id: str,
    audio_file_id: str,
    request: Request,
    format: str = Query(default="wav", regex="^(wav|pcm)$"),
    uid: str = Depends(auth.get_current_user_uid),
):
    """
    Download audio file from private cloud sync in the specified format.
    Merges chunks on-demand.

    Args:
        conversation_id: ID of the conversation
        audio_file_id: ID of the audio file within the conversation
        request: FastAPI Request object (for Range header)
        format: Output format - 'wav' or 'pcm' (raw) (default: wav)
        uid: User ID (from authentication)

    Returns:
        StreamingResponse with the audio file in the requested format.
        Returns 206 Partial Content for Range requests, 200 OK for full file.
    """
    # Verify user owns the conversation
    conversation = conversations_db.get_conversation(uid, conversation_id)
    if not conversation or conversation.get('deleted', False):
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")

    # Find the audio file in the conversation
    audio_files = conversation.get('audio_files', [])
    audio_file = None
    for af in audio_files:
        if af.get('id') == audio_file_id or audio_file_id in (af.get('legacy_ids') or []):
            audio_file = af
            break

    if not audio_file:
        raise HTTPException(status_code=404, detail="Audio file not found in conversation")

    return sync_playback.download_audio_file_response(
        uid,
        conversation_id,
        audio_file['id'],
        audio_file,
        request,
        format,
        **(
            {'playback_epoch': conversation['playback_eager_epoch']} if conversation.get('playback_eager_epoch') else {}
        ),
    )


# **********************************************
# ************ SYNC LOCAL FILES ****************
# **********************************************


# response_model omitted: deprecated v1 endpoint with mixed dict + JSONResponse returns;
# the v2 typed equivalent (SyncJobStatusResponse) covers the contract.
@router.post("/v1/sync-local-files", deprecated=True, status_code=410)
def sync_local_files(uid: str = Depends(auth.get_current_user_uid)):
    """Retired by legacy-retire C6; v2 is the successor and the client retains local audio."""
    return JSONResponse(
        status_code=410,
        headers=_V1_DEPRECATION_HEADERS,
        content={
            'code': 'sync_v1_retired',
            'detail': 'Use /v2/sync-local-files; local audio was not consumed',
        },
    )


def _backfill_day_cap_defers(uid: str, lane: SyncLane, repair_identity: Optional[str], allowance: Any) -> bool:
    """Whether the unlimited_v2 backfill day cap defers this upload (historical lane only, never repairs)."""
    if lane is not SyncLane.BACKFILL or repair_identity is not None or not backfill_hours_cap.cap_enabled():
        return False
    return backfill_hours_cap.defers_upload(uid, allowance)


@router.post(  # v2 async sync-local-files
    "/v2/sync-local-files",
    status_code=202,
    response_model=SyncJobStartResponse,
    responses=SYNC_LOCAL_FILES_V2_RESPONSES,
)
@max_part_size(SYNC_AUDIO_MAX_PART_SIZE)
@designed_refusal.records_designed_refusals
@custody_lease.custody_upload
@future_capture_request.observe_upload
@designed_refusal.designed_refusal_outcome
async def sync_local_files_v2(
    files: List[UploadFile] = File(...),
    uid: str = Depends(auth.get_current_user_uid),
    conversation_id: str = Query(
        None, description="Target conversation ID to attach audio to (auto-sync from live capture)"
    ),
    recording_session_id: Optional[str] = Query(
        None,
        description=(
            "Client recording session id. When conversation_id is omitted and one "
            "conversation for this user, source, and device already carries this id, "
            "attach the audio to that conversation."
        ),
    ),
    audio_start_seconds: Optional[float] = Query(None),
    audio_end_seconds: Optional[float] = Query(None),
    repair_job_id: Optional[str] = Query(None, description='Original batch job for an exact custody repair bundle'),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_device_id_hash: Optional[str] = Header(None, alias='X-Device-Id-Hash'),
    x_app_version: Optional[str] = Header(None, alias='X-App-Version'),
    x_request_id: Optional[str] = Header(None, alias='X-Request-ID'),
    x_cloud_trace_context: Optional[str] = Header(None, alias='X-Cloud-Trace-Context'),
    x_omi_sync_capture_manifest: Optional[str] = Header(None, alias='X-Omi-Sync-Capture-Manifest'),
    x_omi_capture_evidence: Optional[str] = Header(None, alias='X-Omi-Capture-Evidence', include_in_schema=False),
    x_omi_firmware_version: Optional[str] = Header(None, alias='X-Omi-Firmware-Version'),
    x_omi_device_model: Optional[str] = Header(None, alias='X-Omi-Device-Model'),
    x_omi_conversation_geolocation: Optional[str] = Header(None, alias='X-Omi-Conversation-Geolocation'),
    x_omi_wal_retry: Optional[str] = Header(None, alias='X-Omi-Wal-Retry', include_in_schema=False),
    x_omi_wal_coverage: Optional[str] = Header(None, alias='X-Omi-Wal-Coverage', include_in_schema=False),
    x_omi_wal_coverage_recovery: Optional[str] = Header(None, alias=RECOVERY_HEADER, include_in_schema=False),
    x_omi_upload_trace: Optional[str] = Header(None, alias='X-Omi-Upload-Trace', include_in_schema=False),
    x_omi_upload_provenance: Optional[str] = Header(None, alias='X-Omi-Upload-Provenance', include_in_schema=False),
    x_omi_upload_measurement_seal_age_ms: Optional[List[str]] = Header(
        None, alias='X-Omi-Upload-Measurement-Seal-Age-Ms', include_in_schema=False
    ),
    x_omi_upload_hold: Optional[str] = Header(None, alias='X-Omi-Upload-Hold', include_in_schema=False),
    x_omi_upload_recovered: Optional[str] = Header(None, alias='X-Omi-Upload-Recovered', include_in_schema=False),
    x_omi_upload_journal_recovery: Optional[str] = Header(
        None, alias='X-Omi-Upload-Journal-Recovery', include_in_schema=False
    ),
    x_omi_upload_hold_age_ms: Optional[str] = Header(None, alias='X-Omi-Upload-Hold-Age-Ms', include_in_schema=False),
    end_id: Optional[str] = Query(None),
    x_app_build: Optional[str] = Header(None, alias='X-App-Build', include_in_schema=False),
    x_omi_upload_wal_seal_age_ms: Optional[List[str]] = Header(
        None, alias='X-Omi-Upload-Wal-Seal-Age-Ms', include_in_schema=False
    ),
):
    """
    Async version of sync-local-files. Saves raw files and returns 202
    immediately, then runs the full pipeline (decode → VAD → STT → LLM) as
    an async background task. The app polls GET /v2/sync-local-files/{job_id}.
    """
    # Empty/torn-header clips contain no audio frames. Acknowledge them before
    # clock/age admission; a bogus date on zero audio has nothing to recover.
    # Bind the request's trace before any handler or custody-wait mark can fire.
    designed_refusal.bind_request(x_cloud_trace_context)
    upload_filenames = [f.filename or '' for f in files]
    supplied_conversation_id = conversation_id  # Authenticate original custody proof before ignoring a stale target.
    repair_identity = repair_job_id if isinstance(repair_job_id, str) else None
    capture_received_at = time.time()
    upload_arrived_at = started_at.get()
    if upload_arrived_at is None:
        upload_arrived_at = capture_received_at  # Direct/internal adapter without HTTP middleware.
    # Measurement only: how long the oldest file waited on the phone, and why.
    capture_end.observe_trace(
        x_omi_upload_trace if isinstance(x_omi_upload_trace, str) else None,
        received_at=capture_received_at,
        client_headers={
            'x-app-platform': x_app_platform if isinstance(x_app_platform, str) else None,
            'x-app-version': x_app_version if isinstance(x_app_version, str) else None,
            'x-app-build': x_app_build if isinstance(x_app_build, str) else None,
        },
    )
    try:
        files = await run_blocking(sync_executor, prepare_sync_uploads, files, uid)
    except EmptySyncUpload:
        if repair_identity is not None:
            return JSONResponse(
                status_code=409,
                content={
                    'code': 'sync_repair_bundle_changed',
                    'detail': 'The original complete upload is required; retain local audio',
                },
            )
        return JSONResponse(status_code=200, content={'new_memories': [], 'updated_memories': []})
    compare_recovery_label(
        x_omi_upload_journal_recovery if isinstance(x_omi_upload_journal_recovery, str) else None,
        x_omi_upload_recovered,
        x_omi_upload_hold,
    )
    clamp_enabled = future_capture_clamp_enabled()
    if clamp_enabled:
        future_capture_request.classify_upload((file.filename or '' for file in files), capture_received_at)
    try:
        recovery_hint = clamp_enabled and any(
            is_implausible_future_capture_time(get_timestamp_from_path(file.filename or ''), now=capture_received_at)
            or (
                capture_clock_run_from_path(file.filename or '')
                and not is_early_capture_time(get_timestamp_from_path(file.filename or ''))
            )
            for file in files
        )
    except (IndexError, ValueError):
        recovery_hint = False  # Ordinary staging still returns the typed malformed-name refusal.
    recovery_source_id = None
    if recovery_hint:
        try:
            recovery_source_id = await run_blocking(
                db_executor, recovery_source_conversation, uid, supplied_conversation_id
            )
        except BatchPrivacyBlocked as error:
            future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
            return (
                JSONResponse(status_code=200, content=deleted_conversation_result(0))
                if is_conversation_deleted(error)
                else privacy_blocked_response()
            )
        conversation_id = None  # No stale record wait, live-owner lookup or explicit binding for unknown time.
    if repair_identity is None and (recent_wait := await memoized_record_wait(uid, conversation_id)) is not None:
        # The same conversation-level custody wait answered moments ago: repeat
        # it before saving, archiving or decoding these bytes (audio retained).
        future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
        return recent_wait
    if isinstance(recording_session_id, str):
        recording_session_id = recording_session_id.strip() or None
    else:
        recording_session_id = None
    sync_app_build = sanitize_app_build(x_app_version)
    ledger_fence_mode = await run_blocking(db_executor, get_sync_ledger_fence_mode)
    if ledger_fence_mode is SyncLedgerFenceMode.STANDBY:
        future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
        # An invalid setting also fails closed to STANDBY; only a configured cutover is designed.
        if await run_blocking(db_executor, sync_ledger_fence_standby_configured):
            designed_refusal.mark_designed_refusal('sync_ledger_fence_cutover', x_cloud_trace_context)
        # The one-time hard-revision-retirement cutover intentionally blocks
        # before app-managed raw-file persistence or a content claim. Clients
        # retain their WAL/audio and retry after the services become active.
        return JSONResponse(
            status_code=503,
            headers={'Retry-After': '60'},
            content={
                'code': 'sync_ledger_fence_cutover',
                'detail': 'Sync is briefly pausing safely; local audio was not consumed',
            },
        )
    ledger_fence_active = ledger_fence_mode is SyncLedgerFenceMode.ACTIVE

    # Browser/mobile clients carry capture provenance in these request headers.
    # It must survive both the inline and Cloud Tasks pipeline branches.
    client_device_context = resolve_client_device(
        x_app_platform=x_app_platform if isinstance(x_app_platform, str) else None,
        x_device_id_hash=x_device_id_hash if isinstance(x_device_id_hash, str) else None,
        x_app_version=x_app_version if isinstance(x_app_version, str) else None,
    )
    geolocation = geolocation_from_private_header(x_omi_conversation_geolocation)

    filenames = [f.filename or '' for f in files]
    capture_claims = parse_s1_upload_claims(x_omi_capture_evidence, filenames)
    manifest_claims = verify_capture_manifest(
        x_omi_sync_capture_manifest,
        uid,
        client_device_context.client_device_id,
        supplied_conversation_id,
        upload_filenames,
    )
    manifest_claims = nonempty_manifest_claims(manifest_claims, filenames)
    record_snapshot = {}
    has_server_capture_proof = (
        not recovery_hint
        and manifest_claims is not None
        and await run_blocking(
            db_executor,
            _capture_matches_server_conversation,
            uid,
            conversation_id,
            filenames,
            client_device_context.client_device_id,
            snapshot_out=record_snapshot,
        )
    )
    # Off the event loop, a cold process gives its first ramp read a bounded wait, so a
    # fresh instance cannot admit legacy work on the 'on' default after the ramp went
    # draining/dark (M3 review; batch intake reads the mode the same way).
    legacy_mode = await run_blocking(db_executor, legacy_dark.current_mode, uid)
    legacy_allowed = legacy_dark.legacy_admission_allowed(legacy_mode)
    legacy_mode_read_at = time.monotonic()
    lane_decision = classify_sync_lane(
        filenames,
        client_device_id=client_device_context.client_device_id if has_server_capture_proof else None,
        # Preserve allowed promotion in ON, including ramp-read failures, without
        # the retired Redis budget. DARK/draining still pass False unchanged.
        allow_legacy_fresh=legacy_allowed,
    )
    # Fresh is optional for LEGACY uploads: a live-only refusal must preserve
    # their existing backfill acceptance. Resolve before recording the final lane.
    fresh_refused = False
    retry_after = None
    if lane_decision.lane == SyncLane.FRESH:
        hard_restricted, retry_after = await run_blocking(critical_executor, get_hard_restriction_status, uid)
        refusal_reason = None
        if hard_restricted:
            refusal_reason = 'legacy_fresh_hard_restricted'
        elif await run_blocking(db_executor, is_daily_audio_ceiling_exceeded, uid):
            logger.info('sync_v2: daily audio ceiling reached uid=%s', uid)
            refusal_reason = 'legacy_fresh_daily_ceiling'
            retry_after = retry_after_until_next_utc_day()
        if refusal_reason:
            if lane_decision.trust == CaptureTimeTrust.LEGACY:
                lane_decision = replace(lane_decision, lane=SyncLane.BACKFILL, reason=refusal_reason)
            else:
                fresh_refused = True

    checkpoint_id = (
        end_checkpoint.identifier(end_id)
        if not recovery_hint and not fresh_refused and lane_decision.lane is SyncLane.FRESH
        else None
    )
    if checkpoint_id:
        candidate = conversation_id if isinstance(conversation_id, str) else None
        try:
            owner = await end_checkpoint.bind_batch_owner(uid, checkpoint_id, candidate)
        except Exception as error:
            logger.warning(
                'event=end_checkpoint_owner_bind outcome=unavailable exception_type=%s', type(error).__name__
            )
            checkpoint_id = None
        else:
            if candidate and owner != candidate:
                return JSONResponse(status_code=409, content={'code': 'end_checkpoint_owner_mismatch'})
            conversation_id = owner

    try:
        OMI_SYNC_LANE_ADMISSIONS_TOTAL.labels(
            lane=lane_decision.lane.value, trust=lane_decision.trust.value, reason=lane_decision.reason
        ).inc()
    except Exception:
        pass
    if lane_decision.lane is SyncLane.BACKFILL:
        try:
            await run_blocking(sync_executor, validate_backfill_uploads, files)
        except HTTPException:
            future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
            raise
    logger.info(
        'sync_lane_admission uid=%s device_hash=%s platform=%s app_version=%s lane=%s trust=%s age_seconds=%s reason=%s',
        uid,
        client_device_context.device_hash,
        client_device_context.platform,
        client_device_context.app_version,
        lane_decision.lane.value,
        lane_decision.trust.value,
        lane_decision.maximum_age_seconds,
        lane_decision.reason,
    )
    if lane_decision.lane == SyncLane.BACKFILL and os.getenv('SYNC_BACKFILL_ENABLED', 'true').lower() != 'true':
        future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
        designed_refusal.mark_designed_refusal('backfill_disabled', x_cloud_trace_context)
        return JSONResponse(
            status_code=503,
            headers={'Retry-After': '3600', 'X-Omi-Rate-Limit-Reason': 'backfill_capacity'},
            content={
                'code': 'backfill_capacity',
                'detail': 'Historical recovery is paused; local audio was not consumed',
            },
        )
    try:
        OMI_SYNC_RECORDING_AGE_SECONDS.labels(lane=lane_decision.lane.value).observe(
            lane_decision.maximum_age_seconds or 0
        )
    except Exception:
        pass

    if not lane_decision.automatic_recovery_allowed and repair_identity is None:
        future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
        return JSONResponse(
            status_code=422,
            content={
                'code': 'backfill_lookback_exceeded',
                'detail': 'Recording is older than the automatic recovery window; local audio was not consumed',
                'lane': lane_decision.lane.value,
            },
        )
    if fresh_refused:
        future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
        return await _fair_use_restriction_response(
            uid=uid,
            retry_after=retry_after,
            client_platform=client_device_context.platform,
            device_hash=client_device_context.device_hash,
            app_version=client_device_context.app_version,
            request_id=x_request_id if isinstance(x_request_id, str) else None,
            cloud_trace_context=x_cloud_trace_context if isinstance(x_cloud_trace_context, str) else None,
        )

    # A lookup failure must not durably lock: unlike gating the live listen socket, nothing
    # routinely re-checks is_locked later, so a transient blip would paywall it forever (#15232).
    # Reuse the first answer. At 0, preserve the old wrapper + conditional second lookup,
    # including its different lock decision if allowance state changes between calls.
    if lever_enabled('sync_allowance_single_resolve', uid):
        allowance = await run_blocking(critical_executor, resolve_transcription_allowance, uid)
        has_credits = allowance.managed
    else:
        has_credits = await run_blocking(critical_executor, has_transcription_credits, uid)
        allowance = None
    should_lock = False
    if not has_credits:
        if allowance is None:
            allowance = await run_blocking(critical_executor, resolve_transcription_allowance, uid)
        should_lock = (
            allowance.reason not in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS
            and allowance.reason != 'usage_budget_exhausted'
        )

    # The unlimited_v2 backfill day cap is enforced here and only here: an over-cap
    # historical upload is refused retryably before any audio is consumed, so the
    # phone keeps it and retries after the UTC day rolls. No server hold is created.
    if backfill_hours_cap.cap_enabled() and lane_decision.lane is SyncLane.BACKFILL and repair_identity is None:
        if allowance is None:
            allowance = await run_blocking(critical_executor, resolve_transcription_allowance, uid)
        if await run_blocking(
            critical_executor, _backfill_day_cap_defers, uid, lane_decision.lane, repair_identity, allowance
        ):
            future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
            designed_refusal.mark_designed_refusal('backfill_day_cap', x_cloud_trace_context)
            return JSONResponse(
                status_code=503,
                headers={
                    'Retry-After': str(retry_after_until_next_utc_day()),
                    'X-Omi-Rate-Limit-Reason': 'backfill_capacity',
                },
                content={
                    'code': 'backfill_capacity',
                    'detail': 'Daily historical recovery limit reached; local audio was not consumed',
                },
            )

    # Detect source
    source = detect_source_from_filenames([f.filename for f in files])

    cloud_tasks_dispatch_enabled = is_cloud_tasks_dispatch_enabled()
    byok_enabled = has_byok_keys()
    cloud_task_eligible = cloud_tasks_dispatch_enabled and not byok_enabled

    # Create job_id early so we have it for the directory
    job_id = str(_uuid.uuid4())
    job_dir = f'syncing/{uid}/{job_id}'

    backfill_slot_acquired = False
    # V2 admission never acquires the historical Redis slot. The kill switch
    # changes worker dispatch only; neither setting can pace uploads with 429.

    paths = []
    content_id: Optional[str] = None
    sequencer_registration_started = False

    try:
        await custody_lease.begin_upload(uid, conversation_id, job_id, recording_session_id=recording_session_id)
        # --- Fast path: save raw files only (< 2s typical) ---
        # Use sync_executor, NOT storage_executor — storage is saturated with
        # background pipeline cleanup/GCS work and would queue the 202 response.
        try:
            paths = await run_blocking(sync_executor, _retrieve_file_paths_v2, files, uid, job_id, probe_future=True)
        except SyncCaptureTimeRejected:
            future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
            logger.info('sync_upload_refused uid=%s status=400 reason=invalid_capture_time', uid)
            # Typed 400 for implausible capture times (beyond the shared
            # future-skew tolerance or before 2024). Released clients only see
            # the status + detail; new clients can act on the code.
            return JSONResponse(
                status_code=400,
                content={'code': INVALID_CAPTURE_TIME_CODE, 'detail': INVALID_CAPTURE_TIME_DETAIL},
            )

        retained_capture_offsets = await run_blocking(
            db_executor,
            retained_source_offsets,
            paths,
            uid=uid,
            device_id=client_device_context.client_device_id,
            received_at=capture_received_at,
        )
        # Staging a future clock is only a probe. New 600s-to-24h stamps and
        # disabled recovery still get today's typed 400; retained source proof
        # alone can carry an admitted file through that band on a later retry.
        for path in paths:
            stamp = get_timestamp_from_path(path)
            rejection = capture_time_rejection(
                datetime.fromtimestamp(stamp, timezone.utc),
                now=datetime.fromtimestamp(capture_received_at, timezone.utc),
            )
            if path not in retained_capture_offsets and rejection is not None:
                future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
                _record_capture_time_admission(rejection, ahead_seconds=max(0, stamp - capture_received_at))
                raise FutureCaptureRefused()
        retained_capture = bool(retained_capture_offsets)
        if retained_capture:
            try:
                await run_blocking(sync_executor, validate_backfill_paths, paths)
            except BackfillInputLimitExceeded:
                future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
                raise
            if os.getenv('SYNC_BACKFILL_ENABLED', 'true').lower() != 'true':
                future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
                designed_refusal.mark_designed_refusal('retained_recovery_disabled', x_cloud_trace_context)
                raise HTTPException(503, detail='Historical recovery is paused; retain local audio')
            lane_decision = replace(
                lane_decision,
                lane=SyncLane.BACKFILL,
                trust=CaptureTimeTrust.UNTRUSTED,
                reason='retained_capture_recovery',
                maximum_age_seconds=None,
            )
        early_capture_received_at = (
            capture_received_at if any(is_early_capture_time(get_timestamp_from_path(path)) for path in paths) else None
        )
        future_capture = any(
            is_implausible_future_capture_time(get_timestamp_from_path(path), now=capture_received_at) for path in paths
        )
        estimated_capture = future_capture_clamp_enabled() and any(
            capture_clock_run_from_path(path) and not is_early_capture_time(get_timestamp_from_path(path))
            for path in paths
        )
        if future_capture or estimated_capture or retained_capture:
            try:
                recovery_source_id = await run_blocking(
                    db_executor, recovery_source_conversation, uid, supplied_conversation_id
                )
            except BatchPrivacyBlocked as error:
                future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
                return (
                    JSONResponse(status_code=200, content=deleted_conversation_result(0))
                    if is_conversation_deleted(error)
                    else privacy_blocked_response()
                )
            # Old WALs may carry a live conversation stamp. Keep custody proof
            # authenticated against the submitted ID, but never use it as a
            # temporal target for this isolated recovery source.
            conversation_id = None
            checkpoint_id = None
            record_snapshot = {}
        capture_clock_policy = (
            RECEIPT_CLOCK_POLICY if retained_capture else ESTIMATED_POLICY if estimated_capture else None
        )
        if future_capture:
            future_paths = [
                path
                for path in paths
                if is_implausible_future_capture_time(get_timestamp_from_path(path), now=capture_received_at)
            ]
            require_future_upload(future_paths, received_at=capture_received_at)
            if (
                any(capture_clock_run_from_path(path) for path in future_paths)
                and not client_device_context.client_device_id
            ):
                future_capture_request.mark(FutureCaptureOutcome.IDENTITY_REQUIRED)
                designed_refusal.mark_designed_refusal('capture_clock_identity_required', x_cloud_trace_context)
                return JSONResponse(
                    status_code=503,
                    headers={'Retry-After': '30'},
                    content={'code': 'capture_clock_identity_required', 'detail': 'Retain local audio and retry'},
                )
            # Future clocks are a batch-only extension. Legacy and early-clock
            # admission/placement keep main's existing context and behavior.
            capture_clock_policy = RECEIPT_CLOCK_POLICY
        # One server-clock offset per request shifts the client's
        # recording-session audio bounds onto the server clock before any
        # temporal comparison (recording-session binding compares them against
        # server-clock conversation rows). Admitted data only: at this staging
        # seam decode has not run, so the basis is the staged filename starts
        # alone — the pipeline recomputes the offset from decoded durations
        # after VAD — and a claimed end past the admitted span plus one
        # live-capture chunk of slack (the same trailing allowance session
        # binding grants) is clipped to it, so an inflated client claim can
        # neither widen the claimed span nor move the session matching
        # interval. Files keep their raw capture-clock names and keys.
        if isinstance(audio_start_seconds, (int, float)) and isinstance(audio_end_seconds, (int, float)):
            admitted_file_starts = []
            for filename in filenames:
                try:
                    admitted_file_starts.append(float(get_timestamp_from_path(filename)))
                except (IndexError, ValueError):
                    continue  # Admission above rejects unparseable names with the typed 400.
            if admitted_file_starts:
                if early_capture_received_at is not None or future_capture or estimated_capture or retained_capture:
                    # Reset clocks prove no server-clock interval. Do not use
                    # a possibly years-wide client claim for session lookup;
                    # source-frame custody evidence keeps its original meaning.
                    audio_start_seconds = audio_end_seconds = None
                else:
                    admitted_end = max(admitted_file_starts) + SESSION_CLAIM_TRAILING_SLACK_SECONDS
                    audio_start_seconds = float(audio_start_seconds)
                    audio_end_seconds = min(float(audio_end_seconds), admitted_end)
                    session_clock_offset = capture_clock_offset(max(admitted_file_starts))
                    if session_clock_offset > 0:
                        audio_start_seconds -= session_clock_offset
                        audio_end_seconds -= session_clock_offset

        if manifest_claims is not None and not await run_blocking(
            sync_executor, manifest_claims_match_paths, manifest_claims, paths
        ):
            if backfill_slot_acquired:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
                backfill_slot_acquired = False
            future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
            return JSONResponse(
                status_code=422,
                content={
                    'code': 'capture_manifest_mismatch',
                    'detail': 'Fresh capture manifest did not match the uploaded audio',
                },
            )

        recovery_device = client_device_context.client_device_id
        recovery_eligible = (
            repair_identity is None
            and not (recovery_hint or future_capture or estimated_capture or retained_capture)
            and recovery_device is not None
            and coverage_recovery_enabled(uid)
        )
        recovery_file_ids = []
        if (
            recovery_eligible
            and x_omi_wal_coverage == '1'
            and filenames == upload_filenames
            and coverage_names_supported(filenames)
        ):
            content_id, recovery_file_ids = await run_blocking(sync_executor, compute_sync_content_ids, uid, paths)
        else:
            content_id = await run_blocking(sync_executor, compute_sync_content_id, uid, paths)
        coverage_recovery_handle = (
            x_omi_wal_coverage_recovery
            if recovery_eligible
            and len(paths) == len(files) == 1
            and is_coverage_recovery_handle(x_omi_wal_coverage_recovery)
            else None
        )
        if repair_identity is not None and not await run_blocking(
            db_executor, repair_upload_owner_matches, uid, content_id, repair_identity
        ):
            # Already accepted bytes may outlive the new-upload lookback. Only
            # the exact original owner may cross that boundary; a changed or
            # foreign bundle cannot write an archive or enter fresh admission.
            future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
            return JSONResponse(
                status_code=409,
                content={'code': 'sync_repair_bundle_changed', 'detail': 'Retain the original complete local upload'},
            )

        from utils.batch_pipeline import go_session

        session_pin = None
        if go_session.configured() and not byok_enabled:
            pin = await run_blocking(db_executor, go_session.owner_pin, uid)
            if pin.admits_go:
                session_pin = pin
        ledger = (
            await run_blocking(db_executor, legacy_dark.read_ledger_row, uid, content_id)
            if session_pin is None
            else None
        )
        if ledger and ledger.get('status') == 'owner_cancelled':
            return owner_cancelled_response(ledger.get('job_id'), total_files=len(files), lane=lane_decision.lane.value)

        archive_paths = None

        async def erase_rejected_archives():
            if archive_paths:
                await run_blocking(sync_executor, delete_rejected_upload_archives, uid, job_id, archive_paths)

        async def archive_originals():
            nonlocal archive_paths
            if archive_paths is not None:
                return
            # Keep original bytes before any 202, content-cache hit, decode or VAD.
            # An archive failure leaves the client responsible for retrying its WAL.
            archive_paths = await custody_lease.archive(
                archive_mobile_batch_raw_files,
                uid,
                paths,
                {
                    'app_version': client_device_context.app_version,
                    'firmware': x_omi_firmware_version if isinstance(x_omi_firmware_version, str) else None,
                    'device_model': x_omi_device_model if isinstance(x_omi_device_model, str) else None,
                    'conversation_id': conversation_id if isinstance(conversation_id, str) else None,
                    'sync_job_id': job_id,
                },
            )

            custody_lease.stored(paths, archive_paths)

        candidate_policy = resolve_batch_policy(uid)
        intake_evidence = IntakeRouteEvidence()
        batch_policy = (
            candidate_policy
            if session_pin is not None
            else await run_blocking(
                db_executor,
                ramp_admission_policy,
                uid,
                candidate_policy,
                content_id=content_id,
                conversation_id=conversation_id if isinstance(conversation_id, str) else None,
                incoming_audio_seconds=audio_span(
                    {'audio_start_seconds': audio_start_seconds, 'audio_end_seconds': audio_end_seconds}
                ),
                evidence=intake_evidence,
            )
        )
        if session_pin is not None:
            record_response = RecordUploadRoute.BATCH
        elif repair_identity is not None:
            # Exact repair ownership is checked by batch admission before it
            # can accept. Never let a changed repair bundle take a fresh or
            # synchronous record route, even outside today's admission cohort.
            record_response = RecordUploadRoute.BATCH
        else:
            record_response = await observe_upload(
                registered_record_response,
                x_omi_capture_evidence,
                filenames,
                uid=uid,
                conversation_id=conversation_id if isinstance(conversation_id, str) else None,
                content_id=content_id,
                paths=paths,
                source=source.value,
                client_device_id=client_device_context.client_device_id,
                byok_enabled=byok_enabled,
                recording_session_id=(
                    None if future_capture or estimated_capture or retained_capture else recording_session_id
                ),
                policy=batch_policy,
                before_coverage=archive_originals,
                capture_claims=capture_claims,
                loaded_conversation=record_snapshot if record_snapshot.get('record_lane_owner') else None,
                # A legacy_final_pass_v1 owner is re-homed once legacy is dark.
                legacy_mode=legacy_mode,
                evidence=intake_evidence,
                **({'coverage_recovery_handle': coverage_recovery_handle} if coverage_recovery_handle else {}),
            )
        if isinstance(record_response, JSONResponse):
            coverage = getattr(record_response, 'retry_coverage', None)
            if getattr(record_response, 'coverage_wait', False):
                compatible = x_omi_wal_coverage == '1'
                OMI_SYNC_COVERAGE_MULTIPART_WAITS_TOTAL.labels(protocol='coverage_v1' if compatible else 'legacy').inc()
                recovery_target = getattr(record_response, 'coverage_wait_conversation', None)
                recovery_wait_observed = bool(recovery_file_ids and recovery_target and recovery_target != '-')
                if recovery_device and recovery_wait_observed:
                    await run_blocking(
                        db_executor,
                        remember_recovery_waits,
                        recovery_device,
                        recovery_target,
                        recovery_file_ids,
                        int(time.time()),
                    )
                if compatible and (coverage_precheck_enabled(uid) or recovery_wait_observed):
                    record_response.headers['X-Omi-Wal-Coverage'] = 'pending'
            if (
                x_omi_wal_coverage == '1'
                and coverage is not None
                and client_device_context.client_device_id
                and filenames == upload_filenames
                and coverage_names_supported(filenames)
                and coverage_precheck_enabled(uid)
            ):
                owner, memo_key, size = coverage
                issued_at = int(time.time())
                remaining = await run_blocking(db_executor, coverage_wait_remaining_seconds, memo_key)
                if remaining > 1:
                    record_response.headers['X-Omi-Wal-Coverage'] = issue_coverage_ticket(
                        uid,
                        client_device_context.client_device_id,
                        supplied_conversation_id or '-',
                        content_id,
                        owner,
                        memo_key,
                        size,
                        issued_at + min(remaining - 1, COVERAGE_TICKET_SECONDS),
                    )
            # Only this branch has both checked the signed manifest against
            # staged bytes and identified the exact conversation memo writer.
            # An early memo hit has not verified the bytes. A coverage wait can
            # still require archive, lease, settlement and partial-wake work.
            if (
                x_omi_wal_retry == '1'
                and conversation_id
                and getattr(record_response, 'retry_conversation', None) == conversation_id
                and has_server_capture_proof
                and client_device_context.client_device_id
                and manifest_claims
                and filenames == upload_filenames
                and len(set(filenames)) == len(filenames)
                and not any(capture_clock_run_from_path(path) for path in paths)
                and all(get_timestamp_from_path(path) <= capture_received_at for path in paths)
            ):
                record_response.headers['X-Omi-Wal-Retry'] = issue_retry_handle(
                    uid, client_device_context.client_device_id, conversation_id, manifest_claims
                )
            future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
            if checkpoint_id and record_response.status_code < 300:
                await end_checkpoint.observe_existing_upload(
                    uid,
                    checkpoint_id,
                    content_id,
                    conversation_id,
                    audio_end_seconds if isinstance(audio_end_seconds, (float, int)) else None,
                )
            return record_response

        if session_pin is None:
            await archive_originals()

        batch_attempted = False
        if record_response is RecordUploadRoute.BATCH:
            # This conversation already has a durable batch-sync owner. New
            # owner-load narrowing cannot transfer its later WAL to legacy.
            batch_policy = replace(candidate_policy, batch_enabled=True)

        if record_response is RecordUploadRoute.BATCH or (
            record_response is not RecordUploadRoute.LEGACY and candidate_policy.batch_enabled
        ):
            # Route ownership is durable before any acceptance; neither errors
            # nor rollback may start a legacy twin or release this batch claim.
            sequencer_registration_started = True
            batch_attempted = True
            upload_recovered = x_omi_upload_recovered == '1'
            seal_age = (
                parse_upload_age_ms(x_omi_upload_wal_seal_age_ms[0])
                if isinstance(x_omi_upload_wal_seal_age_ms, list) and len(x_omi_upload_wal_seal_age_ms) == 1
                else None
            )
            measurement_seal_age = (
                parse_upload_age_ms(x_omi_upload_measurement_seal_age_ms[0], maximum=30 * 86_400_000)
                if isinstance(x_omi_upload_measurement_seal_age_ms, list)
                and len(x_omi_upload_measurement_seal_age_ms) == 1
                else None
            )
            admission_measurement = capture_end.admission_measurement(
                x_omi_upload_provenance,
                measurement_seal_age,
                x_omi_upload_trace if isinstance(x_omi_upload_trace, str) else None,
                arrived_at=upload_arrived_at,
                fresh_lane=lane_decision.lane is SyncLane.FRESH and not (upload_recovered or repair_identity),
            )
            batch_response = await accept_batch_upload(
                uid=uid,
                job_id=job_id,
                content_id=content_id,
                repair_job_id=repair_identity,
                paths=paths,
                lane=lane_decision.lane.value,
                recording_age_seconds=lane_decision.maximum_age_seconds,
                tail_capture_received_at=(
                    capture_received_at
                    if lane_decision.trust is CaptureTimeTrust.DEVICE_BOUND
                    and lane_decision.lane is SyncLane.FRESH
                    and not (early_capture_received_at or capture_clock_policy or upload_recovered)
                    and not any(capture_clock_run_from_path(path) for path in paths)
                    else None
                ),
                source=source.value,
                should_lock=should_lock,
                conversation_id=conversation_id if isinstance(conversation_id, str) else None,
                client_device_id=client_device_context.client_device_id,
                client_platform=client_device_context.platform,
                byok_enabled=byok_enabled,
                intake_context={
                    **({'end_id': checkpoint_id} if checkpoint_id else {}),
                    **context_fields(
                        {
                            'upload_arrived_at': upload_arrived_at,
                            'upload_entitlement': await run_blocking(db_executor, upload_entitlement.classify, uid),
                            'upload_app_platform': x_app_platform,
                            'upload_wal_seal_age_ms': seal_age,
                            'upload_fresh_journal_seal_age_ms': (
                                measurement_seal_age
                                if admission_measurement and admission_measurement[:2] == ('batch_journal', 'fresh')
                                else None
                            ),
                            **({'upload_hold_state': x_omi_upload_hold} if isinstance(x_omi_upload_hold, str) else {}),
                            'upload_recovered': upload_recovered,
                        }
                    ),
                    **({'capture_source_conversation_id': recovery_source_id} if recovery_source_id else {}),
                    **({'capture_clock_policy': capture_clock_policy} if capture_clock_policy is not None else {}),
                    **(
                        {
                            'retained_capture_offsets_by_name': {
                                os.path.basename(path): offset for path, offset in retained_capture_offsets.items()
                            }
                        }
                        if capture_clock_policy is not None
                        else {}
                    ),
                    **(
                        {
                            'capture_received_at': (
                                capture_received_at
                                if future_capture or estimated_capture or retained_capture
                                else early_capture_received_at
                            )
                        }
                        if early_capture_received_at is not None
                        or future_capture
                        or estimated_capture
                        or retained_capture
                        else {}
                    ),
                    'recording_session_id': recording_session_id,
                    'audio_start_seconds': (
                        audio_start_seconds if isinstance(audio_start_seconds, (int, float)) else None
                    ),
                    'audio_end_seconds': audio_end_seconds if isinstance(audio_end_seconds, (int, float)) else None,
                    'geolocation': geolocation.model_dump(mode='json') if geolocation else None,
                    'filenames': filenames,
                    'capture_evidence_claims': capture_claims,
                    'raw_capture_paths': archive_paths,
                    **({'_go_session_pin': session_pin} if session_pin is not None else {}),
                },
                record_router=registered_record_response,
                policy=batch_policy,
                evidence=intake_evidence,
                sync_predecessor=os.getenv('K_SERVICE') == 'backend-sync',
            )
            if batch_response is not None:
                if (
                    isinstance(batch_response, JSONResponse)
                    and batch_response.status_code == 202
                    and json.loads(batch_response.body).get('reason_code') == 'owner_cancelled'
                ):
                    await erase_rejected_archives()
                # Count only a fresh admission this request (a re-ACK of prior
                # custody, a fence/unavailable response, or a rehomed final-pass
                # owner is a follow-on, not a batch landing).
                if intake_evidence.batch_accepted and not intake_evidence.final_pass_owner_followed:
                    record_upload_outcome('batch')
                    capture_end.observe_admission(admission_measurement, time.time() - upload_arrived_at)
                    observe_hold_age(
                        x_omi_upload_hold_age_ms,
                        x_omi_upload_hold,
                        upload_recovered,
                        upload_trace=x_omi_upload_trace,
                        received_at=capture_received_at,
                    )
                if checkpoint_id and batch_response.status_code < 300 and not intake_evidence.batch_accepted:
                    await end_checkpoint.observe_existing_upload(
                        uid,
                        checkpoint_id,
                        content_id,
                        conversation_id,
                        audio_end_seconds if isinstance(audio_end_seconds, (float, int)) else None,
                    )
                return batch_response
            if session_pin is not None:
                raise sync_finalization_retrying()
            sequencer_registration_started = False

        if future_capture:
            if not batch_attempted:
                future_capture_request.mark(FutureCaptureOutcome.ROUTE_DECLINED)
            # A cohort/language/capacity decline retains the phone's files;
            # this policy can never fall through to a legacy reader.
            raise FutureCaptureRefused()

        if estimated_capture or retained_capture:
            # A repaired clock must retain its per-source isolation even when
            # the batch cohort/language/capacity path declines this upload.
            designed_refusal.mark_designed_refusal('repaired_clock_batch_declined', x_cloud_trace_context)
            return JSONResponse(
                status_code=503,
                headers={'Retry-After': '30'},
                content={
                    'code': 'sync_batch_unavailable',
                    'detail': 'Sync is temporarily unavailable; retain local audio',
                },
            )

        if legacy_allowed and time.monotonic() - legacy_mode_read_at > legacy_dark.ADMISSION_REVALIDATE_SECONDS:
            # A legacy job is created only on a young mode read: a request that read 'on'
            # and then stalled (a long batch decode, a slow fallback) must not carry it past
            # a draining re-home of the same conversation (final_pass_rehome's flip grace).
            legacy_mode = await run_blocking(db_executor, legacy_dark.current_mode, uid)
            legacy_allowed = legacy_dark.legacy_admission_allowed(legacy_mode)

        if not legacy_allowed:
            # Legacy-dark (contract (h)): never create a legacy job. Content legacy
            # already owns is answered by the fence; anything else keeps its audio.
            ledger_row = await run_blocking(db_executor, legacy_dark.read_ledger_row, uid, content_id)
            owner_job_present = await run_blocking(db_executor, legacy_dark.legacy_owner_job_present, ledger_row)
            decision = legacy_dark.fence_decision(ledger_row, legacy_mode, owner_job_present=owner_job_present)
            if record_response is RecordUploadRoute.LEGACY and decision.action is not legacy_dark.FenceAction.ACK:
                # The conversation's durable legacy_final_pass_v1 owner holds this recording
                # (h, invariant 4), even with no content-ledger row: acknowledge it as batch
                # intake does, never a 409 retry loop and never a new legacy job (M3 review).
                decision = legacy_dark.FenceDecision(
                    legacy_dark.FenceAction.ACK,
                    legacy_dark.LegacyDarkReason.LEGACY_ACTIVE,
                    legacy_dark.LegacyOwnership.ACTIVE,
                )
            await run_blocking(sync_executor, _cleanup_files, paths)
            await run_blocking(sync_executor, shutil.rmtree, job_dir, True)
            if decision.ownership is legacy_dark.LegacyOwnership.OWNER_CANCELLED:
                await erase_rejected_archives()
            return (
                legacy_dark.fence_response(decision, total_files=len(files), lane=lane_decision.lane.value)
                or legacy_dark.admission_refused_response()
            )
        if record_response is RecordUploadRoute.LEGACY:
            admission_reason = legacy_dark.LegacyAdmissionReason.LEGACY_RECORD_OWNER
        elif batch_attempted:
            admission_reason = legacy_dark.LegacyAdmissionReason.INTAKE_FALLBACK
        else:
            admission_reason = legacy_dark.LegacyAdmissionReason.BATCH_NOT_ENABLED
        legacy_dark.record_legacy_admission(admission_reason, legacy_mode)
        legacy_outcome = legacy_landing_outcome(intake_evidence, candidate_batch_enabled=candidate_policy.batch_enabled)
        if legacy_outcome is not None:
            # Fresh routing decisions only: an upload following a durable owner
            # (legacy record owner, prior content receipt, final-pass owner) has
            # no fresh decision and stays outside the closed outcome set.
            record_upload_outcome(legacy_outcome)

        # Create Redis job — total_segments=0 until VAD completes in background
        await run_blocking(
            db_executor,
            create_sync_job,
            uid,
            total_files=len(files),
            total_segments=0,
            job_id=job_id,
            # Live WAL uploads already supply their target and recording session.
            # Session-only uploads keep an unknown target; do not infer membership.
            recording_ids=[recording_session_id] if recording_session_id else [],
            target_conversation_id=conversation_id if isinstance(conversation_id, str) else None,
            lane=lane_decision.lane.value,
            capture_time_trust=lane_decision.trust.value,
            recording_age_seconds=lane_decision.maximum_age_seconds,
            content_id=content_id,
            # A named enqueue can lose its acknowledgement after Cloud Tasks
            # accepts it. Mark eligible jobs as Cloud Tasks-owned before that
            # call so the ambiguity never starts an unfenced inline twin.
            dispatch_mode=(
                'sequenced'
                if cloud_task_eligible and lane_decision.lane == SyncLane.BACKFILL and uid_sequencer.enabled()
                else 'cloud_tasks' if cloud_task_eligible else 'inline'
            ),
            **({'end_id': checkpoint_id, 'end_through_s': audio_end_seconds} if checkpoint_id else {}),
            policy=batch_policy,
            ledger_fence_mode=(
                SyncLedgerFenceMode.ACTIVE.value if ledger_fence_active else SyncLedgerFenceMode.LEGACY.value
            ),
        )
        claim = await run_blocking(
            db_executor,
            claim_sync_content,
            uid,
            content_id,
            job_id,
            lane_decision.lane.value,
        )
        if claim.get('outcome') == 'owner_cancelled':
            await erase_rejected_archives()
            await run_blocking(db_executor, mark_job_failed, job_id, 'Owner cancelled', reason_code='owner_cancelled')
            return owner_cancelled_response(claim.get('job_id'), total_files=len(files), lane=lane_decision.lane.value)
        if claim.get('outcome') in {'completed', 'held'}:
            cached_result = claim.get('result') or {}
            await run_blocking(db_executor, mark_job_completed, job_id, cached_result)
            if backfill_slot_acquired:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
                backfill_slot_acquired = False
            return JSONResponse(
                status_code=202,
                content={
                    'job_id': job_id,
                    'status': 'completed',
                    'total_files': len(files),
                    'total_segments': cached_result.get('total_segments', 0),
                    'poll_after_ms': 0,
                    'lane': lane_decision.lane.value,
                },
            )
        if claim.get('outcome') == 'capped':
            # Keep the ordinary 202 -> failed-job contract: the shipped WAL
            # reconciler retries this content with its per-file budget. An
            # upload 400 strands it, while a scoped 503 pauses the whole account.
            await run_blocking(
                db_executor,
                mark_job_failed,
                job_id,
                'Repeated content failure paused',
                reason_code='sync_repeat_failure_paused',
            )
            if backfill_slot_acquired:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
                backfill_slot_acquired = False
            failure_key = claim.get('failure_key')
            logger.warning(
                'event=sync_repeat_failure_cap outcome=paused lane=%s failure_key=%s device_hash=%s',
                lane_decision.lane.value,
                failure_key if failure_key in {'invalid_audio', 'persistent_persistence'} else 'unknown',
                client_device_context.client_device_id[-8:] if client_device_context.client_device_id else 'none',
            )
            return JSONResponse(
                status_code=202,
                content={
                    'job_id': job_id,
                    'status': 'failed',
                    'total_files': len(files),
                    'total_segments': 0,
                    'poll_after_ms': 0,
                    'lane': lane_decision.lane.value,
                },
            )
        if claim.get('outcome') == 'busy':
            if checkpoint_id:
                await end_checkpoint.observe_existing_upload(
                    uid,
                    checkpoint_id,
                    content_id,
                    conversation_id,
                    audio_end_seconds if isinstance(audio_end_seconds, (float, int)) else None,
                )
            await run_blocking(db_executor, delete_sync_job, job_id)
            if backfill_slot_acquired:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
                backfill_slot_acquired = False
            return sync_content_in_progress_response(claim.get('job_id'))
        try:
            OMI_SYNC_LANE_JOBS_TOTAL.labels(
                lane=lane_decision.lane.value,
                trust=lane_decision.trust.value,
                outcome='admitted',
            ).inc()
        except Exception:
            pass

        # Transfer ownership of raw paths to the background task
        await _offer_shadow_upload(
            uid=uid,
            content_id=content_id,
            paths=paths,
            lane=lane_decision.lane.value,
            age=lane_decision.maximum_age_seconds,
            conversation_id=conversation_id if isinstance(conversation_id, str) else None,
            source=source.value,
            device_id=client_device_context.client_device_id,
            byok=byok_enabled,
            policy=batch_policy,
            should_lock=should_lock,
        )
        owned_paths = list(paths)
        paths = []  # Prevent finally cleanup of files now owned by bg task

        if lane_decision.lane == SyncLane.BACKFILL and not cloud_task_eligible:
            # Fail closed: backfill may run only on the dedicated queue/service.
            # BYOK cannot be serialized into Cloud Tasks, so it is retained on
            # device until an isolated BYOK path exists.
            await run_blocking(sync_executor, _cleanup_files, owned_paths)
            await _finalize_sync_job_failure(
                job_id=job_id,
                uid=uid,
                content_id=content_id,
                error_code='sync_backfill_dispatch_unavailable',
                outcome=TranscriptionOutcome.CONFIG_ERROR,
                provider='unknown',
                model='unknown',
                lane=lane_decision.lane.value,
            )
            if backfill_slot_acquired:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
                backfill_slot_acquired = False
            return JSONResponse(
                status_code=503,
                headers={'Retry-After': '30', 'X-Omi-Rate-Limit-Reason': 'backfill_capacity'},
                content={
                    'code': 'backfill_capacity',
                    'detail': 'Historical recovery is temporarily unavailable; local audio was not consumed',
                },
            )

        dispatched = False
        # Fresh BYOK requests retain the legacy inline path. Backfill was
        # rejected above because it may never consume fresh capacity.
        if cloud_task_eligible:
            try:
                # sync_executor, NOT storage_executor — same reasoning as the
                # file save above (#7372): a saturated storage pool would queue
                # the staging upload and delay the 202.
                await _stage_files_to_gcs_with_hold_recheck(owned_paths)
            except Exception as e:
                dispatch_hold = isinstance(e, DestructiveOperationInProgress)
                dispatch_reason = (
                    SyncDispatchFailureReason.DISPATCH_HOLD
                    if dispatch_hold
                    else SyncDispatchFailureReason.STAGING_FAILED
                )
                failure_reason = dispatch_reason.value
                OMI_SYNC_DISPATCH_FAILURES_TOTAL.labels(
                    reason=reason_label(ReasonFamily.SYNC_DISPATCH, dispatch_reason, SyncDispatchFailureReason)
                ).inc()
                logger.log(
                    logging.INFO if dispatch_hold else logging.ERROR,
                    'event=sync_dispatch outcome=%s reason=%s lane=%s exception_type=%s',
                    'held' if dispatch_hold else 'staging_failed',
                    failure_reason,
                    lane_decision.lane.value,
                    type(e).__name__,
                )
                # Staging failed before any task was submitted, so it is safe
                # to remove partial blobs, terminalize, and free the claim for
                # a client WAL retry.
                await delete_staged_blobs_async(owned_paths)
                await run_blocking(sync_executor, _cleanup_files, owned_paths)
                await _finalize_sync_job_failure(
                    job_id=job_id,
                    uid=uid,
                    content_id=content_id,
                    error_code='dispatch_hold' if dispatch_hold else 'sync_dispatch_staging_failed',
                    outcome=TranscriptionOutcome.UPSTREAM_ERROR,
                    provider='unknown',
                    model='unknown',
                    lane=lane_decision.lane.value,
                )
                if backfill_slot_acquired:
                    await run_blocking(db_executor, release_backfill_slot, uid, job_id)
                    backfill_slot_acquired = False
                if dispatch_hold:
                    designed_refusal.mark_designed_refusal('dispatch_hold', x_cloud_trace_context)
                    return JSONResponse(
                        status_code=503,
                        headers={
                            'Retry-After': str(SYNC_DISPATCH_HOLD_RETRY_AFTER_SECONDS),
                            'X-Omi-Rate-Limit-Reason': failure_reason,
                        },
                        content={
                            'code': 'dispatch_hold',
                            'detail': 'Sync dispatch is temporarily paused; local audio was not consumed',
                        },
                    )
                return JSONResponse(
                    status_code=503,
                    headers={'Retry-After': '30'},
                    content={
                        'code': 'sync_dispatch_unavailable',
                        'detail': 'Sync dispatch is temporarily unavailable; local audio was not consumed',
                    },
                )

            enqueue_payload = {
                'schema_version': 1,
                'job_id': job_id,
                'uid': uid,
                'raw_blob_paths': owned_paths,
                **({'raw_capture_paths': archive_paths} if archive_paths else {}),
                **({'capture_evidence_claims': capture_claims} if capture_claims else {}),
                'source': source.value,
                'should_lock': should_lock,
                'conversation_id': conversation_id,
                'recording_session_id': recording_session_id,
                'audio_start_seconds': audio_start_seconds,
                'audio_end_seconds': audio_end_seconds,
                'geolocation': geolocation.model_dump(mode='json') if geolocation else None,
                'client_device_id': client_device_context.client_device_id,
                'client_platform': client_device_context.platform,
                'enqueued_at': time.time(),
                **({'capture_received_at': early_capture_received_at} if early_capture_received_at is not None else {}),
                'lane': lane_decision.lane.value,
                'capture_time_trust': lane_decision.trust.value,
                'recording_age_seconds': lane_decision.maximum_age_seconds,
                'content_id': content_id,
                'ledger_fence_mode': (
                    SyncLedgerFenceMode.ACTIVE.value if ledger_fence_active else SyncLedgerFenceMode.LEGACY.value
                ),
            }
            if (
                lane_decision.lane == SyncLane.BACKFILL
                and uid_sequencer.enabled()
                and legacy_dark.sequencer_registration_allowed(legacy_mode)
            ):
                # The Firestore record, not a Cloud Task acknowledgement, is
                # the durable 202 boundary. Waiting jobs hold no HTTP worker.
                # An ambiguous Firestore acknowledgement may already have
                # committed. Never release its content claim on that path.
                sequencer_registration_started = True
                try:
                    await run_blocking(
                        db_executor,
                        sync_backfill_sequencer.register_job,
                        uid,
                        job_id,
                        enqueue_payload,
                        lane_decision.oldest_capture_at,
                    )
                except Exception as error:
                    # A committed Firestore transaction can lose its reply.
                    # An authoritative read converts that to a safe 202.
                    # If the read also fails, keep all recovery material and
                    # refuse to assert that the job was accepted.
                    registered = await run_blocking(db_executor, sync_backfill_sequencer.is_registered, uid, job_id)
                    if not registered:
                        # A fast worker may have consumed the last pending
                        # document and cleared its active owner before this read.
                        observed_job = await run_blocking(db_executor, get_sync_job, job_id)
                        registered = bool(observed_job and observed_job.get('status') in TERMINAL_STATUSES)
                    if not registered:
                        sequencer_registration_started = False
                        await delete_staged_blobs_async(owned_paths)
                        await run_blocking(sync_executor, _cleanup_files, owned_paths)
                        await _finalize_sync_job_failure(
                            job_id=job_id,
                            uid=uid,
                            content_id=content_id,
                            error_code='sync_sequencer_registration_failed',
                            outcome=TranscriptionOutcome.UPSTREAM_ERROR,
                            provider='unknown',
                            model='unknown',
                            lane=lane_decision.lane.value,
                        )
                        logger.error(
                            'event=sync_uid_sequencer action=registered outcome=failed exception_type=%s',
                            type(error).__name__,
                        )
                        return JSONResponse(
                            status_code=503,
                            headers={'Retry-After': '30'},
                            content={
                                'code': 'sync_dispatch_unavailable',
                                'detail': 'Historical recovery is temporarily unavailable',
                            },
                        )
                try:
                    await run_blocking(db_executor, uid_sequencer.kick, uid)
                except Exception as error:
                    # The accepted record is durable. A Scheduler tick will
                    # rediscover it; returning 503 here would trigger a second
                    # phone upload for the same content.
                    logger.error(
                        'event=sync_uid_sequencer action=kick outcome=deferred exception_type=%s',
                        type(error).__name__,
                    )
                dispatched = True
            enqueue_error = None
            if lane_decision.lane == SyncLane.BACKFILL and not dispatched:
                # Register the direct path before its task can run. A later
                # flag-on revision waits for this bounded direct-work window.
                await run_blocking(db_executor, backfill_cutover.note_direct_admission, uid, job_id)
            for enqueue_attempt in range(0 if dispatched else 2):
                try:
                    await run_blocking(db_executor, enqueue_sync_job, enqueue_payload)
                    dispatched = True
                    break
                except Exception as e:
                    enqueue_error = e

            if dispatched:
                try:
                    OMI_SYNC_DISPATCH_ATTEMPTS_TOTAL.labels(mode='cloud_tasks', app_build=sync_app_build).inc()
                except Exception:
                    pass
                record_product_event(
                    'sync_job_enqueued',
                    client_kind=resolve_client_kind(x_app_platform=x_app_platform, user_agent=None),
                    app_build=sync_app_build,
                    uid=uid,
                )
            else:
                # A lost Cloud Tasks acknowledgement is ambiguous: the named
                # task may already exist and can be executing. Preserve every
                # durable worker input and claim, and never start inline work.
                logger.error(
                    'event=sync_dispatch outcome=enqueue_uncertain lane=%s enqueue_attempts=2 exception_type=%s',
                    lane_decision.lane.value,
                    type(enqueue_error).__name__ if enqueue_error is not None else 'Exception',
                )
                try:
                    OMI_SYNC_DISPATCH_ATTEMPTS_TOTAL.labels(mode='enqueue_uncertain', app_build=sync_app_build).inc()
                except Exception:
                    pass
                try:
                    await run_blocking(sync_executor, _cleanup_files, owned_paths)
                    await run_blocking(sync_executor, shutil.rmtree, job_dir, True)
                except Exception as e:
                    logger.error(
                        'event=sync_post_enqueue_cleanup outcome=failed exception_type=%s',
                        type(e).__name__,
                    )
                return JSONResponse(
                    status_code=202,
                    content={
                        'job_id': job_id,
                        'status': 'queued',
                        'total_files': len(files),
                        'total_segments': 0,
                        'poll_after_ms': 3000,
                        'lane': lane_decision.lane.value,
                    },
                )

            if dispatched:
                try:
                    # The handler instance downloads from GCS; local copies are done
                    await run_blocking(sync_executor, _cleanup_files, owned_paths)
                    await run_blocking(sync_executor, shutil.rmtree, job_dir, True)
                except Exception as e:
                    logger.error(
                        'event=sync_post_enqueue_cleanup outcome=failed exception_type=%s',
                        type(e).__name__,
                    )

        if not dispatched:
            if not cloud_tasks_dispatch_enabled:
                record_fallback(
                    component='sync_dispatch',
                    from_mode='cloud_tasks',
                    to_mode='inline',
                    reason='dispatch_disabled',
                    outcome='recovered',
                )
                try:
                    OMI_SYNC_DISPATCH_ATTEMPTS_TOTAL.labels(mode='inline', app_build=sync_app_build).inc()
                except Exception:
                    pass
                record_product_event(
                    'sync_job_enqueued',
                    client_kind=resolve_client_kind(x_app_platform=x_app_platform, user_agent=None),
                    app_build=sync_app_build,
                    uid=uid,
                )
            elif byok_enabled:
                record_fallback(
                    component='sync_dispatch',
                    from_mode='cloud_tasks',
                    to_mode='inline',
                    reason='byok',
                    outcome='recovered',
                )
                try:
                    OMI_SYNC_DISPATCH_ATTEMPTS_TOTAL.labels(mode='inline', app_build=sync_app_build).inc()
                except Exception:
                    pass
                record_product_event(
                    'sync_job_enqueued',
                    client_kind=resolve_client_kind(x_app_platform=x_app_platform, user_agent=None),
                    app_build=sync_app_build,
                    uid=uid,
                )

            # Inline work needs the same lease as Cloud Tasks. Without it, a
            # long healthy inline worker looks stale to a polling client and its
            # durable retry claim can be released underneath it.
            acquire_inline_lock = try_acquire_sync_job_run_lock if ledger_fence_active else try_acquire_job_run_lock
            inline_run_lock_token = await run_blocking(db_executor, acquire_inline_lock, job_id)
            if inline_run_lock_token:
                converged = None
                can_start = True
                if ledger_fence_active:
                    try:
                        converged = await run_blocking(
                            db_executor,
                            bind_or_converge_sync_ledger_completion,
                            job_id=job_id,
                            uid=uid,
                            content_id=content_id,
                            run_lock_token=inline_run_lock_token,
                        )
                    except SyncJobRunLeaseLost:
                        # A higher epoch is now the durable owner. Drop our
                        # unused Redis lease so the winner is not blocked for
                        # the full lock TTL, and keep local material for retry.
                        can_start = False
                        logger.warning('event=sync_inline outcome=ledger_lease_lost')
                        try:
                            await run_blocking(db_executor, release_job_run_lock, job_id, inline_run_lock_token)
                        except Exception:
                            pass
                        inline_run_lock_token = None
                if can_start:
                    if converged is not None:
                        await run_blocking(sync_executor, _cleanup_files, owned_paths)
                        await run_blocking(sync_executor, shutil.rmtree, job_dir, True)
                        await run_blocking(db_executor, release_job_run_lock, job_id, inline_run_lock_token)
                        return JSONResponse(
                            status_code=202,
                            content={
                                'job_id': job_id,
                                'status': 'completed',
                                'total_files': len(files),
                                'total_segments': converged.get('total_segments', 0),
                                'poll_after_ms': 0,
                                'lane': lane_decision.lane.value,
                            },
                        )
                    # Async coordinator: runs on event loop, offloads blocking work to pools.
                    # No thread pool slot held for the full pipeline duration (fixes #7361).
                    start_background_task(
                        run_full_pipeline_background_async(
                            job_id,
                            uid,
                            owned_paths,
                            source,
                            should_lock,
                            job_dir,
                            conversation_id,
                            geolocation=geolocation,
                            client_device_id=client_device_context.client_device_id,
                            client_platform=client_device_context.platform,
                            sync_lane=lane_decision.lane.value,
                            content_id=content_id,
                            run_lock_token=inline_run_lock_token if ledger_fence_active else None,
                            inline_run_lock_token=inline_run_lock_token,
                            content_run_bound=ledger_fence_active,
                            ledger_fence_active=ledger_fence_active,
                            **({'raw_capture_paths': archive_paths} if archive_paths else {}),
                            **({'capture_evidence_claims': capture_claims} if capture_claims else {}),
                            recording_session_id=recording_session_id,
                            audio_start_seconds=audio_start_seconds,
                            audio_end_seconds=audio_end_seconds,
                            capture_received_at=early_capture_received_at,
                        ),
                        name=f'sync_pipeline:{job_id}',
                    )
            else:
                logger.warning('event=sync_inline outcome=lease_unavailable')

        return JSONResponse(
            status_code=202,
            content={
                'job_id': job_id,
                'status': 'queued',
                'total_files': len(files),
                'total_segments': 0,
                'poll_after_ms': 3000,
                'lane': lane_decision.lane.value,
            },
        )
    except FutureCaptureRefused:
        return JSONResponse(
            status_code=400, content={'code': INVALID_CAPTURE_TIME_CODE, 'detail': INVALID_CAPTURE_TIME_DETAIL}
        )
    except HTTPException as error:
        if error.status_code == 400:
            future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
            reason = error.detail.get('code', 'server_refused') if isinstance(error.detail, dict) else 'server_refused'
            logger.info('sync_upload_refused uid=%s status=400 reason=%s', uid, reason)
            return JSONResponse(status_code=400, content={'code': reason, 'detail': 'Invalid sync file format'})
        if backfill_slot_acquired:
            try:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
            except Exception:
                pass
        raise
    except Exception as e:
        logger.error('event=sync_ingest outcome=failed exception_type=%s', type(e).__name__)
        if content_id and not sequencer_registration_started:
            try:
                await run_blocking(db_executor, release_sync_content_claim, uid, content_id, job_id)
            except Exception:
                pass
        if backfill_slot_acquired:
            try:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
            except Exception:
                pass
        raise HTTPException(
            status_code=500,
            detail='Sync upload could not be accepted; local audio remains available.',
        )
    finally:
        _cleanup_files(paths)


@router.post('/v2/sync-local-files/{job_id}/release-hold', response_model=SyncUploadHoldReleaseResponse)
def release_sync_upload_hold(job_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """Precise owner-authenticated user-open hint; no priority promotion.

    Generic polling, Home refresh and app foreground never call this operation.
    The normal per-owner limiter bounds repeated hints; wrong-owner and unknown
    handles have the same response. The producer kill switch does not gate it.
    """
    if not admit_sync_job_poll(uid):
        raise HTTPException(status_code=429, detail='Sync job polling too frequent; retry later')
    if not job_id.startswith('bp_') or len(job_id) > 128 or '/' in job_id:
        raise HTTPException(status_code=404, detail='Sync job not found')
    from database.batch_pipeline_coalescing import release_for_open
    from database.batch_pipeline_store import FirestoreStore
    from utils.sync.stage import current_stage

    try:
        release_for_open(FirestoreStore(f'batch_pipeline_{current_stage()}'), uid, job_id, time.time())
    except BatchPrivacyBlocked:
        return privacy_blocked_response()
    return {'accepted': True}


@router.get("/v2/sync-local-files/{job_id}", response_model=SyncJobStatusResponse, response_model_exclude_none=True)
def get_sync_job_status(
    job_id: str,
    uid: str = Depends(auth.get_current_user_uid),
    surface_open: bool = False,  # Retain the released query parameter.
    x_omi_custody_repair_protocol: Optional[str] = Header(None, alias='X-Omi-Custody-Repair-Protocol'),
):
    """Poll for the status of an async sync job."""
    OMI_SYNC_JOB_POLL_REQUESTS_TOTAL.inc()
    if not admit_sync_job_poll(uid):
        OMI_SYNC_JOB_POLL_THROTTLED_TOTAL.inc()
        raise HTTPException(
            status_code=429,
            detail='Sync job polling too frequent; retry later',
            headers={'Retry-After': str(SYNC_POLL_WINDOW_SECONDS)},
        )
    return _read_sync_job_status(job_id, uid, x_omi_custody_repair_protocol)


# Go admission uses an opaque handle in this namespace. Python and legacy
# handles keep their existing poll path, including when the Go cohort is empty.


def _go_status_ledger_row(job_id: str, uid: str) -> dict:
    from database._client import get_data_plane_firestore_client
    from google.cloud.firestore_v1 import transactional
    from google.cloud.firestore_v1.base_query import FieldFilter

    client = get_data_plane_firestore_client()
    user = client.collection('users').document(uid)
    query = (
        user.collection(sync_stage.collection_name('sync_content_ledger'))
        .where(filter=FieldFilter('job_id', '==', job_id))
        .limit(2)
    )

    @transactional
    def read(transaction):
        rows = query.get(transaction=transaction, timeout=5.0)
        if len(rows) != 1:
            raise HTTPException(status_code=404, detail='Sync job not found')
        row = rows[0].to_dict() or {}
        if row.get('engine') == 'go' and row.get('status') != 'owner_cancelled':
            blocked = _go_poll_privacy_blocked(client, user, uid, row, transaction)
            if blocked:
                row.setdefault('batch_go', {})['privacy_blocked'] = True
        return row

    return read(client.transaction(read_only=True))


def _go_poll_privacy_blocked(client, user, uid, row, transaction) -> bool:
    from string import hexdigits

    from database.account_deletion_policy import account_deletion_blocks_access, normalize_account_deletion_status
    from database.batch_pipeline_privacy import privacy_owner_key

    batch_go = row.get('batch_go') or {}
    if batch_go.get('privacy_blocked'):
        return True

    # Python may revoke authority independently of the Go writer. Read the
    # authority at the same Firestore snapshot as the materialized result.
    def read(collection, key):
        return client.collection(collection).document(key).get(transaction=transaction, timeout=5.0)

    marker = read('account_deletions', uid)
    marker_status = normalize_account_deletion_status(
        marker_exists=marker.exists, raw_status=(marker.to_dict() or {}).get('wipe_status')
    )
    if account_deletion_blocks_access(marker_status):
        return True
    authority = read('batch_pipeline_privacy', privacy_owner_key(uid)).to_dict() or {}
    epoch = read('batch_pipeline_privacy_global', 'epoch').to_dict() or {}
    token = authority.get('memo_token')
    if (
        type(authority.get('generation')) is not int
        or authority['generation'] != row.get('privacy_generation')
        or authority.get('memo_schema') != 1
        or not isinstance(token, str)
        or len(token) != 32
        or any(c not in hexdigits for c in token)
        or authority.get('blocked') is not False
        or authority.get('purging') is not False
        or authority.get('memo_blocked', False) is not False
        or epoch.get('frozen') is not False
    ):
        return True
    subjects = batch_go.get('status_subjects') or []
    return any(
        user.collection('deleted_conversations').document(cid).get(transaction=transaction, timeout=5.0).exists
        for cid in subjects
    )


def _read_go_sync_job_status(job_id: str, uid: str, *, artifact_retry: bool) -> dict | JSONResponse:
    if len(job_id) > 128 or '/' in job_id:
        raise HTTPException(status_code=404, detail='Sync job not found')
    from utils.batch_pipeline import go_session
    from utils.batch_pipeline.go_engine import GoAdmissionUnavailable

    if go_session.is_handle(job_id):
        try:
            status = go_session.status(uid, job_id)
        except GoAdmissionUnavailable:
            raise sync_finalization_retrying() from None
        if status is None:
            raise HTTPException(status_code=404, detail='Sync job not found')
        return status
    row = _go_status_ledger_row(job_id, uid)
    epoch = row.get('engine_epoch')
    if row.get('engine') != 'go' or type(epoch) is not int or epoch < 1 or row.get('job_id') != job_id:
        raise HTTPException(status_code=404, detail='Sync job not found')

    # The materialized view carries the same public fields as intake.py:285-499.
    # Erasure stamps its disposition on this row before any stale view can be served.
    batch_go = row.get('batch_go') or {}
    status = batch_go.get('status')
    cancelled = row.get('status') == 'owner_cancelled'
    if not cancelled and (batch_go.get('privacy_blocked') or (status and status.get('privacy_blocked'))):
        return privacy_blocked_response()
    if not status or not status.get('status'):
        raise sync_finalization_retrying()
    status = {**status, 'job_id': job_id}
    if cancelled:
        total = status['total_segments']
        status.update(
            status='failed',
            reason_code='owner_cancelled',
            result=None,
            poll_after_ms=0,
            processed_segments=0,
            successful_segments=0,
            failed_segments=total,
            errors=[],
        )
        status.pop('retry_after', None)
        status.pop('retry_at', None)

    result = status.get('result')
    if result and 'frame_outcomes_v1' in result and not experiment('batch_frame_outcomes', uid):
        status['result'] = {key: value for key, value in result.items() if key != 'frame_outcomes_v1'}
    if status.get('retry_at') is not None:
        status['retry_after'] = max(0, int(status['retry_at']) - int(time.time()))
    if status.get('reason_code') == 'batch_artifact_missing' and not artifact_retry:
        status.update(status='processing', poll_after_ms=300000)
    return with_custody_hold_poll_hint(status)


def _read_sync_job_status(job_id: str, uid: str, x_omi_custody_repair_protocol: Optional[str]):
    try:
        if job_id.startswith(GO_BATCH_STATUS_PREFIX):
            return _read_go_sync_job_status(job_id, uid, artifact_retry=x_omi_custody_repair_protocol == '1')
        durable = (
            get_durable_job_status(job_id, uid, artifact_retry=True)
            if x_omi_custody_repair_protocol == '1'
            else get_durable_job_status(job_id, uid)
        )
    except BatchPrivacyBlocked:
        return privacy_blocked_response()
    except Exception as error:
        if not is_transaction_retry_failure(error):
            raise
        raise sync_finalization_retrying() from error
    if durable is not None:
        return with_custody_hold_poll_hint(durable)
    job = get_sync_job(job_id)
    if job and job['uid'] != uid:
        raise HTTPException(status_code=403, detail="Not authorized to view this sync job")
    # A read can reconcile a proven content completion without rewriting Redis,
    from utils.sync.completed_status import get_completed_legacy_status

    try:
        completed = get_completed_legacy_status(job_id, uid, job)
    except Exception as error:
        logger.error('event=sync_status_reconciliation outcome=retrying exception_type=%s', type(error).__name__)
        raise sync_finalization_retrying()
    if completed is not None:
        record_fallback(
            component='sync_dispatch',
            from_mode='redis_status',
            to_mode='durable_completion',
            reason='unavailable',
            outcome='recovered',
        )
        return with_custody_hold_poll_hint(completed)
    if not job:
        retired = acknowledge_retired_handle(job_id, uid)  # custody-held expiry-retired handles
        if retired is not None:
            return with_custody_hold_poll_hint(retired)
        raise HTTPException(status_code=404, detail="Sync job not found or expired")

    # A stale state can only be finalized by the holder of the same run lease
    # as Cloud Tasks/inline execution. Re-read after acquiring it so an active
    # worker can never be failed by a concurrent status poll.
    # Inline work can include executor leaves that outlive coordinator
    # cancellation. Do not let a polling read become a competing terminal
    # owner: retained client audio remains recoverable if the inline worker
    # dies, and only Cloud Tasks jobs use the owned stale finalizer.
    fence_mode = get_sync_ledger_fence_mode()
    job_uses_fence = sync_job_uses_ledger_fence(job)
    if (
        fence_mode is not SyncLedgerFenceMode.STANDBY
        and not (job_uses_fence and fence_mode is not SyncLedgerFenceMode.ACTIVE)
        and is_sync_job_stale(job)
        and job.get('dispatch_mode') == 'cloud_tasks'
    ):
        acquire_stale_lock = try_acquire_sync_job_run_lock if job_uses_fence else try_acquire_job_run_lock
        stale_lock_token = acquire_stale_lock(job_id)
        if stale_lock_token:
            try:
                locked_job = get_sync_job(job_id)
                if (
                    locked_job
                    and locked_job.get('uid') == uid
                    and locked_job.get('dispatch_mode') == 'cloud_tasks'
                    and is_sync_job_stale(locked_job)
                ):
                    locked_job_uses_fence = sync_job_uses_ledger_fence(locked_job)
                    finalized = None
                    if locked_job_uses_fence:
                        finalized = bind_or_converge_sync_ledger_completion(
                            job_id=job_id,
                            uid=uid,
                            content_id=locked_job.get('content_id'),
                            run_lock_token=stale_lock_token,
                        )
                    if finalized is None:
                        finalized = finalize_sync_job_failure_now(
                            job_id=job_id,
                            uid=uid,
                            content_id=locked_job.get('content_id'),
                            error_code=(
                                'sync_dispatch_lost' if locked_job.get('status') == 'queued' else 'sync_worker_stale'
                            ),
                            outcome=TranscriptionOutcome.UPSTREAM_ERROR,
                            provider=locked_job.get('stt_provider', 'unknown'),
                            model=locked_job.get('stt_model', 'unknown'),
                            lane=locked_job.get('lane', SyncLane.FRESH.value),
                            run_lock_token=stale_lock_token if locked_job_uses_fence else None,
                        )
                    if finalized is not None:
                        job = finalized
                    if finalized is not None and locked_job.get('lane') == SyncLane.BACKFILL.value:
                        try:
                            release_backfill_slot(uid, job_id)
                        except Exception as error:
                            logger.error(
                                'event=sync_stale_finalize outcome=release_slot_failed exception_type=%s',
                                type(error).__name__,
                            )
            except SyncJobRunLeaseLost:
                # A newer epoch owns the durable ledger; polling must leave its
                # retry material and Redis state untouched rather than 500.
                logger.warning('event=sync_stale_finalize outcome=lease_lost retry_material=preserved')
            finally:
                release_job_run_lock(job_id, stale_lock_token)

    if (
        job.get('status') in ('failed', 'partial_failure')
        and sync_job_uses_ledger_fence(job)
        and isinstance(job.get('content_id'), str)
    ):
        # Do not expose an ACKable terminal result until the retry claim is
        # recoverable again: otherwise a WAL re-upload receives ``busy`` for
        # the ledger stale window and looks permanently stuck to the client.
        try:
            release_sync_content_claim_after_job_retired(
                uid, job['content_id'], job_id, **terminal_repeat_failure_kwargs(job)
            )
        except Exception as error:
            logger.error('event=sync_terminal_cleanup outcome=retrying exception_type=%s', type(error).__name__)
            raise sync_finalization_retrying()
        # Retaining an epoch counter after the durable claim is recoverable is
        # safe; never keep a client WAL pending solely for that optimization.
        delete_sync_job_run_lock_epoch(job_id)

    if job.get('status') in ('failed', 'partial_failure') and job.get('lane') == SyncLane.BACKFILL.value:
        try:
            dead_letter = sync_dead_letters.get_dead_letter(job_id)
        except Exception as error:
            logger.error('event=sync_dead_letter_check outcome=read_failed exception_type=%s', type(error).__name__)
            raise sync_finalization_retrying()
        if dead_letter is None:
            # Every current terminal publisher writes the pending record before
            # Redis turns terminal, so a missing record means the job failed
            # before the ledger shipped and nothing else will ever write it.
            # Record it here (pending only: no confirmed-cohort event, and no
            # reader replays pending rows) instead of 503-looping forever.
            try:
                dead_letter = sync_dead_letters.record_dead_letter_pending(
                    job_id=job_id,
                    uid=uid,
                    conversation_id=job.get('conversation_id'),
                    failure_code=sync_dead_letters.dead_letter_failure_code(job.get('reason_code')),
                )
            except Exception as error:
                logger.error(
                    'event=sync_dead_letter_check outcome=legacy_record_failed exception_type=%s',
                    type(error).__name__,
                )
                raise sync_finalization_retrying()
            logger.warning('event=sync_dead_letter_check outcome=legacy_recorded')
        if (
            dead_letter.get('job_id') != job_id
            or dead_letter.get('uid') != uid
            or dead_letter.get('status') not in ('pending', 'dead_letter')
        ):
            raise sync_finalization_retrying()
        try:
            release_backfill_slot(uid, job_id)
        except Exception as error:
            logger.error(
                'event=sync_stale_finalize outcome=release_slot_failed exception_type=%s',
                type(error).__name__,
            )

    # Build response — include result only when terminal
    resp = {
        'job_id': job['job_id'],
        'status': job['status'],
        'total_segments': job.get('total_segments', 0),
        'processed_segments': job.get('processed_segments', 0),
        'successful_segments': job.get('successful_segments', 0),
        'failed_segments': job.get('failed_segments', 0),
        'completed_at': job.get('completed_at'),
        'lane': job.get('lane', SyncLane.FRESH.value),
        'reason_code': job.get('reason_code'),
        'retry_after': job.get('retry_after'),
        'recording_age_seconds': job.get('recording_age_seconds'),
    }

    if job['status'] in ('completed', 'partial_failure', 'failed'):
        if job.get('result'):
            resp['result'] = job['result']
        if job.get('error'):
            resp['error'] = job['error']

    return with_custody_hold_poll_hint(resp)


# Bounds the account-deletion recheck so a hung marker read cannot outlive the client's request.
RECEIPT_DELETION_CHECK_TIMEOUT_SECONDS = 3


@router.post(
    '/v2/sync-local-files/receipts/wait',
    response_model=SyncReceiptsWaitResponse,
    response_model_exclude_none=True,
    include_in_schema=False,
)
async def wait_for_sync_receipts(
    body: SyncReceiptsWaitRequest, request: Request, uid: str = Depends(auth.get_current_user_uid)
):
    # Experiment receipt_long_poll. For an account it is off for, the path answers as an unknown route does.
    await warm_experiments(uid)
    if not experiment('receipt_long_poll', uid):
        raise HTTPException(status_code=404, detail='Not Found')
    if not await run_blocking(db_executor, admit_sync_job_poll, uid):
        raise HTTPException(
            status_code=429,
            detail='Receipt requests too frequent',
            headers={'Retry-After': str(SYNC_POLL_WINDOW_SECONDS)},
        )
    result = await _wait_for_sync_receipts(body, request, uid)
    if not result['receipts'] and not result['fallback']:
        return result
    # The auth fence ran before a wait of up to ~23s. Deletion can become pending meanwhile, and a
    # completed Redis job carries its raw result with no deletion check of its own. One uncached
    # marker read gates every answer that names a job; an unreadable marker answers no job.
    try:
        blocked = await asyncio.wait_for(
            run_blocking(db_executor, account_deletion_blocks_user_work, uid, fresh=True),
            RECEIPT_DELETION_CHECK_TIMEOUT_SECONDS,
        )
    except Exception as error:
        logger.error('event=sync_receipts_wait outcome=deletion_check_failed exception_type=%s', type(error).__name__)
        raise HTTPException(status_code=503, detail='Receipt waiter unavailable')
    if blocked:
        logger.info('event=sync_receipts_wait outcome=account_pending_deletion')
        return JSONResponse(status_code=503, content={'status': 'account_pending_deletion'})
    return result


async def _wait_for_sync_receipts(body: SyncReceiptsWaitRequest, request: Request, uid: str) -> dict:
    from database.redis_db import get_async_redis_client
    from database.sync_jobs import receipt_channel, receipt_note_key, TERMINAL_STATUSES

    jobs = set(body.job_ids)
    # Experiment receipt_finished_note: job state is read only for a job that a note or a wake
    # says finished. Off, every start, wake and expiry reads every listed job.
    noted = experiment('receipt_finished_note', uid)

    def snapshot(named=None):
        receipts, fallback = [], []
        for job_id in jobs if named is None else named:
            try:
                status = _read_sync_job_status(job_id, uid, None)
            except HTTPException as error:
                if error.status_code not in (403, 404, 503):
                    raise
                fallback.append(job_id)
                continue
            if not isinstance(status, dict) or status.get('reason_code') in (
                'batch_unit_held',
                'batch_artifact_missing',
                'source_alignment_pending',
            ):
                fallback.append(job_id)
            elif status.get('status') in TERMINAL_STATUSES:
                receipts.append(status)
            elif named is not None:
                # Named as finished but not final: the paced status polls own this handle.
                fallback.append(job_id)
        return {'receipts': receipts, 'fallback': fallback}

    channel = await run_blocking(db_executor, receipt_channel, uid)
    redis = await get_async_redis_client()
    async with redis.pubsub() as sub:
        await sub.subscribe(channel)
        # Wait for Redis to acknowledge subscription before reading job state.
        message = await sub.get_message(timeout=3)
        if not message or message['type'] != 'subscribe':
            raise HTTPException(status_code=503, detail='Receipt waiter unavailable')
        if noted:
            # A job that finished before the subscription left a note; a later one publishes a wake.
            listed = sorted(jobs)
            keys = await run_blocking(db_executor, lambda: [receipt_note_key(uid, job_id) for job_id in listed])
            notes = await redis.mget(keys)
            finished = [job_id for job_id, note in zip(listed, notes) if note]
            result = (
                await run_blocking(db_executor, snapshot, finished) if finished else {'receipts': [], 'fallback': []}
            )
        else:
            result = await run_blocking(db_executor, snapshot)
        deadline = time.monotonic() + 20
        while not result['receipts'] and not result['fallback']:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return result if noted else await run_blocking(db_executor, snapshot)
            if await request.is_disconnected():
                return result
            message = await sub.get_message(ignore_subscribe_messages=True, timeout=min(1, remaining))
            if message and message['data'] in jobs:
                result = await run_blocking(db_executor, snapshot, [message['data']] if noted else None)
        return result


async def _maintain_uid_sequencer_lease(
    uid: str, job_id: str, epoch: int, stop: asyncio.Event, owner: asyncio.Task | None
) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=sync_backfill_sequencer.HEARTBEAT_SECONDS)
            return
        except asyncio.TimeoutError:
            pass
        try:
            renewed = await run_blocking(db_executor, sync_backfill_sequencer.renew_job, uid, job_id, epoch)
        except Exception as error:
            logger.error(
                'event=sync_uid_sequencer action=heartbeat outcome=error exception_type=%s', type(error).__name__
            )
            renewed = False
        if not renewed:
            logger.error('event=sync_uid_sequencer action=heartbeat outcome=lease_lost')
            if owner is not None:
                owner.cancel()
            return


@router.post('/v2/sync-backfill-sequencer/sweep', include_in_schema=False)
@read_origin('job:sync_backfill_sequencer')
async def sweep_sync_backfill_sequencer(_retry_count: int = Depends(verify_cloud_tasks_oidc)):
    # Legacy-dark: ``dark`` stops claiming/dispatching only. Enrichment repair and
    # summary-debt repair below keep running until C4 moves them (lead ruling 10-19);
    # the first-week close-out already moved to enrichment-maintenance (SCA-6268).
    if legacy_dark.sequencer_dispatch_allowed():
        outcomes = await run_blocking(db_executor, uid_sequencer.sweep)
    else:
        legacy_dark.record_dark_ack(legacy_dark.LegacyDarkReason.SEQUENCER_DARK)
        outcomes = {'legacy_dark': 1}
    from utils.sync import reprocess

    if reprocess.owns_runtime():
        try:
            repair = await run_blocking(db_executor, reprocess.sweep)
        except Exception as error:
            logger.error('event=sync_reprocess action=sweep outcome=error exception_type=%s', type(error).__name__)
            repair = {'repaired': 0, 'error': 1}
        outcomes['reprocess_repaired'] = repair['repaired']
        outcomes['reprocess_repair_errors'] = repair['error']
        if summary_repair_enabled():
            # Only the scheduled two-minute owner scans conversation debt.
            # Batch pumps replay the outbox without paying a per-pump cursor read.
            try:
                summary = await run_blocking(db_executor, summary_debt_repair.tick)
            except Exception as error:
                logger.error('event=summary_debt_repair outcome=error exception_type=%s', type(error).__name__)
                summary = {'scanned': 0, 'admitted': 0, 'near_expiry_admitted': 0, 'errors': 1, 'expired_seen': 0}
            outcomes['summary_debt_scanned'] = summary['scanned']
            outcomes['summary_debt_admitted'] = summary['admitted']
            outcomes['summary_debt_near_expiry_admitted'] = summary.get('near_expiry_admitted', 0)
            outcomes['summary_debt_errors'] = summary['errors']
            outcomes['summary_debt_expired_seen'] = summary['expired_seen']
    return JSONResponse(status_code=500 if outcomes.get('error') else 200, content={'outcomes': outcomes})


@router.post('/v2/sync-backfill-sequencer/wake', include_in_schema=False)
async def wake_sync_backfill_uid(request: Request, _retry_count: int = Depends(verify_cloud_tasks_oidc)):
    payload = await request.json()
    uid = payload.get('uid') if isinstance(payload, dict) else None
    if not isinstance(uid, str) or not uid:
        return JSONResponse(status_code=400, content={'status': 'invalid_uid'})
    if not legacy_dark.sequencer_dispatch_allowed(uid=uid):
        return legacy_dark.sequencer_dark_response()
    try:
        dispatched = await run_blocking(db_executor, uid_sequencer.kick, uid)
    except Exception as error:
        logger.error(
            'event=sync_uid_sequencer action=wake outcome=error uid_hash=%s exception_type=%s',
            backfill_cutover.uid_hash(uid),
            type(error).__name__,
        )
        return JSONResponse(status_code=500, content={'status': 'retry'})
    return JSONResponse(status_code=200, content={'status': 'dispatched' if dispatched else 'deferred'})


@router.post("/v2/sync-jobs/run", include_in_schema=False)
@sync_snapshot_resolve_job
async def run_sync_job(request: Request, task_retry_count: int = Depends(verify_cloud_tasks_oidc)):
    """Persisted sequencer epochs survive the kill switch; old tasks keep their legacy path."""
    # One absolute budget deadline for the whole request, anchored at the
    # middleware's request-start stamp (the same omi_request_started_monotonic
    # utils.other.list_budget derives read deadlines from; TimeoutMiddleware
    # writes it before call_next, so verify_cloud_tasks_oidc time is charged
    # against this wall — a stalled dependency cannot push the budget past the
    # middleware cap). Callers without the stamp fall back to route entry.
    # The dict rides every path — direct deliveries pass it into the attempt
    # body, whose own budget anchors at the same absolute deadline; sequenced
    # deliveries also use it for the bounded completion drain after the
    # response is produced. Each wrapper closes before the attempt body is
    # awaited: the body brings its own budget anchored at this same deadline,
    # and two timeout contexts armed at the same instant would deliver a
    # second cancellation into the body's post-expiry recovery work.
    middleware_request_start = getattr(getattr(request, 'state', None), 'omi_request_started_monotonic', None)
    budget_anchor = middleware_request_start if isinstance(middleware_request_start, float) else time.monotonic()
    entry_state: dict = {'budget_deadline_monotonic': budget_anchor + SYNC_JOB_HANDLER_BUDGET_SECONDS}
    route_deadline = entry_state['budget_deadline_monotonic']
    try:
        async with asyncio.timeout_at(route_deadline):
            fence_mode = await run_blocking(db_executor, uid_sequencer.production_fence_mode)
    except TimeoutError:
        logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=fence_read')
        return _budget_deferral_fallback('preamble_timeout', 'degraded')
    if fence_mode is SyncLedgerFenceMode.STANDBY:
        return JSONResponse(status_code=503, content={'status': 'cutover_standby'})
    try:
        async with asyncio.timeout_at(route_deadline):
            payload = await request.json()
    except TimeoutError:
        logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=parse')
        return _budget_deferral_fallback('preamble_timeout', 'degraded')
    except Exception:
        return await _run_sync_job_body(request, task_retry_count, entry_state)
    if isinstance(payload, dict) and payload.get('kind') == 'batch_final_pass':
        from routers.enrichment import _task
        from utils.conversations.final_pass_retry import consume as consume_speaker_pass

        task = _task(payload)
        if task is None:
            return JSONResponse(status_code=400, content={'status': 'invalid_speaker_task'})
        return JSONResponse(
            status_code=200, content=await run_blocking(postprocess_executor, consume_speaker_pass, *task)
        )
    if isinstance(payload, dict) and payload.get('kind') == 'sync_reprocess':
        if isinstance(payload.get('uid'), str):
            try:
                async with asyncio.timeout_at(route_deadline):
                    await warm_rollout_cohorts(payload['uid'])
            except TimeoutError:
                logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=cohort_warm')
                return _budget_deferral_fallback('preamble_timeout', 'degraded')
        return await enrichment_response(payload)
    if minimal_redrive.parse_mode(payload) and not minimal_redrive.enabled():
        # Kill switch, before the sequencer lease and any lock, download or paid
        # call: the task, staged audio and ledger claim stay retained.
        logger.warning('event=sync_minimal_redrive outcome=refused reason=disabled')
        return JSONResponse(status_code=409, content={'status': 'minimal_redrive_disabled'})
    epoch = payload.get('sequencer_epoch') if isinstance(payload, dict) else None
    if uid_sequencer.foreign_delivery(payload):
        return JSONResponse(status_code=200, content={'status': 'foreign_stage'})
    if epoch is None:
        # Sequencer off: direct work runs at once, in parallel with the drain of
        # already-sequenced entries, instead of queueing behind them.
        if (
            isinstance(payload, dict)
            and payload.get('lane') == SyncLane.BACKFILL.value
            and uid_sequencer.production_stage()
            and uid_sequencer.enabled()
            and not legacy_dark.sequencer_registration_allowed(uid=payload.get('uid'))
            and isinstance(payload.get('uid'), str)
            and isinstance(payload.get('job_id'), str)
        ):
            # Legacy-dark (draining/dark): an epoch-less backfill delivery can no
            # longer migrate into the sequencer, so it must not start a second
            # transcriber for a uid whose sequencer owner is live (M1 review L10-1).
            try:
                async with asyncio.timeout_at(route_deadline):
                    registered = await run_blocking(
                        db_executor, sync_backfill_sequencer.is_registered, payload['uid'], payload['job_id']
                    )
                    owner = (
                        {}
                        if registered
                        else await run_blocking(db_executor, sync_backfill_sequencer.get_owner, payload['uid'])
                    )
            except TimeoutError:
                logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=dark_owner_probe')
                return _budget_deferral_fallback('preamble_timeout', 'degraded')
            if registered and legacy_dark.sequencer_dispatch_allowed(uid=payload.get('uid')):
                # The draining sweep dispatches this job; acking keeps it the only dispatcher.
                legacy_dark.record_dark_ack(legacy_dark.LegacyDarkReason.SEQUENCER_OWNS_JOB)
                return JSONResponse(status_code=200, content={'status': 'sequenced_legacy_job'})
            active_job_id = owner.get('active_job_id')
            if isinstance(active_job_id, str) and active_job_id and active_job_id != payload['job_id']:
                # Never 503/429 from a task target (contract d): the queue retries
                # until the live owner finishes, the client keeps its audio.
                legacy_dark.record_dark_ack(legacy_dark.LegacyDarkReason.SEQUENCER_OWNER_ACTIVE)
                return JSONResponse(status_code=409, content={'status': 'locked', 'reason': 'sequencer_owner_active'})
        if (
            isinstance(payload, dict)
            and payload.get('lane') == SyncLane.BACKFILL.value
            and uid_sequencer.production_stage()
            and uid_sequencer.enabled()
            and legacy_dark.sequencer_registration_allowed(uid=payload.get('uid'))
            and isinstance(payload.get('uid'), str)
            and isinstance(payload.get('job_id'), str)
        ):
            legacy_job = None
            active_owner: dict = {}
            try:
                async with asyncio.timeout_at(route_deadline):
                    legacy_job = await run_blocking(db_executor, get_sync_job, payload['job_id'])
                    if legacy_job and legacy_job.get('status') == 'processing':
                        active_owner = await run_blocking(
                            db_executor, sync_backfill_sequencer.get_owner, payload['uid']
                        )
            except TimeoutError:
                logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=legacy_probe')
                return _budget_deferral_fallback('preamble_timeout', 'degraded')
            if legacy_job and legacy_job.get('status') == 'processing':
                if active_owner.get('active_job_id'):
                    logger.error(
                        'event=sync_uid_sequencer action=cutover_overlap outcome=direct_and_sequenced '
                        'job_id=%s sequenced_job_id=%s uid_hash=%s',
                        payload['job_id'],
                        active_owner['active_job_id'],
                        backfill_cutover.uid_hash(payload['uid']),
                    )
                else:
                    logger.info(
                        'event=sync_uid_sequencer action=cutover_direct_active outcome=observed '
                        'job_id=%s uid_hash=%s',
                        payload['job_id'],
                        backfill_cutover.uid_hash(payload['uid']),
                    )
            if legacy_job and legacy_job.get('status') == 'queued':
                try:
                    async with asyncio.timeout_at(route_deadline):
                        marked = await run_blocking(
                            db_executor, update_sync_job, payload['job_id'], {'dispatch_mode': 'sequenced'}
                        )
                        if marked is None:
                            return await _run_sync_job_body(request, task_retry_count, entry_state)
                        enqueued_at = payload.get('enqueued_at')
                        age = payload.get('recording_age_seconds')
                        captured_at = (
                            float(enqueued_at) - float(age)
                            if isinstance(enqueued_at, (int, float)) and isinstance(age, (int, float))
                            else None
                        )
                        await run_blocking(
                            db_executor,
                            sync_backfill_sequencer.register_job,
                            payload['uid'],
                            payload['job_id'],
                            payload,
                            captured_at,
                        )
                except TimeoutError:
                    logger.warning(
                        'event=sync_transcription_job outcome=handler_preamble_expired phase=legacy_migration'
                    )
                    return _budget_deferral_fallback('preamble_timeout', 'degraded')
                try:
                    async with asyncio.timeout_at(route_deadline):
                        await run_blocking(db_executor, uid_sequencer.kick, payload['uid'])
                except TimeoutError:
                    # Registration already committed: a 409 would redeliver a
                    # payload that no longer needs the queue.
                    logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=legacy_kick')
                except Exception as error:
                    logger.error(
                        'event=sync_uid_sequencer action=legacy_migration outcome=deferred exception_type=%s',
                        type(error).__name__,
                    )
                logger.info('event=sync_uid_sequencer action=legacy_migration outcome=registered')
                return JSONResponse(status_code=200, content={'status': 'sequenced_legacy_job'})
            if legacy_job and legacy_job.get('status') in ('queued', 'processing'):
                try:
                    async with asyncio.timeout_at(route_deadline):
                        await run_blocking(
                            db_executor, backfill_cutover.refresh_direct_run, payload['uid'], payload['job_id']
                        )
                except TimeoutError:
                    logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=direct_refresh')
                    return _budget_deferral_fallback('preamble_timeout', 'degraded')
                except Exception as error:
                    logger.error(
                        'event=sync_transcription_job outcome=direct_refresh_failed exception_type=%s',
                        type(error).__name__,
                    )
        return await _run_sync_job_body(request, task_retry_count, entry_state)
    uid = payload.get('uid')
    job_id = payload.get('job_id')
    if not isinstance(uid, str) or not isinstance(job_id, str) or not isinstance(epoch, int) or epoch <= 0:
        return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'invalid_sequencer_identity'})
    # One absolute budget deadline for the whole sequenced request (entry_state,
    # captured and enforced at route entry): the fence read, payload parsing,
    # begin_job (including its prior-job snapshot) each run inside a timeout_at
    # against that deadline, so a stall in any of them ends the request through
    # the queue-owned 409 instead of carrying it past the Cloud Tasks dispatch
    # deadline or the middleware cap this change exists to stay under.
    sequenced_attempt_state: dict = entry_state
    try:
        async with asyncio.timeout_at(route_deadline):
            claim = await run_blocking(db_executor, sync_backfill_sequencer.begin_job, uid, job_id, epoch)
    except TimeoutError:
        logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=begin_job')
        return _budget_deferral_fallback('preamble_timeout', 'degraded')
    if claim is None:
        logger.info('event=sync_uid_sequencer action=delivery outcome=stale_epoch')
        return JSONResponse(status_code=200, content={'status': 'stale_sequencer_epoch'})
    stop = asyncio.Event()
    heartbeat = start_background_task(
        _maintain_uid_sequencer_lease(uid, job_id, epoch, stop, asyncio.current_task()),
        name=f'sync:uid-lease:{job_id}',
    )
    try:
        prior_job = claim['job']
        prior_attempt = prior_job.get('attempt', 0) if isinstance(prior_job, dict) else 0
        effective_retry_count = max(task_retry_count, prior_attempt if isinstance(prior_attempt, int) else 0)
        # One state dict carries the post-budget deadline from the deferral
        # into this finally block: the marker clear inside the deferral and
        # this heartbeat drain must share one absolute cleanup deadline
        # (post_budget_deadline + SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS)
        # instead of each spending a fresh margin-sized timeout whose sum
        # reaches the attempt wall before the response is serialized.
        response = await _run_sync_job_body(request, effective_retry_count, sequenced_attempt_state)
    finally:
        stop.set()
        # Setting stop cannot interrupt a renewal already blocked inside its
        # Firestore run_blocking, and this join sits between the attempt's
        # response and its return: without a bound, a stuck renewal holds the
        # request open past every wall the handler budget exists to stay
        # under. wait_for cancels the heartbeat at the bound; the orphaned
        # renewal finishing later only logs lease_lost or renews an epoch the
        # response has already left behind.
        post_budget_deadline = sequenced_attempt_state.get('post_budget_deadline')
        shared_drain_bound = (
            post_budget_deadline + SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS
            if isinstance(post_budget_deadline, float)
            else None
        )
        if shared_drain_bound is not None:
            # One absolute bound for both cleanup waits: the marker clear in
            # the deferral already consumed up to this deadline, so the drain
            # takes only what remains — never a fresh margin-sized timeout on
            # top. The standalone bound stays the ceiling so a large explicit
            # enqueue-timeout override cannot extend the drain past its own
            # contract.
            drain_timeout = min(
                SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS,
                max(0.0, shared_drain_bound - time.monotonic()),
            )
        else:
            drain_timeout = SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS
        try:
            await asyncio.wait_for(heartbeat, drain_timeout)
        except TimeoutError:
            logger.warning('event=sync_uid_sequencer action=heartbeat_drain outcome=cancelled')
    if response.status_code < 300 and not _is_handler_budget_deferral(response):
        # A budget deferral is an ack, not a completion claim: the epoch still
        # owns the job and the delayed replacement (or the sweep's lease-expiry
        # redrive) re-enters it, so the owner must not be finished here — and
        # the nonterminal check below must not turn it into a retry-burning 500.
        # The completion drain is bounded by the same absolute request
        # deadline plus the post-attempt cleanup headroom the heartbeat drain
        # uses: a slow Redis/Firestore call here must not consume the
        # remaining response margin and let the middleware or Cloud Tasks
        # deadline terminate the request before its response is returned.
        # Fencing stays intact — finish_job's transaction re-checks the lease
        # — so an expired bound only skips the release; the next sweep's
        # lease-expiry path releases the owner instead.
        completion_bound = sequenced_attempt_state.get('budget_deadline_monotonic')
        completion_timeout = (
            max(
                0.0,
                (completion_bound + SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS) - time.monotonic(),
            )
            if isinstance(completion_bound, float)
            else SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS
        )
        try:
            async with asyncio.timeout(completion_timeout):
                job = await run_blocking(db_executor, get_sync_job, job_id)
                if job is not None and job.get('status') not in TERMINAL_STATUSES:
                    logger.error('event=sync_uid_sequencer action=delivery outcome=nonterminal_ack')
                    return JSONResponse(status_code=500, content={'status': 'nonterminal_ack'})
                outcome = job.get('status') if job else 'expired'
                released = await run_blocking(
                    db_executor, sync_backfill_sequencer.finish_job, uid, job_id, epoch, outcome
                )
                if released:
                    await run_blocking(db_executor, uid_sequencer.kick, uid)
        except TimeoutError:
            logger.warning('event=sync_uid_sequencer action=delivery outcome=completion_drain_cancelled')
    return response


# The TimeoutMiddleware cap (HTTP_SYNC_JOBS_RUN_TIMEOUT, default 1500s) answers
# 504 without cancelling the pipeline coroutine, so on Starlette's
# BaseHTTPMiddleware the request stays open until the pipeline returns and
# Cloud Run terminates it at the service's maximum request timeout instead.
# The handler must end the attempt itself, below every wall that can end it
# first: the middleware cap, the dispatch deadline every named task carries
# (utils/cloud_tasks.py DISPATCH_DEADLINE_SECONDS — past it the queue retries
# while this handler still runs), and the run lock's TTL (past it a retry can
# reacquire the lock the budget still holds). The budget below therefore
# defaults to the earliest of those walls minus a fixed response margin; an
# explicit env override still wins (the local stacks set 20s under a 30s route
# timeout), but any budget that is not strictly below all three fails at
# startup — that configuration reproduces the exact lingering-request path
# this cap exists to prevent.
SYNC_JOB_RESPONSE_MARGIN_SECONDS = 120.0
SYNC_JOB_ROUTE_TIMEOUT_SECONDS = float(os.environ.get('HTTP_SYNC_JOBS_RUN_TIMEOUT') or 1500)
# Kept below the handler budget for Firestore transaction retries (deadline-
# aware contention budget in database/firestore_transaction_retry.py): retries
# stop while the remaining budget cannot cover the next attempt's reserve, and
# this margin absorbs the one in-flight attempt the helper cannot stop (a
# started chain ends within Firestore's 270 s lifetime), leaving time for
# finalization and the response.
SYNC_TRANSACTION_RETRY_SAFETY_MARGIN_SECONDS = 120.0


def _resolve_sync_job_handler_budget(
    route_timeout_seconds: float,
    override: Optional[str],
    *,
    dispatch_deadline_seconds: float = DISPATCH_DEADLINE_SECONDS,
    run_lock_ttl_seconds: float = RUN_LOCK_TTL_SECONDS,
) -> float:
    attempt_cap_seconds = min(route_timeout_seconds, dispatch_deadline_seconds, run_lock_ttl_seconds)
    budget_seconds = (
        float(override) if override not in (None, '') else (attempt_cap_seconds - SYNC_JOB_RESPONSE_MARGIN_SECONDS)
    )
    if not 0 < budget_seconds < attempt_cap_seconds:
        raise ValueError(
            'SYNC_JOB_HANDLER_BUDGET_SECONDS must be positive and strictly below the '
            'earliest attempt wall — HTTP_SYNC_JOBS_RUN_TIMEOUT, the Cloud Tasks '
            f'dispatch deadline ({dispatch_deadline_seconds!r}s), and the run lock TTL '
            f'({run_lock_ttl_seconds!r}s), i.e. below {attempt_cap_seconds!r}s — '
            f'otherwise the queue retries the attempt while this handler still owns '
            f'it and the lingering-request path returns (got {budget_seconds!r})'
        )
    return budget_seconds


SYNC_JOB_HANDLER_BUDGET_SECONDS = _resolve_sync_job_handler_budget(
    SYNC_JOB_ROUTE_TIMEOUT_SECONDS, os.environ.get('SYNC_JOB_HANDLER_BUDGET_SECONDS')
)

# A budget expiry preserves the run lock for its full TTL (RUN_LOCK_TTL_SECONDS,
# 1800s), which outlives every queue-level Cloud Tasks retry: with the
# five-attempt queue contract (provisioned as --max-attempts=5 by
# .github/actions/sync-backfill-lifecycle/action.yml and mirrored by
# utils/cloud_tasks.py get_sync_tasks_max_attempts) and the queue's
# seconds-to-minutes backoff, a 409 would spend all remaining attempts
# deferring against the held lock and exhaust the task before any delivery could
# reacquire it, leaving the job nonterminal. The expired attempt therefore acks
# and schedules one replacement named task for after the lock is guaranteed gone;
# the 409 stays only as the fallback when no replacement could be scheduled.
SYNC_JOB_BUDGET_REPLACEMENT_DELAY_SECONDS = RUN_LOCK_TTL_SECONDS + 60


def _resolve_sync_job_replacement_enqueue_timeout(
    route_timeout_seconds: float,
    budget_seconds: float,
    *,
    dispatch_deadline_seconds: float = DISPATCH_DEADLINE_SECONDS,
    run_lock_ttl_seconds: float = RUN_LOCK_TTL_SECONDS,
) -> float:
    # The replacement enqueue runs after the budget has expired, so it must fit
    # inside the margin the configured budget actually leaves below the earliest
    # attempt wall — the same minimum of route cap, dispatch deadline, and run
    # lock TTL that caps the budget, with the other half as response headroom —
    # rather than a fixed fraction of the default margin that an explicit
    # override can exceed, or a route cap above the dispatch deadline, which
    # would let post-budget work cross the wall Cloud Tasks ends the attempt at.
    attempt_cap_seconds = min(route_timeout_seconds, dispatch_deadline_seconds, run_lock_ttl_seconds)
    return (attempt_cap_seconds - budget_seconds) / 2


SYNC_JOB_BUDGET_REPLACEMENT_ENQUEUE_TIMEOUT_SECONDS = _resolve_sync_job_replacement_enqueue_timeout(
    SYNC_JOB_ROUTE_TIMEOUT_SECONDS, SYNC_JOB_HANDLER_BUDGET_SECONDS
)
# Cleanup that must still run after the attempt's deadline-bearing work has
# ended — clearing the deferral marker when the replacement enqueue failed,
# draining the sequencer heartbeat before its response is returned — gets half
# of the response headroom (the enqueue deadline above already spent the first
# half of the margin), so this work cannot hold the response to the
# middleware/dispatch wall the budget exists to stay under.
SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS = SYNC_JOB_BUDGET_REPLACEMENT_ENQUEUE_TIMEOUT_SECONDS / 2
SYNC_JOB_HANDLER_BUDGET_DEFERRED_STATUS = 'deferred_handler_budget'
# Each replacement is a fresh named task whose queue-level retry count starts
# at zero, so the chain carries its own count: once a job has spent the queue's
# attempt contract in whole-budget attempts, no further replacement is
# scheduled and the task ends through the queue instead of chaining until the
# staged audio expires.
SYNC_JOB_BUDGET_DEFERRALS_PAYLOAD_KEY = 'budget_deferrals'


def _is_handler_budget_deferral(response: JSONResponse) -> bool:
    try:
        return json.loads(response.body).get('status') == SYNC_JOB_HANDLER_BUDGET_DEFERRED_STATUS
    except Exception:
        return False


def _budget_deferral_fallback(reason: str, outcome: str) -> JSONResponse:
    """The 409 keeps the queue — not this handler — owning the retry; record the
    switch so the deferred-recovery path cannot fail dark."""
    record_fallback(
        component='sync_dispatch',
        from_mode='budget_replacement',
        to_mode='queue_retry',
        reason=reason,
        outcome=outcome,
    )
    return JSONResponse(status_code=409, content={'status': 'locked'})


def _is_uncertain_enqueue_error(error: BaseException) -> bool:
    """Whether a failed replacement enqueue leaves the task's existence unknown.

    A Cloud Tasks transport/deadline failure cannot prove the named task was
    not created: the create request may have been received and executed before
    the error surfaced. Those outcomes must keep the deferred marker guarding
    the poll window instead of clearing it as a proven non-creation.
    """
    if isinstance(error, (TimeoutError, ConnectionError)):
        return True
    return isinstance(
        error,
        (
            google_api_exceptions.ServiceUnavailable,
            google_api_exceptions.DeadlineExceeded,
            google_api_exceptions.GatewayTimeout,
            google_api_exceptions.InternalServerError,
        ),
    )


async def _clear_deferral_marker_after_failed_replacement(
    marker_write: Optional[asyncio.Future], job_id: str, post_budget_deadline: float
) -> None:
    """Clear a deferral marker whose replacement chain failed, ordered safely.

    The marker suppresses stale detection until the instant the replacement
    would have run; with no replacement scheduled that window is an
    unnecessary nonterminal stall outlasting the preserved lock, so clear it
    before handing the retry back to the queue. Best-effort and bounded by
    the remaining headroom on the one shared post-attempt cleanup deadline —
    a lost clear only keeps today's stall.

    The clear is ordered behind the marker write: an expiry cancels only the
    await, so the write's CAS can still be mid-flight in db_executor, and a
    clear that completed first would be overwritten by the late-applied
    marker — recreating the exact stall this clear exists to remove. A write
    that still has not settled by the cleanup deadline skips the clear: a
    racy clear buys nothing the surviving marker does not already cost.

    A marker write that already settled with an error is included: the EVAL
    can have applied on the server while the client lost the response, so a
    live ``deferred_until`` can survive a "failed" write with no replacement
    enqueued behind it.
    """
    if marker_write is not None and not marker_write.done():
        try:
            async with asyncio.timeout_at(post_budget_deadline + SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS):
                await asyncio.shield(marker_write)
        except Exception:
            # The write's own late failure also settles it — the clear below
            # is then ordered and safe to run. Only a write still running
            # past the cleanup deadline forces the skip.
            if not marker_write.done():
                _consume_detached_outcome(marker_write)
                logger.warning('event=sync_transcription_job outcome=handler_budget_deferral_marker_drain_failed')
                return
    try:
        async with asyncio.timeout_at(post_budget_deadline + SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS):
            cleared = await run_blocking(db_executor, update_sync_job, job_id, {'deferred_until': None})
        if cleared is None:
            raise RuntimeError('deferred marker clear did not apply')
    except Exception:
        # A surviving marker keeps stale recovery suppressed long after the
        # queue-owned retries exhaust — a materially worse state than the
        # clean re-arm the primary fallback reason implies, so it gets its
        # own bounded record rather than hiding behind a warning log.
        logger.warning('event=sync_transcription_job outcome=handler_budget_deferral_marker_clear_failed')
        record_fallback(
            component='sync_dispatch',
            from_mode='budget_replacement',
            to_mode='queue_retry',
            reason='marker_clear_failed',
            outcome='degraded',
        )


async def _defer_sync_job_after_handler_budget_expiry(
    request: Request,
    attempt_state: Optional[dict] = None,
    *,
    terminal_cleanup: bool = False,
    deadline: Optional[float] = None,
) -> JSONResponse:
    """Ack a budget-expired attempt against a replacement scheduled past the
    preserved run lock's TTL. Queue-level retries cannot outlive that lock, so
    spending them now would exhaust the task on lock-held 409s; when no
    replacement can be scheduled, the 409 fallback keeps the queue — not this
    handler — owning the retry.

    ``terminal_cleanup=True`` is the terminal-job variant used after a strict
    lock release could not be confirmed: the job is already terminal, so the
    deferred-marker write is both unnecessary (no stale status poll can
    terminalize a terminal job) and structurally impossible
    (``update_sync_job`` refuses to mutate terminal states), and the
    replacement's redelivery hits the terminal branch's retry-only cleanup
    either way — the deferral schedules that one replacement directly. The
    attempt-cap guard is bypassed exactly at its boundary for this variant:
    the cap bounds whole-budget re-runs, while this replacement only
    redelivers the terminal branch's cleanup.

    ``deadline`` optionally carries an existing absolute post-budget
    deadline (the terminal recovery's), so replacement creation and the
    cleanup drains it feeds through ``attempt_state`` share one wall instead
    of stacking fresh allowances against the route cap."""
    if not is_cloud_tasks_dispatch_enabled():
        return _budget_deferral_fallback('dispatch_disabled', 'degraded')
    try:
        payload = dict(await request.json())
        job_id = payload['job_id']
        uid = payload['uid']
        deferrals = payload.get(SYNC_JOB_BUDGET_DEFERRALS_PAYLOAD_KEY, 0)
        if isinstance(deferrals, bool) or not isinstance(deferrals, int) or deferrals < 0:
            raise ValueError('budget deferral count must be a non-negative integer')
    except Exception as error:
        logger.warning(
            'event=sync_transcription_job outcome=handler_budget_replacement_failed exception_type=%s',
            type(error).__name__,
        )
        return _budget_deferral_fallback('malformed', 'degraded')
    if deferrals + 1 >= get_sync_tasks_max_attempts() and not terminal_cleanup:
        # Original delivery plus replacements have used the whole attempt
        # contract. Ending here through the queue leaves the lock preserved for
        # any live leaf; once it expires, the stale self-heal on the status
        # poll finalizes the job through the owned finalizer. The
        # terminal-cleanup variant is exempt exactly at this boundary: its
        # replacement never re-runs a whole budget — it redelivers the
        # terminal branch's retry-only cleanup — and without it a direct
        # backfill job's unconfirmed-release 409s would spend the cap with no
        # cleanup retry ever landing and the per-UID slot held to its TTL
        # (direct deliveries have no sequencer sweep to fail the job later).
        logger.error(
            'event=sync_transcription_job outcome=handler_budget_deferrals_exhausted deferrals=%d',
            deferrals,
        )
        return _budget_deferral_fallback('deferrals_exhausted', 'exhausted')
    # One absolute deadline for all post-budget work — the sequencer
    # owner-count write, run-lock acquire drain, marker, and replacement
    # enqueue: each block getting its own margin-sized timeout would sum to
    # the whole route margin, letting the middleware 504 fire before the
    # deferral response is returned. The same deadline object is carried into
    # the post-attempt cleanup waits (marker drain and clear, heartbeat drain)
    # through attempt_state, so a slow enqueue cannot buy each cleanup wait a
    # fresh margin-sized timeout either.
    post_budget_deadline = (
        deadline if deadline is not None else time.monotonic() + SYNC_JOB_BUDGET_REPLACEMENT_ENQUEUE_TIMEOUT_SECONDS
    )
    if attempt_state is not None:
        attempt_state['post_budget_deadline'] = post_budget_deadline
    if payload.get('sequencer_epoch') is not None:
        # Sequenced deliveries only, and REQUIRED BEFORE anything schedules a
        # replacement: the sweep's lease-expiry redrive re-dispatches the
        # owner's original payload, which carries no chain count — the
        # owner-side copy is the only bound on that path. The replacement is
        # scheduled past the lease (RUN_LOCK_TTL + 60s), so a redrive can
        # always arrive before it; without the count persisted first, that
        # redrive restarts the chain at zero and invalidates the
        # already-scheduled epoch. A write that fails or cannot settle inside
        # the shared deadline therefore aborts the deferral BEFORE the marker
        # or enqueue exists — the queue-owned 409 keeps the task, and no
        # unbounded whole-budget sequence can be restored behind a lost
        # count. Only an owner that has moved on (completed/released, or a
        # newer epoch) makes the write inert: nothing left can redrive this
        # job from the owner, so the deferral may proceed.
        owner_count_write = asyncio.ensure_future(
            run_blocking(
                db_executor,
                sync_backfill_sequencer.note_budget_deferral,
                uid,
                job_id,
                int(payload['sequencer_epoch']),
                deferrals + 1,
            )
        )
        try:
            async with asyncio.timeout_at(post_budget_deadline):
                owner_count_written = await asyncio.shield(owner_count_write)
        except Exception as error:
            logger.warning(
                'event=sync_transcription_job outcome=handler_budget_owner_deferral_write_failed exception_type=%s',
                type(error).__name__,
            )
            # The timeout cancels only the await: the Firestore transaction
            # can still be running in db_executor and commit later. An
            # abandoned leaf that lands records active_budget_deferrals with
            # no marker or replacement behind it — the sequencer sweep then
            # reads the count plus absent marker as an exhausted chain and
            # terminally fails the job a whole attempt short. Drain the
            # retained write within the cleanup allowance: a settled True
            # rescues the deferral (the count the sweep will see is exactly
            # the one this chain carries), a settled False/exception is the
            # plain failure below, and a write that cannot settle skips the
            # rescue and keeps the queue-owned 409 — with the leaf's possible
            # late commit fenced by the sweep's own lease-expiry recheck of
            # the owner it would read.
            rescued: Optional[bool] = None
            try:
                async with asyncio.timeout_at(post_budget_deadline + SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS):
                    rescued = await asyncio.shield(owner_count_write)
            except Exception:
                _consume_detached_outcome(owner_count_write)
                logger.warning('event=sync_transcription_job outcome=handler_budget_owner_deferral_drain_failed')
            if rescued is None:
                return _budget_deferral_fallback('owner_write_failed', 'degraded')
            # A settled False is the inert owner (moved on, nothing written)
            # — the same proceed-outcome as the settled path; only a write
            # that cannot settle at all keeps the queue-owned 409.
            owner_count_written = rescued
            # The drain consumed the original enqueue window, so the rescued
            # deferral's remaining work (acquire drain, marker, replacement
            # enqueue) runs against the drain's absolute wall — the one
            # cleanup allowance past the original deadline that the wrapper's
            # heartbeat drain also bounds itself by — instead of the
            # already-expired deadline, whose instant expiry would turn every
            # rescue into a marker_timeout/enqueue_failed 409 and leave the
            # late commit the drain just rescued with no replacement behind
            # it. attempt_state carries the extended wall so the wrapper's
            # post-response drains share it instead of stacking a fresh
            # allowance on top.
            post_budget_deadline += SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS
            if attempt_state is not None:
                attempt_state['post_budget_deadline'] = post_budget_deadline
            logger.info('event=sync_transcription_job outcome=handler_budget_owner_deferral_late_commit_rescued')
        if owner_count_written is False:
            logger.info('event=sync_transcription_job outcome=handler_budget_owner_deferral_inert')
    # The expiry that reached here may have cancelled only the await of the run
    # lock acquire: its executor leaf can still land the TTL'd SET minutes
    # later, so a schedule computed from now can come due while that lock is
    # held and spend the replacement's whole short-backoff attempt contract on
    # 409s. The replacement is therefore anchored to a confirmed acquisition —
    # the drained acquire's completion upper-bounds the instant Redis started
    # the TTL — and an acquire that cannot be settled inside the shared
    # deadline leaves that start unbounded: no schedule is provably past the
    # lock, so the deferral refuses to guess and keeps the queue-owned 409.
    acquire = attempt_state.get('run_lock_acquire') if attempt_state is not None else None
    acquired_at: Optional[float] = None
    if acquire is not None:
        try:
            async with asyncio.timeout_at(post_budget_deadline):
                await asyncio.shield(acquire)
            acquired_at = time.time()
        except Exception as error:
            logger.warning(
                'event=sync_transcription_job outcome=handler_budget_deferral_acquire_unsettleable exception_type=%s',
                type(error).__name__,
            )
            _consume_detached_outcome(acquire)
            return _budget_deferral_fallback('acquire_unsettled', 'degraded')
    schedule_at = int(
        (acquired_at if acquired_at is not None else time.time()) + SYNC_JOB_BUDGET_REPLACEMENT_DELAY_SECONDS
    )
    payload[SYNC_JOB_BUDGET_DEFERRALS_PAYLOAD_KEY] = deferrals + 1
    enqueue_started = False
    marker_write: Optional[asyncio.Future] = None
    if terminal_cleanup:
        # The terminal-job variant skips the marker entirely: the write's
        # stale-poll protection is moot on a job whose status poll is already
        # answered, and update_sync_job's terminal-state refusal would turn
        # this deferral into a permanent marker_failed 409 loop — spending
        # every short-backoff queue retry against the surviving lock with no
        # scheduled replacement behind them.
        logger.info(
            'event=sync_transcription_job outcome=handler_budget_terminal_cleanup_replacement_deferred '
            'job_status=terminal deferrals=%d',
            deferrals + 1,
        )
        try:
            async with asyncio.timeout_at(post_budget_deadline):
                await run_blocking(db_executor, enqueue_sync_job_budget_replacement, payload, schedule_at)
        except Exception as error:
            uncertain_enqueue = _is_uncertain_enqueue_error(error)
            logger.warning(
                'event=sync_transcription_job outcome=handler_budget_terminal_cleanup_replacement_failed '
                'exception_type=%s uncertain=%s',
                type(error).__name__,
                int(uncertain_enqueue),
            )
            if uncertain_enqueue:
                return _budget_deferral_fallback('enqueue_uncertain', 'degraded')
            return _budget_deferral_fallback('enqueue_failed', 'degraded')
        logger.info(
            'event=sync_transcription_job outcome=handler_budget_deferred replacement_at=%d deferrals=%d',
            schedule_at,
            deferrals + 1,
        )
        return JSONResponse(status_code=200, content={'status': SYNC_JOB_HANDLER_BUDGET_DEFERRED_STATUS})
    try:
        async with asyncio.timeout_at(post_budget_deadline):
            # Marker first, and required: the preserved run lock expires before
            # the replacement is due, so without the marker a status poll in
            # that unlocked gap can terminally fail the job before its
            # continuation runs. A failed marker write therefore falls back to
            # the queue-owned 409 rather than acking against an unprotected
            # poll window.
            # A budget-deferred job's protection must outlast the replacement's
            # scheduled time: the backfill lane is concurrency-capped, so a
            # replacement can sit queued well past its schedule_at before a
            # worker picks it up. The stale poller's own congestion allowance
            # (QUEUED_DISPATCH_STALE_SECONDS) is exactly the horizon to reuse —
            # the marker expires only after the job would already be
            # dispatch-lost by normal queued-staleness had it never deferred.
            # The write runs as a retained, shielded task: the deadline expiry
            # cancels only the await below while the CAS keeps running in
            # db_executor, and the retained task is what the cleanup path
            # drains before any clear — a late-applied marker can then never
            # land after the clear that exists to remove it.
            marker_write = asyncio.ensure_future(
                run_blocking(
                    db_executor,
                    update_sync_job,
                    job_id,
                    {'deferred_until': schedule_at + QUEUED_DISPATCH_STALE_SECONDS},
                )
            )
            try:
                # update_sync_job's failure sentinel on a non-None check: a
                # missing/nonmutable job or a CAS that lost every retry. The
                # marker is not on the job, so the deferral must not continue
                # as if it were. The EVAL can still have applied server-side
                # while the client lost the response, so the fallback below
                # performs the same ordered drain-and-clear as the timeout
                # class instead of returning while a live marker survives.
                if await asyncio.shield(marker_write) is None:
                    raise RuntimeError('deferred marker write did not apply')
            except Exception as error:
                logger.warning(
                    'event=sync_transcription_job outcome=handler_budget_deferral_marker_failed exception_type=%s',
                    type(error).__name__,
                )
                await _clear_deferral_marker_after_failed_replacement(marker_write, job_id, post_budget_deadline)
                return _budget_deferral_fallback('marker_failed', 'degraded')
            # Flagged before the enqueue call, not after: a deadline expiry
            # while the marker write itself is still awaiting must be
            # classified as a marker failure (the enqueue never ran and no
            # replacement can exist), not as an uncertain enqueue whose
            # marker-retention semantics assume a possibly-created task.
            enqueue_started = True
            await run_blocking(db_executor, enqueue_sync_job_budget_replacement, payload, schedule_at)
    except Exception as error:
        uncertain_enqueue = enqueue_started and _is_uncertain_enqueue_error(error)
        logger.warning(
            'event=sync_transcription_job outcome=handler_budget_replacement_failed ' 'exception_type=%s uncertain=%s',
            type(error).__name__,
            int(uncertain_enqueue),
        )
        if uncertain_enqueue:
            # An exception here is not proof of non-creation: a transport or
            # deadline failure may have left the named task alive, and the
            # marker's whole purpose is to guard the poll window until a
            # scheduled continuation runs. Clearing it would let a status poll
            # terminally stale-finalize the job in the gap before a replacement
            # that may still arrive, so the marker stays and the fallback keeps
            # queue-owned retries against it.
            return _budget_deferral_fallback('enqueue_uncertain', 'degraded')
        if not enqueue_started:
            # The deadline expired before the enqueue call began — most
            # plausibly while the marker write itself was still awaiting its
            # Redis executor call. No replacement can exist, so this is the
            # marker-failure class: the marker clear below removes any
            # late-applied marker (with no replacement it is the exact
            # nonterminal stall that clear exists to prevent), and the
            # recorded reason distinguishes it from a failed create call.
            fallback_reason = 'marker_timeout'
        else:
            fallback_reason = 'enqueue_failed'
        await _clear_deferral_marker_after_failed_replacement(marker_write, job_id, post_budget_deadline)
        return _budget_deferral_fallback(fallback_reason, 'degraded')
    logger.info(
        'event=sync_transcription_job outcome=handler_budget_deferred replacement_at=%d deferrals=%d',
        schedule_at,
        deferrals + 1,
    )
    return JSONResponse(status_code=200, content={'status': SYNC_JOB_HANDLER_BUDGET_DEFERRED_STATUS})


async def _release_expired_attempt_run_lock(
    attempt_state: dict, *, deadline: Optional[float] = None, strict: bool = False
) -> bool:
    """Release an expired run lock after terminalization or a read-only preamble.

    A terminal Redis transition is the pipeline's proven result: the
    redelivery's terminal branch only retries exact-job cleanup and never
    re-transcribes, so the preserved lock no longer protects anything this
    attempt owns. Best-effort — a failed release keeps the lock until its TTL
    and the redelivery defers against it, exactly the lease-loss path. The
    optional deadline bounds the release to the remaining response headroom;
    expiry skips it, again leaving the lock to its TTL.

    Cohort warming has no in-flight pipeline/storage mutation. A confirmed
    release also lets that preamble timeout retain its queue-owned 409.

    ``strict=True`` demands confirmed release before a queue retry: terminal
    cleanup returns 500 and cohort-read expiry returns 409. If the lock stays
    held until TTL, short-backoff retries burn the whole attempt contract
    without reaching work or cleanup; a direct backfill slot can then stick
    until its own TTL. Unconfirmed releases keep the preserved-lock deferral,
    which acks and schedules one replacement past the lock's TTL.
    """
    job_id = attempt_state.get('job_id')
    lock_token = attempt_state.get('lock_token')
    if not isinstance(job_id, str) or not isinstance(lock_token, str) or not lock_token:
        return False
    release = release_job_run_lock_strict if strict else release_job_run_lock
    try:
        if deadline is None:
            return bool(await run_blocking(db_executor, release, job_id, lock_token))
        async with asyncio.timeout_at(deadline):
            return bool(await run_blocking(db_executor, release, job_id, lock_token))
    except Exception as error:
        logger.warning(
            'event=sync_transcription_job outcome=terminal_expiry_lock_release_failed exception_type=%s',
            type(error).__name__,
        )
        return False


async def _run_sync_job_body(request: Request, task_retry_count: int, attempt_state: Optional[dict] = None):
    """Run one Cloud Tasks attempt inside the in-request budget.

    The budget anchors here, at handler entry, so payload parsing, lock
    admission, staged-file downloads, and the pipeline share one deadline
    instead of the pipeline budget starting only after pre-pipeline I/O. On
    expiry the attempt is cancelled exactly like a lost lease: the run lock
    and staged audio stay held, so a replacement attempt can never overlap an
    executor leaf that cancellation cannot stop. Because that lock outlives
    every queue-level retry, the attempt acks and schedules one delayed
    replacement instead of returning a 409 that would burn the task's retry
    budget against the preserved lock. An expiry before lock admission owns
    nothing — no lock to outlive, no leaf to overlap — and keeps the
    queue-owned 409 retry instead of that replacement delay. (Post-attempt
    sequencer cleanup in the caller stays outside the budget on purpose: once
    an attempt has produced its response, expiring there must not rewrite it.)
    """
    # Set by _run_sync_job_attempt immediately before it first reaches the run
    # lock: only then does an expiry have a preserved lock whose TTL the
    # replacement delay must outlive. A caller-provided state dict (the
    # sequenced wrapper) also receives the shared post-budget deadline so its
    # post-attempt cleanup waits cannot each spend a fresh margin.
    state = attempt_state if attempt_state is not None else {}
    # The sequenced wrapper performs fence/begin/prior-read I/O before this
    # point; a deadline captured there anchors the budget to route entry so
    # that preamble time is charged against the same single wall. Direct
    # deliveries pass no anchor and get a fresh full budget.
    anchored_deadline = state.get('budget_deadline_monotonic')
    remaining = (
        max(0.0, anchored_deadline - time.monotonic())
        if isinstance(anchored_deadline, float)
        else SYNC_JOB_HANDLER_BUDGET_SECONDS
    )
    budget = asyncio.timeout(remaining)
    # Firestore transaction retries under this attempt stop with the request
    # budget's remaining time minus a margin for post-transaction pipeline
    # work (finalization, response): run_blocking copies the scoped deadline
    # into every executor leaf, so the retry budget can never outlive the
    # attempt wall even though a cancelled blocking leaf cannot be interrupted.
    retry_deadline = (
        anchored_deadline
        if isinstance(anchored_deadline, float)
        else time.monotonic() + SYNC_JOB_HANDLER_BUDGET_SECONDS
    ) - SYNC_TRANSACTION_RETRY_SAFETY_MARGIN_SECONDS
    try:
        with transaction_retry_deadline_scope(retry_deadline):
            async with budget:
                return await _run_sync_job_attempt(request, task_retry_count, state)
    except TimeoutError:
        if state.pop('cohort_warm_pending', False):
            # Warming moved behind the no-op checks, but a read timeout must
            # still return the original 409 before any paid work. Release
            # only our confirmed token; uncertainty keeps the existing
            # preserved-lock continuation, never retries against a held lock.
            logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=cohort_warm')
            cleanup_started = time.monotonic()
            release_deadline = cleanup_started + SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS
            continuation_deadline = cleanup_started + SYNC_JOB_BUDGET_REPLACEMENT_ENQUEUE_TIMEOUT_SECONDS
            state['post_budget_deadline'] = release_deadline
            if await _release_expired_attempt_run_lock(state, deadline=release_deadline, strict=True):
                return _budget_deferral_fallback('preamble_timeout', 'degraded')
            return await _defer_sync_job_after_handler_budget_expiry(request, state, deadline=continuation_deadline)
        if not budget.expired():
            raise
        if not state.get('run_lock_reached'):
            logger.warning('event=sync_transcription_job outcome=handler_budget_expired lock=none')
            return _budget_deferral_fallback('pre_lock_expiry', 'degraded')
        # A pipeline that already published a terminal result can be cancelled
        # while its staged-blob/backfill-slot cleanup is still awaiting. The
        # deferral cannot write its marker (update_sync_job rejects terminal
        # jobs), so its 409 would burn the queue's retries against the
        # preserved lock and hold the per-UID backfill slot until slot TTL.
        # The established terminal_cleanup_retry 500 redelivers into the
        # terminal branch, which retries only the exact-job cleanup and never
        # re-transcribes, with the run lock released now that no leaf of this
        # attempt owns it.
        job_id = state.get('job_id')
        if isinstance(job_id, str):
            # Bounded by the same post-budget deadline contract as the
            # deferral's marker/enqueue work: this Redis read and the lock
            # release below run after the budget expired, so without a bound a
            # backlogged db_executor or a stalling Redis could consume the
            # whole response margin and let the middleware or the Cloud Tasks
            # dispatch deadline terminate the request first — recreating the
            # lingering-attempt behavior this budget exists to prevent.
            # Expiry falls back conservatively: skip the recovery and defer,
            # exactly as when the read fails.
            recovery_deadline = time.monotonic() + SYNC_JOB_POST_ATTEMPT_CLEANUP_TIMEOUT_SECONDS
            try:
                async with asyncio.timeout_at(recovery_deadline):
                    expired_job = await run_blocking(db_executor, get_sync_job, job_id)
            except Exception as error:
                logger.warning(
                    'event=sync_transcription_job outcome=handler_budget_expired_terminal_read_failed '
                    'exception_type=%s',
                    type(error).__name__,
                )
                expired_job = None
            if expired_job is not None and expired_job.get('status') in TERMINAL_STATUSES:
                logger.error(
                    'event=sync_transcription_job status=terminal_cleanup_retry job_status=%s '
                    'outcome=handler_budget_expired',
                    expired_job.get('status'),
                )
                # The 500 below hands the queue a retry-only obligation (the
                # redelivery's terminal branch never re-transcribes), so the
                # release behind it must be confirmed: an unconfirmed release
                # leaves the lock held to its TTL while every short-backoff
                # retry deflects off it as a 409 — the task exhausts without
                # one cleanup retry landing, and a direct backfill job's
                # per-UID slot then sticks for its ~2-day TTL. An
                # unconfirmable release keeps the preserved-lock contract
                # instead: ack and schedule one replacement past the lock's
                # TTL, exactly like a nonterminal budget expiry.
                if not await _release_expired_attempt_run_lock(state, deadline=recovery_deadline, strict=True):
                    logger.warning(
                        'event=sync_transcription_job outcome=terminal_cleanup_retry_release_unconfirmed '
                        'job_status=%s',
                        expired_job.get('status'),
                    )
                    # The deferral inherits this recovery's absolute deadline
                    # (not a fresh enqueue allowance) so replacement creation
                    # and the heartbeat drain it feeds stay inside the one
                    # post-budget wall the route margin was sized for.
                    return await _defer_sync_job_after_handler_budget_expiry(
                        request, state, terminal_cleanup=True, deadline=recovery_deadline
                    )
                return JSONResponse(
                    status_code=500,
                    content={'status': 'terminal_cleanup_retry', 'job_status': expired_job.get('status')},
                )
        logger.warning('event=sync_transcription_job outcome=handler_budget_expired lock=preserved')
        return await _defer_sync_job_after_handler_budget_expiry(request, state)


@sync_attempt
@with_batch_privacy_attempt
async def _run_sync_job_attempt(request: Request, task_retry_count: int, attempt_state: dict):
    """Cloud Tasks handler: runs one sync job inside the request.

    Auth is the Cloud Tasks OIDC token (verify_cloud_tasks_oidc), not Firebase.
    Response semantics drive the queue: 2xx consumes the task, 409 while the
    run-lock is held retries later, 500 retries with backoff.

    Idempotency: a per-job Redis run-lock serializes concurrent deliveries;
    terminal jobs are acked without re-running; segments completed by a prior
    attempt are skipped via the processed-segment ledger inside the pipeline.
    """
    runtime_fence_mode = await run_blocking(db_executor, get_sync_ledger_fence_mode)
    if runtime_fence_mode is SyncLedgerFenceMode.STANDBY:
        # Do not parse/download/acquire while the one-time cutover has paused
        # Cloud Tasks. A non-2xx response retains the task and staged audio.
        return JSONResponse(status_code=503, content={'status': 'cutover_standby'})

    release_lock = True
    try:
        payload = await request.json()
        job_id = payload['job_id']
        uid = payload['uid']
        if await run_blocking(db_executor, account_deletion_blocks_user_work, uid):
            # Keep the original task and staged capture available for restore or
            # the final wipe. Acknowledging here would permanently drop it.
            return JSONResponse(status_code=503, content={'status': 'account_pending_deletion'})
        blob_paths = list(payload['raw_blob_paths'])
        source = ConversationSource(payload.get('source') or 'omi')
        should_lock = bool(payload.get('should_lock', False))
        conversation_id = payload.get('conversation_id')
        recording_session_id = payload.get('recording_session_id')
        if isinstance(recording_session_id, str):
            recording_session_id = recording_session_id.strip() or None
        else:
            recording_session_id = None
        audio_start_seconds = payload.get('audio_start_seconds')
        audio_end_seconds = payload.get('audio_end_seconds')
        if not isinstance(audio_start_seconds, (int, float)) or isinstance(audio_start_seconds, bool):
            audio_start_seconds = None
        if not isinstance(audio_end_seconds, (int, float)) or isinstance(audio_end_seconds, bool):
            audio_end_seconds = None
        geolocation = geolocation_from_private_header(
            json.dumps(payload.get('geolocation')) if payload.get('geolocation') else None
        )
        client_device_id = payload.get('client_device_id')
        client_platform = payload.get('client_platform')
        raw_capture_paths = payload.get('raw_capture_paths') or []
        if (
            not isinstance(raw_capture_paths, list)
            or len(raw_capture_paths) > 20
            or any(
                not isinstance(path, str) or not path.startswith((f'raw-sync/{uid}/', f'raw-mobile-batch/{uid}/'))
                for path in raw_capture_paths
            )
        ):
            raise HTTPException(status_code=400, detail='Invalid raw capture linkage')
        capture_claims = payload.get('capture_evidence_claims')
        if not isinstance(capture_claims, dict) or len(capture_claims) > 20:
            capture_claims = {}
        sync_lane = payload.get('lane') if payload.get('lane') in ('fresh', 'backfill') else SyncLane.FRESH.value
        set_sync_metrics_lane(sync_lane)
        content_id = payload.get('content_id') if isinstance(payload.get('content_id'), str) else None
        payload_uses_fence = payload.get('ledger_fence_mode') == SyncLedgerFenceMode.ACTIVE.value
        redrive_mode = minimal_redrive.parse_mode(payload)
        enqueued_at = payload.get('enqueued_at')
        if not isinstance(client_device_id, str):
            client_device_id = None
        if not isinstance(client_platform, str):
            client_platform = None
        if isinstance(enqueued_at, (int, float)):
            try:
                OMI_SYNC_QUEUE_WAIT_SECONDS.labels(lane=sync_lane).observe(max(0.0, time.time() - enqueued_at))
            except Exception:
                pass
    except Exception as e:
        # A malformed payload will not fix itself on retry — consume it.
        logger.error(f'sync job handler: invalid payload, dropping task: {e}')
        return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'invalid_payload'})

    # The persisted job mode, not ambient configuration after admission,
    # selects the protocol. A payload mode covers the expired-job recovery
    # path where the Redis document is already gone.
    initial_job = await run_blocking(db_executor, get_sync_job, job_id)
    ledger_fence_active = (
        await run_blocking(db_executor, sync_job_uses_ledger_fence, initial_job) if initial_job else payload_uses_fence
    )
    if ledger_fence_active and runtime_fence_mode is not SyncLedgerFenceMode.ACTIVE:
        return JSONResponse(status_code=503, content={'status': 'fence_mode_mismatch'})

    # Fail-closed lock: Redis errors propagate → 500 → Cloud Tasks retries later.
    # Marked before the acquire is issued, not after it returns: an expiry that
    # lands mid-acquire can still leave the lock held inside the executor, so it
    # must take the preserved-lock deferral rather than the pre-lock branch.
    attempt_state['run_lock_reached'] = True
    # The expiry handler needs the identity of the lock it may have to release
    # (terminal-during-cleanup recovery) — recorded before the acquire for the
    # same mid-acquire-expiry reason.
    attempt_state['job_id'] = job_id
    acquire_task_lock = try_acquire_sync_job_run_lock if ledger_fence_active else try_acquire_job_run_lock
    # Flagged before the acquisition call, not after: a cancellation landing
    # mid-acquire can still leave the Redis lock held, so the expiry handler
    # must already treat this attempt as lock-owning (conservative deferral).
    attempt_state['run_lock_reached'] = True
    # The acquire itself runs as a retained, shielded task: a budget expiry
    # cancels only the await — the executor leaf can still land the TTL'd SET
    # afterwards — so the pending task is left on attempt_state for the
    # deferral to drain and anchor the replacement's schedule to the confirmed
    # acquisition. A settle here (token or empty) leaves nothing to drain, and
    # the entry is removed before the attempt continues.
    acquire = asyncio.ensure_future(run_blocking(db_executor, acquire_task_lock, job_id))
    attempt_state['run_lock_acquire'] = acquire
    lock_token = await asyncio.shield(acquire)
    attempt_state.pop('run_lock_acquire', None)
    attempt_state['lock_token'] = lock_token
    if not lock_token:
        logger.warning(f'sync job {job_id}: run-lock held by another attempt, deferring')
        return JSONResponse(status_code=409, content={'status': 'locked'})

    try:
        job = await run_blocking(db_executor, get_sync_job, job_id)
        if job:
            ledger_fence_active = await run_blocking(db_executor, sync_job_uses_ledger_fence, job)
            if ledger_fence_active and runtime_fence_mode is not SyncLedgerFenceMode.ACTIVE:
                return JSONResponse(status_code=503, content={'status': 'fence_mode_mismatch'})
        if not job and redrive_policy.enabled():
            custody = await run_blocking(db_executor, sync_redrive.preserve_missing_job, uid, job_id, payload)
            # ACK only after durable custody. Neither branch deletes staged
            # bytes or releases a partial ledger claim to blind provider retry.
            return JSONResponse(status_code=200, content={'status': custody})
        if not job:
            # Job TTL (24h) expired before dispatch — staged blobs are gone or
            # about to be (1-day lifecycle); the app re-uploads on 404.
            logger.warning(f'sync job {job_id}: job expired before dispatch, dropping task')
            await delete_staged_blobs_async(blob_paths)
            if sync_lane == SyncLane.BACKFILL.value:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
            if content_id and ledger_fence_active:
                # The Redis job is gone and this handler holds its fresh
                # compare-delete token. Releasing only the matching old claim
                # restores the WAL's 404 -> re-upload recovery path.
                await run_blocking(db_executor, release_sync_content_claim_after_job_retired, uid, content_id, job_id)
            elif content_id:
                await run_blocking(db_executor, release_sync_content_claim, uid, content_id, job_id)
            if ledger_fence_active:
                await run_blocking(db_executor, delete_sync_job_run_lock_epoch, job_id)
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'job_expired'})

        if job['status'] in TERMINAL_STATUSES:
            # Duplicate delivery, stale-detector-failed job, or a prior attempt
            # that finished. Never re-run terminal jobs — the app may already be
            # re-uploading these files as a new job.
            terminal_backfill_failure = job.get('lane') == SyncLane.BACKFILL.value and job['status'] in (
                'failed',
                'partial_failure',
            )
            if terminal_backfill_failure:
                await run_blocking(
                    db_executor,
                    sync_dead_letters.ensure_dead_letter_confirmed,
                    job_id,
                    uid=job.get('uid'),
                    conversation_id=job.get('conversation_id'),
                    failure_code=job.get('reason_code') or 'unknown',
                )
            else:
                await delete_staged_blobs_async(blob_paths, uid=uid, content_id=content_id, job_id=job_id)
            if job.get('lane') == SyncLane.BACKFILL.value:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
            if content_id and job['status'] in ('failed', 'partial_failure'):
                release_claim = (
                    release_sync_content_claim_after_job_retired if ledger_fence_active else release_sync_content_claim
                )
                await run_blocking(
                    db_executor, release_claim, uid, content_id, job_id, **terminal_repeat_failure_kwargs(job)
                )
            if ledger_fence_active:
                await run_blocking(db_executor, delete_sync_job_run_lock_epoch, job_id)
            return JSONResponse(status_code=200, content={'status': 'acked', 'job_status': job['status']})

        converged = None
        if ledger_fence_active:
            converged = await run_blocking(
                db_executor,
                bind_or_converge_sync_ledger_completion,
                job_id=job_id,
                uid=uid,
                content_id=content_id,
                run_lock_token=lock_token,
            )
        elif redrive_policy.legacy_convergence_enabled():
            converged = await run_blocking(
                db_executor,
                sync_redrive.converge_legacy_completion,
                job_id=job_id,
                uid=uid,
                content_id=content_id,
                run_lock_token=lock_token,
            )
        if converged is not None:
            await delete_staged_blobs_async(blob_paths, uid=uid, content_id=content_id, job_id=job_id)
            if sync_lane == SyncLane.BACKFILL.value:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
            return JSONResponse(status_code=200, content={'status': 'done', 'reconciled': True})

        # Membership is only needed for actual work. Epoch, migration, lock,
        # expired-job, terminal and reconciled deliveries keep their existing
        # acknowledgement/cleanup paths without a cohort-store round trip.
        attempt_state['cohort_warm_pending'] = True
        try:
            await warm_rollout_cohorts(uid)
        except TimeoutError:
            # Let the wrapper confirm release before it returns the 409.
            release_lock = False
            raise
        attempt_state.pop('cohort_warm_pending', None)

        if await run_blocking(db_executor, should_skip_background_account_mutation, uid):
            await _finalize_sync_job_failure(
                job_id=job_id,
                uid=uid,
                content_id=content_id,
                error_code='account_cutover',
                outcome=TranscriptionOutcome.UPSTREAM_ERROR,
                provider='unknown',
                model='unknown',
                lane=sync_lane,
                run_lock_token=lock_token if ledger_fence_active else None,
            )
            await delete_staged_blobs_async(blob_paths)
            if sync_lane == SyncLane.BACKFILL.value:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
            if content_id:
                release_claim = (
                    release_sync_content_claim_after_job_retired if ledger_fence_active else release_sync_content_claim
                )
                await run_blocking(db_executor, release_claim, uid, content_id, job_id)
            logger.info('event=sync_transcription_job outcome=skipped reason=account_cutover lane=%s', sync_lane)
            return JSONResponse(status_code=200, content={'status': 'skipped', 'reason': 'account_cutover'})

        sequencer_epoch = payload.get('sequencer_epoch')
        if (
            sync_lane == SyncLane.BACKFILL.value
            and isinstance(sequencer_epoch, int)
            and sequencer_epoch > 0
            and preparation_width() > 1
        ):
            # Pure future downloads share this instance with a possible next
            # task. They hold no Cloud Tasks slot, job lock, ledger claim, or
            start_background_task(
                run_blocking(storage_executor, warm_owner, uid, job_id, sequencer_epoch),
                name='sync:owner-prefetch',
            )
        if sync_lane == SyncLane.BACKFILL.value:
            staged = await run_blocking(storage_executor, download_staged_files, blob_paths, bounded_backfill=True)
        else:
            staged = await run_blocking(storage_executor, download_staged_files, blob_paths)
        if not staged:
            # Blobs deleted by the bucket's 1-day lifecycle (deep queue backlog).
            await _finalize_sync_job_failure(
                job_id=job_id,
                uid=uid,
                content_id=content_id,
                error_code='sync_staged_audio_expired',
                outcome=TranscriptionOutcome.UPSTREAM_ERROR,
                provider='unknown',
                model='unknown',
                lane=sync_lane,
                run_lock_token=lock_token if ledger_fence_active else None,
            )
            await delete_staged_blobs_async(blob_paths)
            if sync_lane == SyncLane.BACKFILL.value:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'staged_audio_expired'})

        job_dir = f'syncing/{uid}/{job_id}'
        try:
            # One memo per locked task attempt, in the pipeline's async context.
            # run_blocking copies this context into each executor leaf; scope exit
            # closes inherited memo references even if a cancelled leaf outlives us.
            # The in-request budget (see _run_sync_job_body) wraps this whole
            # attempt; on expiry the coordinator is cancelled like a lease loss
            # and the wrapper preserves the run lock for the redelivery.
            with historical_scan_memo_scope(uid), people_scan_attempt():
                await run_full_pipeline_background_async(
                    job_id,
                    uid,
                    blob_paths,
                    source,
                    should_lock,
                    job_dir,
                    conversation_id,
                    geolocation=geolocation,
                    task_mode=True,
                    client_device_id=client_device_id,
                    client_platform=client_platform,
                    sync_lane=sync_lane,
                    content_id=content_id,
                    run_lock_token=lock_token if ledger_fence_active else None,
                    content_run_bound=ledger_fence_active,
                    ledger_fence_active=ledger_fence_active,
                    **({'raw_capture_paths': raw_capture_paths} if raw_capture_paths else {}),
                    **({'capture_evidence_claims': capture_claims} if capture_claims else {}),
                    recording_session_id=recording_session_id,
                    audio_start_seconds=audio_start_seconds,
                    audio_end_seconds=audio_end_seconds,
                    capture_received_at=payload.get('capture_received_at'),
                    **({'redrive_mode': redrive_mode} if redrive_mode else {}),
                )
        except BackfillStoragePressure:
            raise
        except (SyncConversationPersistenceFenced, SyncAssignmentSuperseded):
            # Both mean another generation or the user owns this conversation.
            # Acknowledge the delivery terminally: retrying cannot change it.
            latest_job = await run_blocking(db_executor, get_sync_job, job_id) or job
            await finalize_sync_job_superseded(
                job_id=job_id,
                run_lock_token=lock_token if ledger_fence_active else None,
                lane=sync_lane,
                provider=latest_job.get('stt_provider') or 'unknown',
                model=latest_job.get('stt_model') or 'unknown',
            )
            if sync_lane == SyncLane.BACKFILL.value:
                await run_blocking(db_executor, release_backfill_slot, uid, job_id)
            if content_id:
                release_claim = (
                    release_sync_content_claim_after_job_retired if ledger_fence_active else release_sync_content_claim
                )
                await run_blocking(db_executor, release_claim, uid, content_id, job_id)
            await delete_staged_blobs_async(blob_paths)
            logger.info('event=sync_transcription_job outcome=superseded lane=%s', sync_lane)
            return JSONResponse(status_code=200, content={'status': 'superseded'})
        except SyncJobRunLeaseLost as error:
            latest_job = await run_blocking(db_executor, get_sync_job, job_id)
            if latest_job and latest_job.get('status') in TERMINAL_STATUSES:
                logger.error(
                    'event=sync_transcription_job status=terminal_cleanup_retry job_status=%s exception_type=%s',
                    latest_job.get('status'),
                    type(error).__name__,
                )
                return JSONResponse(
                    status_code=500,
                    content={'status': 'terminal_cleanup_retry', 'job_status': latest_job.get('status')},
                )
            release_lock = False
            logger.warning('event=sync_transcription_job outcome=lease_lost retry_material=preserved')
            return JSONResponse(status_code=409, content={'status': 'locked'})
        except Exception as e:
            max_attempts = get_sync_tasks_max_attempts()
            latest_job = await run_blocking(db_executor, get_sync_job, job_id) or job
            if latest_job.get('status') in TERMINAL_STATUSES:
                # A terminal Redis transition can succeed before a subsequent
                # durable-claim release/cleanup fails. Never turn that proven
                # result back into a queued retry or a second failure. A 500
                # is deliberate: Cloud Tasks redelivers into the terminal
                # branch, which retries only exact-job cleanup and never
                # downloads or transcribes the audio again.
                logger.error(
                    'event=sync_transcription_job status=terminal_cleanup_retry job_status=%s exception_type=%s',
                    latest_job.get('status'),
                    type(e).__name__,
                )
                return JSONResponse(
                    status_code=500,
                    content={'status': 'terminal_cleanup_retry', 'job_status': latest_job.get('status')},
                )
            if ledger_fence_active and task_retry_count >= max_attempts - 1:
                # A pipeline leaf can durably complete the content ledger and
                # then fail before it publishes the matching Redis terminal
                # result. This must win even on the task's final delivery:
                # there may be no later Cloud Tasks retry to converge it.
                try:
                    converged = await run_blocking(
                        db_executor,
                        bind_or_converge_sync_ledger_completion,
                        job_id=job_id,
                        uid=uid,
                        content_id=content_id,
                        run_lock_token=lock_token,
                    )
                except SyncJobRunLeaseLost:
                    release_lock = False
                    logger.warning('event=sync_transcription_job outcome=lease_lost retry_material=preserved')
                    return JSONResponse(status_code=409, content={'status': 'locked'})
                if converged is not None:
                    logger.info('event=sync_transcription_job outcome=reconciled_after_pipeline_exception')
                    await delete_staged_blobs_async(blob_paths, uid=uid, content_id=content_id, job_id=job_id)
                    if sync_lane == SyncLane.BACKFILL.value:
                        await run_blocking(db_executor, release_backfill_slot, uid, job_id)
                    return JSONResponse(status_code=200, content={'status': 'done', 'reconciled': True})
            failure = sync_failure_from_exception(e, provider=latest_job.get('stt_provider'))
            sync_model = latest_job.get('stt_model')
            if not failure.retryable or task_retry_count >= max_attempts - 1:
                logger.error(
                    'event=sync_transcription_job outcome=%s status=failed_final lane=%s '
                    'attempt=%d exception_type=%s',
                    failure.outcome.value,
                    sync_lane,
                    task_retry_count + 1,
                    type(e).__name__,
                )
                await _finalize_sync_job_failure(
                    job_id=job_id,
                    uid=uid,
                    content_id=content_id,
                    error_code=failure.error_code,
                    outcome=failure.outcome,
                    provider=failure.provider,
                    model=sync_model,
                    lane=sync_lane,
                    run_lock_token=lock_token if ledger_fence_active else None,
                    **stamped_failure_kwargs(e),  # internal cause, not upstream_error
                )
                await delete_staged_blobs_async(blob_paths)
                if sync_lane == SyncLane.BACKFILL.value:
                    await run_blocking(db_executor, release_backfill_slot, uid, job_id)
                return JSONResponse(status_code=200, content={'status': 'failed_final'})
            # Reset to 'queued' so the stale detector cannot terminally fail the
            # job while the Cloud Tasks retry backoff elapses. Blobs are kept.
            logger.warning(
                'event=sync_transcription_job outcome=%s status=retrying lane=%s ' 'attempt=%d exception_type=%s',
                failure.outcome.value,
                sync_lane,
                task_retry_count + 1,
                type(e).__name__,
            )
            if ledger_fence_active:
                retry_mutation = await run_blocking(
                    db_executor,
                    fenced_mark_job_queued_for_retry,
                    job_id,
                    lock_token,
                    task_retry_count + 1,
                    failure.error_code,
                )
                if not retry_mutation.applied:
                    latest_job = await run_blocking(db_executor, get_sync_job, job_id) or job
                    if latest_job.get('status') in TERMINAL_STATUSES:
                        logger.error(
                            'event=sync_transcription_job status=terminal_cleanup_retry job_status=%s '
                            'exception_type=%s',
                            latest_job.get('status'),
                            type(e).__name__,
                        )
                        return JSONResponse(
                            status_code=500,
                            content={'status': 'terminal_cleanup_retry', 'job_status': latest_job.get('status')},
                        )
                    release_lock = False
                    logger.warning('event=sync_transcription_job outcome=lease_lost stage=retry_reset')
                    return JSONResponse(status_code=409, content={'status': 'locked'})
            else:
                retried = await run_blocking(
                    db_executor,
                    mark_job_queued_for_retry,
                    job_id,
                    task_retry_count + 1,
                    failure.error_code,
                )
                if retried is None:
                    logger.warning('event=sync_transcription_job outcome=retry_reset_missing_job')
                    return JSONResponse(status_code=500, content={'status': 'retry'})
            return JSONResponse(status_code=500, content={'status': 'retry'})

        # A terminal failure is not proof that staging has a surviving copy.
        # Cleanup verifies the completed ledger's byte-bound archive receipt.
        await delete_staged_blobs_async(blob_paths, uid=uid, content_id=content_id, job_id=job_id)
        if sync_lane == SyncLane.BACKFILL.value:
            await run_blocking(db_executor, release_backfill_slot, uid, job_id)
        return JSONResponse(status_code=200, content={'status': 'done'})
    except (BackfillInputLimitExceeded, BackfillStoragePressure) as error:
        # Defer capacity pressure without a terminal invalid-input result. Reset
        # processing so the stale detector cannot fail it during task backoff.
        if ledger_fence_active:
            mutation = await run_blocking(
                db_executor,
                fenced_mark_job_queued_for_retry,
                job_id,
                lock_token,
                task_retry_count + 1,
                'sync_resource_limit',
            )
            queued = mutation.applied
        else:
            queued = await run_blocking(
                db_executor, mark_job_queued_for_retry, job_id, task_retry_count + 1, 'sync_resource_limit'
            )
        if not queued:
            release_lock = False
            return JSONResponse(status_code=409, content={'status': 'locked'})
        # 409, not 503: a fast 503 reads as target overload and slows the whole
        # queue, and over-limit legacy input fails identically on every attempt.
        logger.warning(
            'event=sync_transcription_job outcome=deferred reason=%s',
            'backfill_input_limit' if isinstance(error, BackfillInputLimitExceeded) else 'backfill_storage_pressure',
        )
        return JSONResponse(status_code=409, content={'status': 'locked'})
    except SyncJobRunLeaseLost as error:
        latest_job = await run_blocking(db_executor, get_sync_job, job_id)
        if latest_job and latest_job.get('status') in TERMINAL_STATUSES:
            # ``INVALID_STATE`` can race with a terminal transition after a
            # worker's last check. Preserve the terminal result and retry only
            # its exact-job cleanup on the next delivery.
            logger.error(
                'event=sync_transcription_job status=terminal_cleanup_retry job_status=%s exception_type=%s',
                latest_job.get('status'),
                type(error).__name__,
            )
            return JSONResponse(
                status_code=500,
                content={'status': 'terminal_cleanup_retry', 'job_status': latest_job.get('status')},
            )
        release_lock = False
        logger.warning('event=sync_transcription_job outcome=lease_lost retry_material=preserved')
        return JSONResponse(status_code=409, content={'status': 'locked'})
    except asyncio.CancelledError:
        # A Cloud Run/Tasks timeout may cancel this coordinator while an
        # executor leaf is still mutating state. Preserve the token until TTL
        # so a retry cannot run concurrently with that leaf.
        release_lock = False
        logger.warning('event=sync_transcription_job outcome=cancelled lock=preserved')
        raise
    finally:
        if release_lock:
            await run_blocking(db_executor, release_job_run_lock, job_id, lock_token)


# A destructive operation (explicit memory deletion, retention cleanup) owns the
# account gate for seconds to a few minutes. Queue retries land inside that
# window, use up every attempt, and leave the file marked merge_failed, so
# playback is never built. A deferred, delayed copy waits the gate out instead,
# without a 5xx or a spent attempt. Delays run 60, 120, 240, 480, 900, 900 s,
# about 45 min in total.
AUDIO_MERGE_DESTRUCTIVE_DEFERRALS_MAX = 6
# Late source metadata or bytes get the same delay schedule, with a separate budget.
AUDIO_MERGE_PIECE_READINESS_DEFERRALS_MAX = 6


async def _refuse_changed_playback_source(payload: dict, *, fingerprint: str | None = None):
    """A replaced source cannot be repaired by retrying its old immutable key."""
    from database.legal_holds import DestructiveOperationInProgress

    try:
        if fingerprint is None:
            await run_blocking(
                storage_executor,
                mark_playback_unavailable,
                payload['uid'],
                payload['conversation_id'],
                payload['audio_file_id'],
                'source_changed',
            )
        else:
            await run_blocking(
                storage_executor,
                mark_conversation_playback_unavailable,
                payload['uid'],
                payload['conversation_id'],
                fingerprint,
                'source_changed',
            )
    except DestructiveOperationInProgress:
        deferred = await _defer_merge_for_destructive_operation(payload)
        if deferred is not None:
            return deferred
        return JSONResponse(status_code=503, content={'status': 'retry'})
    PLAYBACK_WRITES.labels('skipped').inc()
    logger.warning(
        'audio_merge: refused reason=source_manifest_changed kind=%s',
        'file' if fingerprint is None else 'conversation',
    )
    return JSONResponse(status_code=200, content={'status': 'unavailable', 'reason': 'source_manifest_changed'})


async def _defer_merge_for_destructive_operation(payload: dict):
    """Return a 200 'deferred' response after re-enqueueing, or None to keep the
    caller's existing retry and final-attempt handling (deferrals exhausted, or
    the re-enqueue itself failed)."""
    deferrals = int(payload.get('destructive_deferrals') or 0)
    if deferrals >= AUDIO_MERGE_DESTRUCTIVE_DEFERRALS_MAX:
        return None
    return await _defer_audio_merge(
        {**payload, 'destructive_deferrals': deferrals + 1}, deferrals, 'destructive_operation'
    )


async def _defer_audio_merge(payload: dict, deferrals: int, reason: str) -> JSONResponse | None:
    delay = min(60 * 2**deferrals, 900)
    try:
        await run_blocking(db_executor, enqueue_audio_merge_job_deferred, payload, delay)
    except Exception as e:
        logger.warning('audio_merge: deferral enqueue failed reason=%s exception_type=%s', reason, type(e).__name__)
        return None
    logger.info('audio_merge: deferred reason=%s deferral=%s delay_s=%s', reason, deferrals + 1, delay)
    return JSONResponse(status_code=200, content={'status': 'deferred', 'reason': reason})


# response_model omitted: include_in_schema=False Cloud Tasks handler; JSONResponse status
# codes (200/409/500) drive the queue protocol, not a typed client-facing body.
@router.post("/v2/audio-merge-jobs/run", include_in_schema=False)
async def run_audio_merge_job(request: Request, task_retry_count: int = Depends(verify_audio_merge_cloud_tasks_oidc)):
    try:
        response = await _handle_audio_merge_job(request, task_retry_count)
    except Exception:
        await _record_demand_playback_outcome(request, None)
        raise
    await _record_demand_playback_outcome(request, response)
    return response


async def _record_demand_playback_outcome(request: Request, response) -> None:
    try:
        payload = await request.json()
    except Exception:
        return
    record_demand_playback_outcome(payload, None if response is None else response.body)


async def _handle_audio_merge_job(request: Request, task_retry_count: int):
    from database.legal_holds import (
        DestructiveOperationInProgress,
    )  # deferred: sync.py imported with database stubbed in test isolation

    """Cloud Tasks handler: build one playback MP3 artifact inside the request.

    Response semantics drive the queue: 2xx consumes the task, 409 while the
    run-lock is held retries later, 500 retries with backoff. Idempotency:
    named tasks dedupe enqueues, the run-lock serializes duplicate deliveries,
    and an existing artifact is acked without rebuilding.
    """
    try:
        payload = await request.json()
        schema_version = payload.get('schema_version')
        if schema_version != 2:
            uid = payload['uid']
            conversation_id = payload['conversation_id']
            audio_file_id = payload['audio_file_id']
            timestamps = list(payload['timestamps'])
    except Exception as e:
        logger.error(f'audio_merge handler: invalid payload, dropping task: {e}')
        return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'invalid_payload'})

    task_uid = payload.get('uid')
    if isinstance(task_uid, str) and await run_blocking(db_executor, account_deletion_blocks_user_work, task_uid):
        # Cloud Tasks retains the task; a restore can resume processing.
        return JSONResponse(status_code=503, content={'status': 'account_pending_deletion'})

    # The v2 conversation-merge dispatch runs OUTSIDE the payload-parse guard so its
    # transient GCS/Firestore failures (during the doc read, artifact upload, or doc
    # stamp) propagate to FastAPI (500 -> Cloud Tasks retry) instead of being masked
    # as 'invalid_payload' and acked 200. A masked ack permanently loses the playback
    # artifact: the named task's tombstone makes the /urls re-enqueue a no-op, so the
    # artifact is never rebuilt until audio_files change. _run_conversation_merge_job
    # validates its own payload and returns 200-dropped for genuinely malformed input.
    if playback_on_demand() and not payload.get('on_demand'):
        # ACK burns this eager name. Persist an opaque recovery namespace first;
        # open/play readers reuse their already loaded row to escape that name
        # after rollback. Update-only: no read, transcript write or resurrection.
        try:
            await run_blocking(
                db_executor,
                conversations_db.mark_playback_deferred,
                payload['uid'],
                payload['conversation_id'],
                _uuid.uuid4().hex,
            )
        except Exception as e:
            logger.warning('audio_merge: playback deferral stamp failed exception_type=%s', type(e).__name__)
            return JSONResponse(status_code=503, content={'status': 'retry'})
        PLAYBACK_BUILDS.labels('conversation' if schema_version == 2 else 'file', 'deferred').inc()
        return JSONResponse(status_code=200, content={'status': 'deferred_until_playback'})
    if schema_version == 2:
        return await _run_conversation_merge_job(payload, task_retry_count)

    lock_key = f'audio:{conversation_id}:{audio_file_id}'
    lock_token = await run_blocking(db_executor, try_acquire_job_run_lock, lock_key)
    if not lock_token:
        return JSONResponse(status_code=409, content={'status': 'locked'})

    try:
        if await run_blocking(db_executor, should_skip_background_account_mutation, uid):
            return JSONResponse(status_code=200, content={'status': 'skipped', 'reason': 'account_cutover'})

        conversation = await run_blocking(db_executor, conversations_db.get_conversation, uid, conversation_id)
        if not conversation or conversation.get('deleted', False):
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'deleted_conversation'})

        if conversation.get('audio_files') and not any(
            af.get('id') == audio_file_id for af in conversation['audio_files']
        ):
            PLAYBACK_WRITES.labels('skipped').inc()
            return JSONResponse(status_code=200, content={'status': 'superseded'})

        existing = await run_blocking(
            storage_executor, get_playback_artifact_signed_url, uid, conversation_id, audio_file_id
        )
        if existing:
            PLAYBACK_WRITES.labels('cache_hit').inc()
            return JSONResponse(status_code=200, content={'status': 'exists'})

        try:
            with PLAYBACK_BUILD_SECONDS.labels('file').time() if playback_on_demand() else nullcontext():
                mp3_data = await run_blocking(
                    sync_executor,
                    sync_playback.build_playback_artifact,
                    uid,
                    conversation_id,
                    timestamps,
                    **(
                        {'source_fingerprint': payload.get('source_fingerprint')}
                        if payload.get('source_fingerprint')
                        else {}
                    ),
                )
        except PlaybackSourceChanged:
            return await _refuse_changed_playback_source(payload)
        except FileNotFoundError:
            logger.warning(f'audio_merge: chunks missing conv={conversation_id} file={audio_file_id}, dropping')
            # Persist the verdict or /urls reports pending forever and clients
            # poll to exhaustion (named-task tombstones block re-enqueues too)
            try:
                await run_blocking(
                    storage_executor, mark_playback_unavailable, uid, conversation_id, audio_file_id, 'chunks_missing'
                )
            except DestructiveOperationInProgress:
                logger.info(
                    f'audio_merge: unavailable marker deferred reason=destructive_operation '
                    f'conv={conversation_id} file={audio_file_id}'
                )
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'chunks_missing'})
        except Exception as e:
            if isinstance(e, DestructiveOperationInProgress):
                deferred = await _defer_merge_for_destructive_operation(payload)
                if deferred is not None:
                    return deferred
            max_attempts = get_sync_tasks_max_attempts()
            if task_retry_count >= max_attempts - 1:
                logger.error(f'audio_merge_failed_final conv={conversation_id} file={audio_file_id}: {e}')
                # Same pending-forever trap as chunks_missing: a consumed task
                # leaves a tombstone that blocks re-enqueue. Mark unavailable so
                # clients stop polling; the 30-day lifecycle grants a retry.
                try:
                    await run_blocking(
                        storage_executor,
                        mark_playback_unavailable,
                        uid,
                        conversation_id,
                        audio_file_id,
                        'merge_failed',
                    )
                except DestructiveOperationInProgress:
                    logger.info(
                        f'audio_merge: unavailable marker deferred reason=destructive_operation '
                        f'conv={conversation_id} file={audio_file_id}'
                    )
                return JSONResponse(status_code=200, content={'status': 'failed_final'})
            logger.warning(
                f'audio_merge: attempt {task_retry_count + 1} failed conv={conversation_id} '
                f'file={audio_file_id}, will retry: {e}'
            )
            return JSONResponse(status_code=500, content={'status': 'retry'})

        if not mp3_data:
            logger.warning(f'audio_merge: no audio data conv={conversation_id} file={audio_file_id}, dropping')
            try:
                await run_blocking(
                    storage_executor, mark_playback_unavailable, uid, conversation_id, audio_file_id, 'empty_audio'
                )
            except DestructiveOperationInProgress:
                logger.info(
                    f'audio_merge: unavailable marker deferred reason=destructive_operation '
                    f'conv={conversation_id} file={audio_file_id}'
                )
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'empty_audio'})

        try:
            await run_blocking(
                storage_executor, upload_playback_artifact, uid, conversation_id, audio_file_id, mp3_data
            )
        except Exception as e:
            if isinstance(e, DestructiveOperationInProgress):
                deferred = await _defer_merge_for_destructive_operation(payload)
                if deferred is not None:
                    return deferred
            # The upload fence raises DestructiveOperationInProgress while a
            # destructive operation owns the account. Leaving it unhandled
            # reports that frame to Error Reporting. The unavailable marker is
            # the same fenced GCS write, so the final attempt must catch a
            # second fence and still return failed_final.
            max_attempts = get_sync_tasks_max_attempts()
            if task_retry_count >= max_attempts - 1:
                logger.error(f'audio_merge_failed_final conv={conversation_id} file={audio_file_id}: {e}')
                try:
                    await run_blocking(
                        storage_executor,
                        mark_playback_unavailable,
                        uid,
                        conversation_id,
                        audio_file_id,
                        'merge_failed',
                    )
                except DestructiveOperationInProgress:
                    logger.info(
                        f'audio_merge: unavailable marker deferred reason=destructive_operation '
                        f'conv={conversation_id} file={audio_file_id}'
                    )
                return JSONResponse(status_code=200, content={'status': 'failed_final'})
            logger.warning(
                f'audio_merge: attempt {task_retry_count + 1} failed conv={conversation_id} '
                f'file={audio_file_id}, will retry: {e}'
            )
            return JSONResponse(status_code=500, content={'status': 'retry'})
        if playback_on_demand():
            record_playback_ready(payload, 'file')
        logger.debug(f'audio_merge: built artifact conv={conversation_id} file={audio_file_id} size={len(mp3_data)}')
        return JSONResponse(status_code=200, content={'status': 'done'})
    finally:
        await run_blocking(db_executor, release_job_run_lock, lock_key, lock_token)


async def _run_conversation_merge_job(payload: dict, task_retry_count: int):
    """Build and stamp the v2 conversation-level artifact from the current snapshot.

    Upload precedes the stamp so a stamped fingerprint always implies a servable
    blob. A stale task is superseded unless it is a readiness continuation for
    the same v3 playback windows.
    """
    from database.legal_holds import DestructiveOperationInProgress
    from utils.conversations.v3.audio import V3PieceNotReady, playback_piece_scope, playback_snapshot

    try:
        uid = payload['uid']
        conversation_id = payload['conversation_id']
        payload_fingerprint = payload.get('fingerprint')
        demand = payload.get('on_demand') is True
        readiness_scope = payload.get('piece_readiness_scope')
    except Exception as e:
        logger.error(f'audio_merge handler: invalid v2 payload, dropping task: {e}')
        return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'invalid_payload'})

    lock_key = f'audio:{conversation_id}:conversation'
    lock_token = await run_blocking(db_executor, try_acquire_job_run_lock, lock_key)
    if not lock_token:
        if not readiness_scope and await run_blocking(db_executor, playback_build.superseded_while_locked, payload):
            return JSONResponse(status_code=200, content={'status': 'superseded'})
        return JSONResponse(status_code=409, content={'status': 'locked'})

    try:
        if await run_blocking(db_executor, should_skip_background_account_mutation, uid):
            return JSONResponse(status_code=200, content={'status': 'skipped', 'reason': 'account_cutover'})

        conversation = await run_blocking(db_executor, conversations_db.get_conversation, uid, conversation_id)
        if not conversation or conversation.get('deleted', False):
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'deleted_conversation'})
        if not conversation.get('audio_files'):
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'no_audio_files'})
        audio_files = conversation['audio_files']
        if conversation.get('recording_pieces') is not None:
            conversation = await run_blocking(db_executor, playback_snapshot, uid, conversation)
        fingerprint = sync_playback.conversation_merge_fingerprint(conversation, demand=demand)
        if readiness_scope:
            # Source metadata can arrive during the wait and change the artifact
            # fingerprint. Only follow it while the requested windows still match.
            superseded = (
                conversation.get('recording_pieces') is None or playback_piece_scope(conversation) != readiness_scope
            )
        else:
            superseded = bool(payload_fingerprint and payload_fingerprint != fingerprint)
        if superseded:
            PLAYBACK_WRITES.labels('skipped').inc()
            return JSONResponse(status_code=200, content={'status': 'superseded'})

        artifact_fingerprint = (
            conversation['_v3_playback_fingerprint']
            if conversation.get('recording_pieces') is not None
            else compute_audio_files_fingerprint(
                audio_files,
                origin=conversation.get('started_at') or conversation.get('created_at'),
                source_identity=True,
            )
        )
        stamp = conversation.get('conversation_audio') or {}
        if stamp.get('audio_files_fingerprint') in (fingerprint, artifact_fingerprint) and (
            not conversation.get('conversation_audio_artifact_fingerprint')
            or conversation['conversation_audio_artifact_fingerprint'] == artifact_fingerprint
        ):
            existing = await run_blocking(
                storage_executor,
                get_conversation_playback_signed_url,
                uid,
                conversation_id,
                **(
                    {'fingerprint': conversation.get('conversation_audio_artifact_fingerprint') or fingerprint}
                    if demand or conversation.get('conversation_audio_artifact_fingerprint')
                    else {}
                ),
            )
            if existing:
                PLAYBACK_WRITES.labels('cache_hit').inc()
                return JSONResponse(status_code=200, content={'status': 'exists'})

        started_at_ts = persisted_started_seconds(conversation.get('started_at') or conversation.get('created_at'))
        if started_at_ts is None:
            # No stored origin: anchor the wall clock on each part's own basis
            # (normalized playback start when persisted, else raw chunk keys)
            # so skewed parts keep non-negative, truthful offsets.
            part_bases = [
                (
                    af['playback_start']
                    if isinstance(af.get('playback_start'), (int, float))
                    else (min(af['chunk_timestamps']) if af.get('chunk_timestamps') else None)
                )
                for af in audio_files
                if isinstance(af, dict)
            ]
            started_at_ts = min((base for base in part_bases if base is not None), default=0.0)

        try:
            with PLAYBACK_BUILD_SECONDS.labels('conversation').time() if demand else nullcontext():
                mp3_size, spans = await run_blocking(
                    sync_executor,
                    playback_build.ensure_conversation_artifact,
                    uid,
                    conversation_id,
                    audio_files,
                    started_at_ts,
                    artifact_fingerprint,
                    strict_sources=demand,
                    **({'conversation': conversation} if conversation.get('recording_pieces') is not None else {}),
                )
        except PlaybackSourceChanged:
            return await _refuse_changed_playback_source(payload, fingerprint=fingerprint)
        except V3PieceNotReady:
            deferrals = int(payload.get('piece_readiness_deferrals') or 0)
            if deferrals < AUDIO_MERGE_PIECE_READINESS_DEFERRALS_MAX:
                deferred = await _defer_audio_merge(
                    {
                        **payload,
                        'fingerprint': payload_fingerprint or fingerprint,
                        'piece_readiness_scope': readiness_scope or playback_piece_scope(conversation),
                        'piece_readiness_deferrals': deferrals + 1,
                    },
                    deferrals,
                    'v3_piece_not_ready',
                )
                if deferred is not None:
                    return deferred
                # The original task retains custody until Cloud Tasks accepts
                # its replacement. Queue submission errors remain retryable.
                if task_retry_count >= get_sync_tasks_max_attempts() - 1:
                    logger.error(
                        'audio_merge_failed_final conversation artifact conv=%s '
                        'reason=readiness_deferral_enqueue_failed',
                        conversation_id,
                    )
                    try:
                        await run_blocking(
                            storage_executor,
                            mark_conversation_playback_unavailable,
                            uid,
                            conversation_id,
                            fingerprint,
                            'merge_failed',
                        )
                    except DestructiveOperationInProgress:
                        deferred = await _defer_merge_for_destructive_operation(payload)
                        if deferred is not None:
                            return deferred
                        logger.info(
                            'audio_merge: unavailable marker deferred reason=destructive_operation conv=%s',
                            conversation_id,
                        )
                        return JSONResponse(status_code=503, content={'status': 'retry'})
                    except Exception as e:
                        logger.warning(
                            'audio_merge: final enqueue failure marker failed exception_type=%s', type(e).__name__
                        )
                        return JSONResponse(status_code=503, content={'status': 'retry'})
                    return JSONResponse(status_code=200, content={'status': 'failed_final'})
                return JSONResponse(status_code=503, content={'status': 'retry'})

            try:
                await run_blocking(
                    storage_executor,
                    mark_conversation_playback_unavailable,
                    uid,
                    conversation_id,
                    fingerprint,
                    'piece_readiness_expired',
                )
            except DestructiveOperationInProgress:
                deferred = await _defer_merge_for_destructive_operation(payload)
                if deferred is not None:
                    return deferred
                logger.info(
                    'audio_merge: readiness expiry marker deferred reason=destructive_operation conv=%s',
                    conversation_id,
                )
                return JSONResponse(status_code=503, content={'status': 'retry'})
            logger.warning('audio_merge: readiness wait expired reason=v3_piece_not_ready')
            return JSONResponse(status_code=200, content={'status': 'unavailable', 'reason': 'piece_readiness_expired'})
        except FileNotFoundError:
            logger.warning(f'audio_merge: conversation chunks missing conv={conversation_id}, dropping')
            try:
                await run_blocking(
                    storage_executor,
                    mark_conversation_playback_unavailable,
                    uid,
                    conversation_id,
                    fingerprint,
                    'chunks_missing',
                )
            except DestructiveOperationInProgress:
                logger.info(
                    f'audio_merge: unavailable marker deferred reason=destructive_operation conv={conversation_id}'
                )
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'chunks_missing'})
        except Exception as e:
            if isinstance(e, DestructiveOperationInProgress):
                deferred = await _defer_merge_for_destructive_operation(payload)
                if deferred is not None:
                    return deferred
            max_attempts = get_sync_tasks_max_attempts()
            if task_retry_count >= max_attempts - 1:
                logger.error(f'audio_merge_failed_final conversation artifact conv={conversation_id}: {e}')
                try:
                    await run_blocking(
                        storage_executor,
                        mark_conversation_playback_unavailable,
                        uid,
                        conversation_id,
                        fingerprint,
                        'merge_failed',
                    )
                except DestructiveOperationInProgress:
                    logger.info(
                        f'audio_merge: unavailable marker deferred reason=destructive_operation conv={conversation_id}'
                    )
                return JSONResponse(status_code=200, content={'status': 'failed_final'})
            logger.warning(
                f'audio_merge: conversation attempt {task_retry_count + 1} failed conv={conversation_id}, will retry: {e}'
            )
            return JSONResponse(status_code=500, content={'status': 'retry'})

        captured_duration = round(sum(s['len'] for s in spans), 3)
        wall_duration = round(spans[-1]['wall_offset'] + spans[-1]['len'], 3)
        await run_blocking(
            db_executor,
            conversations_db.update_conversation,
            uid,
            conversation_id,
            {
                'conversation_audio_artifact_fingerprint': artifact_fingerprint,
                'conversation_audio': {
                    'audio_files_fingerprint': artifact_fingerprint,
                    'duration': wall_duration,
                    'captured_duration': captured_duration,
                    'spans': spans,
                    'content_type': 'audio/mpeg',
                    'built_at': datetime.now(timezone.utc),
                },
            },
        )
        if demand:
            record_playback_ready(payload, 'conversation')
        logger.info(
            'audio_merge: built conversation artifact conv=%s size=%s spans=%s piece_readiness_deferrals=%s',
            conversation_id,
            mp3_size,
            len(spans),
            payload.get('piece_readiness_deferrals', 0),
        )
        return JSONResponse(status_code=200, content={'status': 'done'})
    finally:
        await run_blocking(db_executor, release_job_run_lock, lock_key, lock_token)


@router.post('/v2/cap-hold-recovery/sweep', include_in_schema=False)
@read_origin('job:cap_hold_recovery')
async def sweep_cap_hold_recovery(_retry_count: int = Depends(verify_cloud_tasks_oidc)):
    return await cap_hold_redrive.sweep()


@router.post('/v2/batch-census/run', include_in_schema=False)
@read_origin('job:batch_census')
async def run_batch_census(_retry_count: int = Depends(verify_cloud_tasks_oidc), age_distribution: bool = False):
    """Serve the ten-minute stock census and its separately scheduled hourly age distribution."""
    if age_distribution:
        return JSONResponse(status_code=200, content=await batch_census.hourly_waiting_ages())
    return JSONResponse(status_code=200, content=await batch_census.snapshot())
