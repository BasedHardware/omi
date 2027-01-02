"""Offline capture sync surface: manifest admission, /v2/sync-local-files intake,
the OIDC sync/audio-merge job runners, and playback URL serving.

Fresh and backfill traffic are deliberately split -- backfill never falls back
into fresh/inline capacity and fresh keeps only a bounded inline fallback -- and
job polling is window-admitted because an unbounded reconciler drain produced the
2026-10 edge 429 storm (app/docs/sync-poll-storm.md documents the mechanism).
"""

from database.sync_snapshot_resolve_cache import sync_snapshot_resolve_job
from utils.conversations.media_disclosure import audio_allowed
from utils import backfill_hours_cap
from utils.sync import future_capture_request, minimal_redrive, playback_build, upload_response_attribution
from utils.sync.future_capture_request import Outcome as FutureCaptureOutcome
from utils.other.playback_identity import PlaybackSourceChanged
from utils.capture.coverage_endpoint import router as coverage_router
from utils.capture import shared_receipt_http
from utils.sync.owner_cancel_endpoint import router as owner_cancel_router
from utils.sync.audio_resend_endpoint import router as audio_resend_router
from utils.observability.sync_upload import compare_recovery_label, log_ingest_failure, observe_hold_age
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
from functools import partial
from typing import Annotated, Any, Dict, List, Optional

from utils.sync.detached_tasks import consume_detached_outcome as _consume_detached_outcome
from config.request_clock import context_fields, parse_upload_age_ms, silence_fields, started_at
from utils.batch_pipeline import upload_entitlement
from fastapi import APIRouter, UploadFile, File, Depends, HTTPException, Query, Request, Response, Header
from fastapi.responses import JSONResponse, StreamingResponse
from google.api_core.exceptions import (
    Cancelled,
    DeadlineExceeded,
    InternalServerError,
    ResourceExhausted,
    ServiceUnavailable,
    Unknown,
)
from pydantic import BaseModel

from config.policy import kill_switch, resolve_batch_policy
from config.policy.ramp import audio_span
from database.batch_ramp import ramp_admission_policy
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline.artifact_reads import (
    ArtifactReadBudget,
    ArtifactReadDeadline,
    make_status_read_budget,
    status_read_scope,
)
from utils.sync.resume_policy import ResumeCheck, may_resume
from utils.sync.recovery_source import recovery_source_conversation
from utils.sync.deleted_conversation import deleted_conversation_result, is_conversation_deleted
from utils.sync import designed_refusal
from utils.batch_pipeline import go_session_intake, late_rollover, record_wal_metrics, recording_part_shadow
from utils.batch_pipeline.go_engine import GO_STATUS_PREFIX as GO_BATCH_STATUS_PREFIX
from utils.sync.go_batch_status import read_go_sync_job_status
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.batch_pipeline.intake import (
    accept_upload as accept_batch_upload,
    get_durable_job_status,
    repair_upload_owner_matches,
)
from utils.batch_pipeline.intake_outcome import IntakeRouteEvidence, record_upload_outcome
from models.sync_job_status import (
    RECORDING_PART_PREFIX,
    SyncJobStartResponse,
    SyncJobStatusResponse,
    SyncCaptureManifestRequest,
    SyncCaptureManifestResponse,
    SyncCaptureEndRequest,
    SyncCaptureEndResponse,
    SyncUploadHoldReleaseResponse,
)
from routers.enrichment import enrichment_response
from database import conversations as conversations_db
from utils.conversations import end_checkpoint, history_gate
from utils.conversations import speaker_label_rerun as label_rerun
from database import record_audio as record_audio_db
from config import record_seal_rules as record_lease
from utils.sync import record_token_lease as custody_lease
from utils.sync import capture_end, pre_connection_gate, upload_retry_mark as retry_mark
from database import capture_end as capture_end_db
from database import archive_links, mobile_batch_guard, pipeline_ledger, record_wal_handoff
from database import fair_use as fair_use_db
from database import users as users_db
from database.firestore_transaction_retry import is_transaction_retry_failure
from database.firestore_read_metrics import FirestoreReadSite
from database.firestore_read_origin import read_origin
from database.sync_jobs import (
    SyncLedgerFenceMode,
    RUN_LOCK_TTL_SECONDS,
    create_sync_job,
    delete_sync_job_run_lock_epoch,
    get_sync_ledger_fence_mode,
    sync_ledger_fence_standby_configured,
    get_sync_job,
    is_sync_job_stale,
    mark_job_completed,
    mark_job_failed,
    sync_job_uses_ledger_fence,
    try_acquire_sync_job_run_lock,
    try_acquire_job_run_lock,
    release_job_run_lock,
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
from config.go_batch import byok_held_on_python, session_log_configured
from config.stt_cap_dispatch import offline_admission_enabled as cap_dispatch_enabled
from utils.sync.cap_hold import hold_capture_if_exhausted
from utils.sync.admission_responses import owner_cancelled_response, sync_finalization_retrying
from utils.sync.admission_responses import privacy_blocked_response
from utils.batch_pipeline.intake_support import empty_upload_response, status_receipt, sync_unavailable_response
from utils.sync.assignment_errors import SyncAssignmentSuperseded
from utils.analytics import record_sync_v1_usage as record_usage
from utils.other import endpoints as auth
from utils.other.request_deadline import request_deadline_at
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
    submit_with_context,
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
from utils.multipart import MultipartMaxPartSizeRoute, SYNC_AUDIO_MAX_PART_SIZE, max_part_size
from utils.metrics import (
    OMI_SYNC_COVERAGE_MULTIPART_WAITS_TOTAL,
    OMI_SYNC_COVERAGE_PRECHECK_AVOIDED_AUDIO_BYTES_TOTAL,
    OMI_SYNC_COVERAGE_PRECHECK_DEFERRALS_TOTAL,
    OMI_SYNC_JOB_POLL_REQUESTS_TOTAL,
    OMI_SYNC_JOB_POLL_THROTTLED_TOTAL,
    OMI_SYNC_LANE_ADMISSIONS_TOTAL,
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
from config.policy.kill_switches import cloud_admission_upload_scope
from utils.observability.stt_cap_dispatch import (
    DispatchReason,
    record_cloud_admission_refusal,
    record_phone_first_upload,
)
from config.firestore_read_levers import lever_enabled
from database.firestore_tier_context import capture_subscription
from utils.transcription_allowance import FIRST_PAIRING_WINDOW_REASON, PAID_RENEWAL_GRACE_REASON, TranscriptionAllowance
from utils.subscription import (
    TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS,
    has_transcription_credits,
    resolve_transcription_allowance,
)
from utils.sync import playback as sync_playback
from utils.sync.input_limits import BackfillInputLimitExceeded, validate_backfill_uploads, validate_backfill_paths
from config.rollout_cohorts import warm_rollout_cohorts
from utils.sync.recording_lineage import parse_s1_upload_claims
from utils.batch_pipeline import early_session_conflict
from utils.batch_pipeline.early_session_conflict import route_skip
from utils.batch_pipeline.record_wal_positions import observe_upload
from utils.batch_pipeline.record_wal_rollover import strict_s1
from utils.batch_pipeline import record_wal_unsigned
from utils.sync.files import (
    decode_files_to_wav,
    detect_source_from_filenames,
    observed_upload_names,
    get_timestamp_from_path,
    get_wav_duration,
    retrieve_file_paths,
)
from utils.sync.legacy_segment_core import finalize_sync_job_failure_now
from utils.sync.ledger_completion import SyncJobRunLeaseLost, bind_or_converge_sync_ledger_completion
from utils.sync.segment_split import _cleanup_files, retrieve_vad_segments
from utils.sync.upload_staging import _record_capture_time_admission, _retrieve_file_paths_v2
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
from utils.sync.clock_run import ESTIMATED_POLICY, capture_clock_run_from_path
from utils.sync.receipt_clock import (
    POLICY as RECEIPT_CLOCK_POLICY,
    FutureCaptureRefused,
    require_future_upload,
    retained_source_offsets,
)
from utils.stt.server_text import OFF_MESSAGE as SERVER_TEXT_OFF_MESSAGE, refusal_async as server_text_refusal
from utils.stt.outcomes import TranscriptionOutcome, sync_failure_from_exception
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
from config.batch_pipeline_record_wal_handoff import park_after_seal_enabled
from config.batch_pipeline_coverage_wait import (
    coverage_precheck_enabled,
    coverage_recovery_enabled,
    coverage_wait_memo_enabled,
    coverage_wait_retry_after_seconds,
)
from database.sync_record_wait_cache import (
    cached_coverage_wait,
    coverage_wait_remaining_seconds,
    remember_recovery_waits,
)
from utils.batch_pipeline.live_upload import (
    RecordUploadRoute,
    has_conversation_wait_hint,
    memoized_record_wait,
    pace_legacy_conflict,
    record_wait_expired,
    registered_record_response,
)
from utils.sync.wal_receipt_lookup import accepted_wal_receipt, prepare_coverage_recovery
from utils.sync.content_id import compute_sync_content_id, compute_sync_content_ids
from utils.sync.capture_manifest import (
    COVERAGE_TICKET_SECONDS,
    RECOVERY_HEADER,
    is_coverage_recovery_handle,
    coverage_names_supported,
    issue_coverage_ticket,
    verify_coverage_ticket,
    claim_conversation_manifest,
    issue_capture_manifest,
    issue_retry_handle,
    valid_retry_handle,
    manifest_claims_match_paths,
    verify_capture_manifest,
)
from utils.sync.lanes import CaptureTimeTrust, SyncLane, classify_sync_lane
from utils.sync import legacy_dark, stage as sync_stage
from utils.sync.capture_receipt_telemetry import MARKER_ATTR
from utils.sync.provenance import capture_matches_server_conversation as _capture_matches_server_conversation

from utils.sync import batch_census, cap_hold_redrive, stuck_people, waiting_uploads

logger = logging.getLogger(__name__)

# Audio constants
AUDIO_SAMPLE_RATE = 16000

_V1_DEPRECATION_HEADERS = {'Deprecation': 'true', 'Link': '</v2/sync-local-files>; rel="successor-version"'}

# How far past the newest admitted filename start a claimed session end may
# run: one live-capture chunk of trailing audio, mirroring the trailing
# allowance recording-session binding itself grants (recording_session_target).
# Decode has not run at the staging seam, so the last file's duration is the
# one admitted-audio fact this slack stands in for.
SESSION_CLAIM_TRAILING_SLACK_SECONDS = 60.0


def _enrolled_upload_allowance(uid: str, scope: str, byok_request: bool = False):
    """Paid plans fall through. Named and full enforce free or missing subscriptions.
    The phone-first canary also falls through on unknown plans and unresolved pairing history.
    """
    try:
        with capture_subscription(uid) as rows:
            subscription = users_db.get_user_valid_subscription(uid, provision=False)
    except Exception:
        # The stored plan might be renewing. Never turn a failed read into a Free decision.
        return TranscriptionAllowance('on_device', 0, 'allowance_unavailable')
    plan = getattr(subscription, 'plan', None)
    plan = getattr(plan, 'value', plan)
    if scope == 'percent':
        # BYOK and unknown plans keep the canary's existing monthly answer.
        try:
            if plan != 'basic' or byok_request or users_db.is_byok_active(uid):
                return None
        except Exception:
            return None
    elif subscription is not None and plan != 'basic':
        return None
    allowance = resolve_transcription_allowance(
        uid,
        enforce=True,
        subscription=subscription,
        stored_subscription=rows[-1] if rows else None,
        provision_subscription=False,
    )
    if scope == 'percent' and allowance.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
        return None
    return allowance


router = APIRouter(route_class=MultipartMaxPartSizeRoute, dependencies=[Depends(sync_stage.require_http_stage)])
router.include_router(coverage_router)
router.include_router(shared_receipt_http.router)
router.include_router(owner_cancel_router)
router.include_router(audio_resend_router)  # Before ``/v2/sync-local-files/{job_id}``, which would match it.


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
        raise HTTPException(
            status_code=503, detail='Retain local audio and retry custody admission', headers={'Retry-After': '30'}
        ) from error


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
        raise HTTPException(
            status_code=503, detail='Fresh capture provenance is temporarily unavailable', headers={'Retry-After': '30'}
        ) from e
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
@stuck_people.observe_upload
async def check_sync_retry(
    payload: SyncCaptureManifestRequest,
    recording_session_id: Optional[str] = Query(None, include_in_schema=False),
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_device_id_hash: Optional[str] = Header(None, alias='X-Device-Id-Hash'),
    retry_handle: Optional[str] = Header(None, alias='X-Omi-Wal-Retry'),
    coverage_ticket: Optional[str] = Header(None, alias='X-Omi-Wal-Coverage', include_in_schema=False),
    recovery_request: Optional[str] = Header(None, alias=RECOVERY_HEADER, include_in_schema=False),
    receipt_request: Optional[str] = Header(None, alias='X-Omi-Wal-Receipt', include_in_schema=False),
):
    """Check a live wait after manifest admission. A 204 directs the client to upload."""
    device = resolve_client_device(x_app_platform=x_app_platform, x_device_id_hash=x_device_id_hash)
    claims = [item.model_dump() for item in payload.files]
    if receipt_request == 'lookup':
        return await run_blocking(db_executor, accepted_wal_receipt, uid, claims)
    if recovery_request == 'prepare':
        return await prepare_coverage_recovery(
            uid, device.client_device_id, payload.conversation_id, recording_session_id, claims
        )
    if isinstance(coverage_ticket, str):
        if coverage_precheck_enabled(uid) and coverage_wait_memo_enabled() and not retry_mark.must_upload(claims):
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
                            headers={'X-Omi-Wal-Coverage': 'wait', 'Retry-After': str(retry)},
                            content={'code': 'record_capture_pending', 'retry_after_seconds': retry},
                        )
        return Response(status_code=204)
    if valid_retry_handle(retry_handle, uid, device.client_device_id, payload.conversation_id, claims):
        try:
            wait = None if retry_mark.must_upload(claims) else await memoized_record_wait(uid, payload.conversation_id)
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
        raise HTTPException(
            status_code=503, detail='Capture end is temporarily unavailable', headers={'Retry-After': '30'}
        ) from e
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
    if not conversation or not audio_allowed(uid, conversation_id, conversation):
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")
    history_gate.require_readable(uid, conversation)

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
    if not conversation or not audio_allowed(uid, conversation_id, conversation):
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")
    history_gate.require_readable(uid, conversation)

    result = sync_playback.get_audio_signed_urls(
        uid, conversation_id, conversation.get('audio_files', []), conversation=conversation
    )
    try:
        ids = record_wal_handoff.published_ids(conversation)
    except record_wal_handoff.HandoffConflict:
        return result
    if ids:
        return {**result, 'original_file_ids': ids}
    return result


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
    if not conversation or not audio_allowed(uid, conversation_id, conversation):
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")
    history_gate.require_readable(uid, conversation)

    # An archived phone file is separate from the live playback timeline.
    if audio_file_id.startswith(record_wal_handoff.JOB_PREFIX):
        try:
            if audio_file_id in record_wal_handoff.published_ids(conversation):
                store = FirestoreStore(f'batch_pipeline_{sync_stage.current_stage()}')
                pcm = record_wal_handoff.read_original_audio(
                    store.client, store.namespace, uid, conversation_id, audio_file_id
                )
                if pcm:
                    return sync_playback.original_audio_response(pcm, request, format)
        except (BatchPrivacyBlocked, record_wal_handoff.HandoffConflict):
            pass
        raise HTTPException(status_code=404, detail="Audio file not found in conversation")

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


def _park_capture_start(names, received, start, end):
    """Released park writers send only filenames. A claim may narrow the proof, never widen it."""
    if not names or any(
        not name.startswith('audio_omibatchpark') or capture_clock_run_from_path(name) for name in names
    ):
        return None
    starts = [get_timestamp_from_path(name) for name in names]
    if max(starts) > received:
        return None
    if start is None and end is None:
        return min(starts)
    if isinstance(start, (int, float)) and isinstance(end, (int, float)) and 0 < start <= end < float('inf'):
        return min(start, min(starts))
    return None


def _backfill_day_cap_defers(uid: str, lane: SyncLane, repair_identity: Optional[str], allowance: Any) -> bool:
    """Whether the unlimited_v2 backfill day cap defers this upload (historical lane only, never repairs)."""
    if lane is not SyncLane.BACKFILL or repair_identity is not None or not backfill_hours_cap.cap_enabled():
        return False
    return backfill_hours_cap.defers_upload(uid, allowance)


@router.post(
    '/v2/capture-receipts/upload',
    dependencies=[Depends(shared_receipt_http.expand_upload)],
    status_code=202,
    response_model=SyncJobStartResponse,
    responses=SYNC_LOCAL_FILES_V2_RESPONSES,
)
@router.post(  # v2 async sync-local-files
    "/v2/sync-local-files",
    status_code=202,
    response_model=SyncJobStartResponse,
    responses=SYNC_LOCAL_FILES_V2_RESPONSES,
)
@max_part_size(SYNC_AUDIO_MAX_PART_SIZE)
@stuck_people.observe_upload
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
    x_omi_phone_first: Optional[str] = Header(None, alias='X-Omi-Phone-First', include_in_schema=False),
    x_omi_wal_retry: Optional[str] = Header(None, alias='X-Omi-Wal-Retry', include_in_schema=False),
    x_omi_wal_coverage: Optional[str] = Header(None, alias='X-Omi-Wal-Coverage', include_in_schema=False),
    x_omi_wal_coverage_recovery: Optional[str] = Header(None, alias=RECOVERY_HEADER, include_in_schema=False),
    x_omi_upload_trace: Optional[str] = Header(None, alias='X-Omi-Upload-Trace', include_in_schema=False),
    x_omi_upload_provenance: Optional[str] = Header(None, alias='X-Omi-Upload-Provenance', include_in_schema=False),
    x_omi_upload_measurement_seal_age_ms: Optional[List[str]] = Header(
        None, alias='X-Omi-Upload-Measurement-Seal-Age-Ms', include_in_schema=False
    ),
    x_omi_batch_silence_arm: Optional[List[str]] = Header(
        None, alias='X-Omi-Batch-Silence-Arm', include_in_schema=False
    ),
    x_omi_upload_hold: Optional[str] = Header(None, alias='X-Omi-Upload-Hold', include_in_schema=False),
    x_omi_upload_recovered: Optional[str] = Header(None, alias='X-Omi-Upload-Recovered', include_in_schema=False),
    x_omi_upload_journal_recovery: Optional[str] = Header(
        None, alias='X-Omi-Upload-Journal-Recovery', include_in_schema=False
    ),
    x_omi_upload_hold_age_ms: Optional[str] = Header(None, alias='X-Omi-Upload-Hold-Age-Ms', include_in_schema=False),
    x_omi_upload_hold_duration_ms: Optional[str] = Header(
        None, alias='X-Omi-Upload-Hold-Duration-Ms', include_in_schema=False
    ),
    x_omi_upload_post_release_wait_ms: Optional[str] = Header(
        None, alias='X-Omi-Upload-Post-Release-Wait-Ms', include_in_schema=False
    ),
    end_id: Optional[str] = Query(None),
    x_app_build: Optional[str] = Header(None, alias='X-App-Build', include_in_schema=False),
    x_omi_upload_wal_seal_age_ms: Optional[List[str]] = Header(
        None, alias='X-Omi-Upload-Wal-Seal-Age-Ms', include_in_schema=False
    ),
    request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
):
    """
    Async version of sync-local-files. Saves raw files and returns 202
    immediately, then runs the full pipeline (decode → VAD → STT → LLM) as
    an async background task. The app polls GET /v2/sync-local-files/{job_id}.
    """
    # Empty/torn-header clips contain no audio frames. Acknowledge them before
    # clock/age admission; a bogus date on zero audio has nothing to recover.
    designed_refusal.bind_request(x_cloud_trace_context)
    upload_filenames = observed_upload_names(files)
    supplied_conversation_id = conversation_id  # Authenticate original custody proof before ignoring a stale target.
    repair_identity = repair_job_id if isinstance(repair_job_id, str) else None
    capture_received_at = time.time()
    upload_arrived_at = started_at.get()
    if upload_arrived_at is None:
        upload_arrived_at = capture_received_at  # Direct/internal adapter without HTTP middleware.
    # Measurement only: how long the oldest file waited on the phone, and why.
    trace_client = {
        'x-app-platform': x_app_platform if isinstance(x_app_platform, str) else None,
        'x-app-version': x_app_version if isinstance(x_app_version, str) else None,
        'x-app-build': x_app_build if isinstance(x_app_build, str) else None,
    }
    capture_end.observe_trace(
        x_omi_upload_trace if isinstance(x_omi_upload_trace, str) else None,
        received_at=capture_received_at,
        client_headers=trace_client,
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
        return empty_upload_response()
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
                else privacy_blocked_response(error)
            )
        conversation_id = None  # No stale record wait, live-owner lookup or explicit binding for unknown time.
    if repair_identity is None and (recent_wait := await memoized_record_wait(uid, conversation_id)) is not None:
        # An old file must reach live authority and coverage checks even
        # when another file just refreshed the conversation memo.
        try:
            latest = max(get_timestamp_from_path(file.filename or '') for file in files)
        except (IndexError, ValueError):
            latest = None
        if not record_wait_expired(latest):
            future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
            return recent_wait
    if isinstance(recording_session_id, str):
        recording_session_id = recording_session_id.strip() or None
    else:
        recording_session_id = None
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
    if repair_identity is None:
        if stored := await pre_connection_gate.answer(uid, files, supplied_conversation_id, capture_received_at):
            future_capture_request.mark(FutureCaptureOutcome.PRIOR_CUSTODY)
            return stored
    stopped = await server_text_refusal(uid)
    if stopped is not None:
        future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
        # Every app that sends this route keeps its files and pauses the account's uploads for Retry-After.
        # A 503 would also start the released apps' per-file wait, which some builds end after three days.
        return JSONResponse(
            status_code=429,
            headers={
                # Each new try sends sound that is thrown away here: a day is the longest pause the apps keep.
                # A list this process could not read yet stops everyone, so it is asked again soon.
                'Retry-After': '86400' if stopped is DispatchReason.SERVER_TEXT_OFF else '60',
                'X-Omi-Rate-Limit-Reason': 'backfill_capacity',
            },
            content={
                'code': 'backfill_capacity',
                'detail': f'{SERVER_TEXT_OFF_MESSAGE}; local audio was not consumed',
            },
        )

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
        past_limit = await run_blocking(db_executor, waiting_uploads.past_limit, uid, filenames, lane_decision)
        if past_limit is not None:
            future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
            return past_limit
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

    # The edge's one allowance decision, set below once the upload is admitted; Go admission obeys it.
    claim_allowance = None
    claim_period = datetime.now(timezone.utc).strftime('%Y-%m')  # before any allowance read
    phone_first = isinstance(x_omi_phone_first, str) and x_omi_phone_first.strip() == '1'
    # Off the event loop: the rule read may refresh the flag snapshot from Redis and Firestore.
    upload_scope = await run_blocking(critical_executor, cloud_admission_upload_scope, uid, phone_first)
    gate = (
        await run_blocking(critical_executor, _enrolled_upload_allowance, uid, upload_scope, has_byok_keys())
        if upload_scope is not None
        else None
    )
    if gate is not None and (
        not gate.managed
        or upload_scope in ('named', 'full')
        or gate.reason in (FIRST_PAIRING_WINDOW_REASON, PAID_RENEWAL_GRACE_REASON)
    ):
        should_lock = False
        allowance = gate
        has_credits = allowance.managed
        record_phone_first_upload(allowance, phone_first)
        if not allowance.managed:
            future_capture_request.mark(FutureCaptureOutcome.PREFLIGHT_REFUSED)
            if allowance.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
                return JSONResponse(
                    status_code=503, headers={'Retry-After': '60'}, content={'code': 'allowance_unavailable'}
                )
            if phone_first:
                record_cloud_admission_refusal(allowance.reason, 'kept_on_device', upload_scope)
                return JSONResponse(
                    status_code=202, content={'status': 'kept_on_device', 'reason_code': 'keep_on_device'}
                )
            record_cloud_admission_refusal(allowance.reason, '429', upload_scope)
            return JSONResponse(
                status_code=429,
                headers={'Retry-After': '14400'},
                content={
                    'code': 'cloud_admission_refused',
                    'detail': 'Transcription for this plan runs on the phone; local audio was not consumed',
                },
            )
        claim_allowance = allowance
    else:
        # A lookup failure must not durably lock: unlike gating the live listen socket, nothing
        # routinely re-checks is_locked later, so a transient blip would paywall it forever (#15232).
        # Reuse the first answer. At 0, preserve the old wrapper + conditional second lookup,
        # including its different lock decision if allowance state changes between calls.
        # An enrolled user the gate let through (paid, trial, support credit, BYOK, reviewer, a
        # transient lookup) gets today's answer, computed without the enrolment.
        today = {} if upload_scope is None else {'enforce': False}
        if lever_enabled('sync_allowance_single_resolve', uid):
            allowance = await run_blocking(
                critical_executor, resolve_transcription_allowance, uid, provision_subscription=False, **today
            )
            has_credits = allowance.managed
        else:
            has_credits = await run_blocking(critical_executor, has_transcription_credits, uid, **today)
            allowance = None
        should_lock = False
        if not has_credits:
            if allowance is None:
                allowance = await run_blocking(
                    critical_executor, resolve_transcription_allowance, uid, provision_subscription=False, **today
                )
            should_lock = (
                allowance.reason not in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS
                and allowance.reason != 'usage_budget_exhausted'
            )
        record_phone_first_upload(allowance, phone_first)
        claim_allowance = allowance

    # The unlimited_v2 backfill day cap is enforced here and only here: an over-cap
    # historical upload is refused retryably before any audio is consumed, so the
    # phone keeps it and retries after the UTC day rolls. No server hold is created.
    if backfill_hours_cap.cap_enabled() and lane_decision.lane is SyncLane.BACKFILL and repair_identity is None:
        if allowance is None:
            allowance = await run_blocking(
                critical_executor, resolve_transcription_allowance, uid, provision_subscription=False
            )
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

    source = detect_source_from_filenames([f.filename for f in files])

    byok_enabled = has_byok_keys()

    measurement_clock = (request.headers.get('x-request-start-time'), upload_arrived_at) if request else None
    # Snapshot the response policy before either admission path can answer.
    legacy_wait = kill_switch('SYNC_LEGACY_CONFLICT_WAIT_ENABLED')

    def pace_conflict(response):
        return pace_legacy_conflict(response, x_app_platform, x_app_build, enabled=legacy_wait)

    # Every gate above has answered. Most late uploads end in one certain 409: give it before staging and hashing.
    refusal = await early_session_conflict.refusal(
        request_skip=route_skip(
            repair_identity, manifest_claims, x_omi_wal_coverage_recovery, recovery_hint, end_id, byok_enabled
        ),
        scope=request.scope if request else None,
        uid=uid,
        conversation_id=conversation_id,
        recording_session_id=recording_session_id,
        source=source.value,
        client_device_id=client_device_context.client_device_id,
        names=filenames,
        evidence_header=x_omi_capture_evidence,
        capture_claims=capture_claims,
        resolve_policy=resolve_batch_policy,
        trailing_slack=SESSION_CLAIM_TRAILING_SLACK_SECONDS,
    )
    if refusal is not None:
        record_wal_metrics.observe_phone_clock(measurement_clock)
        await recording_part_shadow.observe_early(
            files,
            filenames,
            refusal,
            uid=uid,
            cid=conversation_id,
            sid=recording_session_id,
            source=source.value,
            device=client_device_context.client_device_id,
            clock=measurement_clock,
        )
        return pace_conflict(refusal)

    # Create job_id early so we have it for the directory
    job_id = str(_uuid.uuid4())
    job_dir = f'syncing/{uid}/{job_id}'

    backfill_slot_acquired = False
    # V2 admission never acquires the historical Redis slot. The kill switch
    # changes worker dispatch only; neither setting can pace uploads with 429.

    paths = []
    content_id: Optional[str] = None
    sequencer_registration_started = False
    intake_started = asyncio.get_running_loop().time()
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
                raise HTTPException(
                    503, detail='Historical recovery is paused; retain local audio', headers={'Retry-After': '30'}
                )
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
                    else privacy_blocked_response(error)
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

        owner = record_snapshot.get('record_lane_owner')
        # A repair replays its original Python job through ordinary intake, so it waits for the handback.
        record_owner = owner if repair_identity is None else None
        try:
            routing_pin = await go_session_intake.admission_pin(uid, record_owner=record_owner)
        except go_session_intake.GoAdmissionUnavailable as error:
            return go_session_intake.pin_unavailable_response(error)
        session_pin = routing_pin if routing_pin.admits_go else None
        if session_pin is not None and (byok_held_on_python(uid, byok_enabled) or not session_log_configured()):
            return sync_unavailable_response('go_router_ineligible')
        ledger = None if session_pin else await run_blocking(db_executor, legacy_dark.read_ledger_row, uid, content_id)
        if ledger and ledger.get('status') == 'owner_cancelled':
            return owner_cancelled_response(ledger.get('job_id'), total_files=len(files), lane=lane_decision.lane.value)

        archive_paths = None
        archived_at = 0.0

        async def erase_rejected_archives():
            if archive_paths:
                await run_blocking(sync_executor, delete_rejected_upload_archives, uid, job_id, archive_paths)

        async def archive_originals(*, verified_cid: str | None = None, hint_cid: str | None = None):
            nonlocal archive_paths, archived_at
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
                    'conversation_id': verified_cid or (conversation_id if isinstance(conversation_id, str) else None),
                    'sync_job_id': job_id,
                    '_archive_content': content_id,
                    '_archive_hint': hint_cid or verified_cid,
                },
            )

            archived_at = time.time()
            custody_lease.stored(paths, archive_paths)
            if archive_paths and recording_session_id and not (future_capture or estimated_capture or retained_capture):

                await run_blocking(
                    db_executor, mobile_batch_guard.mark_archived, uid, recording_session_id, supplied_conversation_id
                )

        def track_archive_answer(response):
            if archive_paths and isinstance(response, Response):
                reason = getattr(response, MARKER_ATTR, (None,))[0]
                if 200 <= response.status_code < 300:
                    reason = 'answered_success'
                elif getattr(response, 'archive_record_open', False):
                    reason = 'deferred_open_record'
                elif reason not in ('audio_coverage_unproven', 'record_jobs_missing', 'record_capture_conflict'):
                    reason = 'other'
                start_background_task(
                    run_blocking(db_executor, archive_links.note_wait, uid, content_id, str(reason), archived_at),
                    name='archive_wait_reason',
                )
            return response

        async def annotate_coverage_wait(response: JSONResponse) -> None:
            if recording_session_id:
                await late_rollover.erase_left_behind(uid, paths, response)
            # Batch intake can discover a registered owner after the direct lookup
            # declined. Only an actual coverage wait from that owner carries proof.
            if response.status_code != 503 or not getattr(response, 'coverage_wait', False):
                return
            compatible = x_omi_wal_coverage == '1'
            OMI_SYNC_COVERAGE_MULTIPART_WAITS_TOTAL.labels(protocol='coverage_v1' if compatible else 'legacy').inc()
            recovery_target = getattr(response, 'coverage_wait_conversation', None)
            recovery_wait_observed = bool(recovery_file_ids and recovery_target and recovery_target != '-')
            if recovery_device and recovery_wait_observed and not getattr(response, 'awaiting_recovery', False):
                await run_blocking(
                    db_executor,
                    remember_recovery_waits,
                    recovery_device,
                    recovery_target,
                    recovery_file_ids,
                    int(time.time()),
                )
            precheck = compatible and coverage_precheck_enabled(uid)
            if precheck or (compatible and recovery_wait_observed):
                response.headers['X-Omi-Wal-Coverage'] = 'pending'
            coverage = getattr(response, 'retry_coverage', None)
            if (
                precheck
                and coverage is not None
                and recovery_device
                and filenames == upload_filenames
                and coverage_names_supported(filenames)
            ):
                owner, memo_key, size = coverage
                issued_at = int(time.time())
                remaining = await run_blocking(db_executor, coverage_wait_remaining_seconds, memo_key)
                if remaining > 1:
                    response.headers['X-Omi-Wal-Coverage'] = issue_coverage_ticket(
                        uid,
                        recovery_device,
                        supplied_conversation_id or '-',
                        content_id,
                        owner,
                        memo_key,
                        size,
                        issued_at + min(remaining - 1, COVERAGE_TICKET_SECONDS),
                    )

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
        # Both discovery sites must use the same original files, source evidence and recovery grant.
        # A reset/estimated clock cannot establish the age of a recording.
        # Without an end claim, allow the same trailing slack as session binding.
        record_end = None
        if not (early_capture_received_at or future_capture or estimated_capture or retained_capture):
            latest = max(get_timestamp_from_path(name) for name in filenames)
            record_end = (
                max(latest, audio_end_seconds)
                if isinstance(audio_end_seconds, (int, float))
                else latest + SESSION_CLAIM_TRAILING_SLACK_SECONDS
            )
        # Only the first lookup sees the complete original multipart and clock.
        park_start = None
        if (
            recording_session_id
            and not supplied_conversation_id
            and record_end is not None
            and batch_policy.live_admission_enabled
            and park_after_seal_enabled()
            and not (end_id or recovery_hint or recovery_source_id or x_omi_wal_coverage_recovery)
            and filenames == upload_filenames
            and len(paths) == len(filenames)
        ):
            park_start = _park_capture_start(filenames, capture_received_at, audio_start_seconds, audio_end_seconds)
        route_record = partial(
            observe_upload,
            registered_record_response,
            x_omi_capture_evidence,
            filenames,
            recording_session_id=(
                None if future_capture or estimated_capture or retained_capture else recording_session_id
            ),
            before_coverage=archive_originals,
            measurement_clock=measurement_clock,
            audio_end_seconds=record_end,
            capture_claims=capture_claims,
            legacy_mode=legacy_mode,
            late_admit=(
                partial(
                    accept_batch_upload,
                    uid=uid,
                    job_id=job_id,
                    paths=paths,
                    lane=lane_decision.lane.value,
                    recording_age_seconds=lane_decision.maximum_age_seconds,
                    source=source.value,
                    should_lock=should_lock,
                    conversation_id=None,
                    client_device_id=client_device_context.client_device_id,
                    client_platform=client_device_context.platform,
                    byok_enabled=byok_enabled,
                    allowance_claim=partial(go_session_intake.allowance_claim, claim_allowance, claim_period),
                    policy=batch_policy,
                )
                if early_capture_received_at is None and capture_clock_policy is None
                else None
            ),
            **({'coverage_recovery_handle': coverage_recovery_handle} if coverage_recovery_handle else {}),
            # Only an exact, addressable upload can later prepare a grant. Never
            # treat a rejected recovery header as a fresh wait.
            recovery_file_ids=(
                recovery_file_ids
                if recovery_file_ids
                and (x_omi_wal_coverage_recovery is None or coverage_recovery_handle is not None)
                and routing_pin.engine == 'python'
                and (supplied_conversation_id or recording_session_id)
                else None
            ),
        )
        if owner and routing_pin.engine == 'python':
            # A Record upload skips the Python owner fence: route a Go-custody owner by the same decision.
            try:
                recorded = await go_session_intake.record_upload_pin(uid, record_owner=record_owner)
            except go_session_intake.GoAdmissionUnavailable as error:
                return go_session_intake.pin_unavailable_response(error)
            if recorded.engine != 'python':
                routing_pin, session_pin = recorded, recorded if recorded.admits_go else None
        # Repair was bound to an original Python job before archive. Recheck it in intake.
        wal_route = bool(
            session_pin and owner and go_session_intake.record_wal_enabled(uid, batch_policy, established=True)
        )
        if (
            session_pin
            and owner
            and not wal_route
            and (
                repair_identity is not None
                or not go_session_intake.external_record_enabled(uid, batch_policy, established=True)
            )
        ):
            return go_session_intake.record_refusal(owner, 'go_record_snapshot')
        unsigned = None
        if (
            not has_server_capture_proof
            and x_omi_sync_capture_manifest is None
            and x_omi_capture_evidence is not None
            and supplied_conversation_id
            and recording_session_id
            and batch_policy.live_admission_enabled
        ):
            unsigned = record_wal_unsigned.candidate(uid, request, routing_pin, record_end)
        rollover_s1 = bool(
            x_omi_capture_evidence is not None
            and (has_server_capture_proof or unsigned is not None)
            and request is not None
            and strict_s1(request, capture_claims, manifest_claims)
        )
        # Only let this exact candidate reach the per-recording ownership check.
        moved_original = (
            session_pin is not None
            and not owner
            and rollover_s1
            and unsigned is not None
            and unsigned.moved_pin is not None
        )
        if (
            repair_identity is not None
            or (session_pin and not owner and not moved_original and park_start is None)
            or (wal_route and owner == 'batch_sync_v1')
        ):
            record_response = RecordUploadRoute.BATCH
        elif ledger and ledger.get('engine') == 'go':
            # An ordinary rollback may have restored this exact upload. Never append it again.
            try:
                # None: an upload Go expired unfunded is a new attempt; fall through to intake below.
                record_response = await go_session_intake.prior_go_response(
                    uid, ledger, conversation_id, readmit_expired=True
                )
            except go_session_intake.GoAdmissionUnavailable:
                return sync_unavailable_response('go_status_missing')
        else:
            # Only the first lookup knows the original target and complete multipart.
            # Carry the first exclusion to the mismatch branch, without re-running any gate.
            # Classify the evidence envelope even when an earlier gate excludes this request.
            rollover_skip = None
            if not supplied_conversation_id or supplied_conversation_id != conversation_id or not recording_session_id:
                rollover_skip = 'skip_target'
            elif end_id or (session_pin and not moved_original):
                rollover_skip = 'skip_pin_or_checkpoint'
            elif recovery_hint or recovery_source_id:
                rollover_skip = 'skip_recovery'
            elif ledger or should_lock or (routing_pin.engine != 'python' and not moved_original):
                rollover_skip = 'skip_routing'
            elif custody_lease.upload_session(uid, conversation_id):
                rollover_skip = 'skip_lease'
            elif (
                x_omi_wal_coverage_recovery is not None
                or x_omi_upload_recovered not in (None, '0')
                or x_omi_upload_journal_recovery not in (None, 'fresh')
            ):
                rollover_skip = 'skip_recovery'
            elif x_omi_capture_evidence is not None and not rollover_s1:
                rollover_skip = 'skip_capture_evidence'
            elif filenames != upload_filenames or not len(paths) == len(set(filenames)) == len(filenames):
                rollover_skip = 'skip_multipart'
            # An unsigned request has no preloaded owner. Let intake perform
            # its normal privacy and routing checks and only extend its existing
            # callback for a previously owned Record conversation.
            if moved_original:
                record_response = RecordUploadRoute.BATCH
                if rollover_skip is None:
                    route_record = partial(
                        route_record,
                        rollover_target=supplied_conversation_id,
                        rollover_s1=True,
                        rollover_unsigned=unsigned,
                    )
            else:
                record_response = await route_record(
                    uid=uid,
                    conversation_id=conversation_id if isinstance(conversation_id, str) else None,
                    content_id=content_id,
                    paths=paths,
                    source=source.value,
                    client_device_id=client_device_context.client_device_id,
                    byok_enabled=byok_enabled,
                    policy=batch_policy,
                    loaded_conversation=record_snapshot if owner else None,
                    rollover_target=supplied_conversation_id if rollover_skip is None else None,
                    rollover_skip=rollover_skip,
                    **({'park_start': park_start} if park_start is not None else {}),
                    late_funded=has_credits is True
                    and not (should_lock or ledger or end_id or recovery_hint or recovery_source_id),
                    rollover_s1=rollover_s1,
                    rollover_unsigned=unsigned if rollover_s1 else None,
                    evidence=intake_evidence,
                    **({'replay_pin': routing_pin} if routing_pin.engine != 'python' else {}),
                )
                if rollover_skip == 'skip_capture_evidence' and isinstance(record_response, JSONResponse):
                    upload_response_attribution.mark_capture_skip(
                        record_response,
                        supplied=x_omi_sync_capture_manifest is not None,
                        verified=manifest_claims is not None,
                        bound=has_server_capture_proof,
                        parsed=bool(capture_claims),
                    )
                if (
                    session_pin
                    and park_start is not None
                    and not owner
                    and (intake_evidence.detached_record or record_response is RecordUploadRoute.BATCH)
                ):
                    # The sealed target is a privacy source only. Keep the Go pin and journal.
                    record_response = RecordUploadRoute.BATCH
                elif routing_pin.engine != 'python' and not isinstance(record_response, JSONResponse):
                    return go_session_intake.record_refusal(owner, 'go_record_snapshot')
        if isinstance(record_response, JSONResponse):
            await annotate_coverage_wait(record_response)
            # Only this branch has both checked the signed manifest against
            # staged bytes and identified the exact conversation that must wait.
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
            return pace_conflict(track_archive_answer(record_response))

        if intake_evidence.detached_record:
            # Keep the old target as a deletion fence only. The normal content
            # ledger and batch intake still have to earn this upload's receipt.
            recovery_source_id = intake_evidence.detached_record
            await custody_lease.detach_upload(uid, recovery_source_id)
            recording_session_id = None
            route_record = partial(route_record, recording_session_id=None)
            logger.info('event=sync_record_upload outcome=park_after_seal')
        if session_pin is None:
            await archive_originals(hint_cid=supplied_conversation_id or intake_evidence.detached_record)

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
                allowance_claim=partial(go_session_intake.allowance_claim, claim_allowance, claim_period),
                intake_context={
                    **({'sync_record_snapshot': True} if wal_route and owner == 'batch_sync_v1' else {}),
                    **({'end_id': checkpoint_id} if checkpoint_id else {}),
                    **context_fields(
                        {
                            'upload_arrived_at': upload_arrived_at,
                            'upload_entitlement': await run_blocking(db_executor, upload_entitlement.classify, uid),
                            **silence_fields(upload_filenames, x_omi_batch_silence_arm),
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
                },
                routing_pin=routing_pin,
                record_router=route_record,
                policy=batch_policy,
                evidence=intake_evidence,
                sync_predecessor=os.getenv('K_SERVICE') == 'backend-sync',
            )
            if batch_response is not None:
                if repair_identity is None and isinstance(batch_response, JSONResponse):
                    await annotate_coverage_wait(batch_response)
                if (
                    isinstance(batch_response, JSONResponse)
                    and batch_response.status_code == 202
                    and json.loads(batch_response.body).get('reason_code') == 'owner_cancelled'
                ):
                    await erase_rejected_archives()
                # Count only a fresh admission this request (a re-ACK of prior
                # custody, a fence/unavailable response, or a rehomed final-pass
                # owner is a follow-on, not a batch landing).
                admitted = intake_evidence.batch_accepted and not intake_evidence.final_pass_owner_followed
                capture_end.observe_returned(
                    x_omi_upload_trace,
                    admitted=admitted,
                    status_code=batch_response.status_code,
                    client_headers=trace_client,
                )
                if admitted:
                    record_upload_outcome('batch')
                    capture_end.observe_admission(admission_measurement, time.time() - upload_arrived_at)
                    observe_hold_age(
                        x_omi_upload_hold_age_ms,
                        x_omi_upload_hold,
                        upload_recovered,
                        upload_trace=x_omi_upload_trace,
                        received_at=capture_received_at,
                        hold_duration_ms=x_omi_upload_hold_duration_ms,
                        post_release_wait_ms=x_omi_upload_post_release_wait_ms,
                    )
                if checkpoint_id and batch_response.status_code < 300 and not intake_evidence.batch_accepted:
                    await end_checkpoint.observe_existing_upload(
                        uid,
                        checkpoint_id,
                        content_id,
                        conversation_id,
                        audio_end_seconds if isinstance(audio_end_seconds, (float, int)) else None,
                    )
                return pace_conflict(track_archive_answer(batch_response))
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
            return sync_unavailable_response('repaired_clock_batch_declined')

        # Legacy sync transcription is deleted (plan C C11): never create a legacy job. Content
        # legacy already owns is answered by the fence; anything else keeps its audio.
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
        return track_archive_answer(
            legacy_dark.fence_response(decision, total_files=len(files), lane=lane_decision.lane.value)
            or legacy_dark.admission_refused_response()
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
        log_ingest_failure(logger, e, intake_started)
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


@router.post('/v2/sync-local-files/privacy-check')
def check_sync_resume(body: ResumeCheck, uid: str = Depends(auth.get_current_user_uid)) -> dict[str, bool]:
    if not admit_sync_job_poll(uid):
        raise HTTPException(status_code=429, detail='Sync job polling too frequent; retry later')
    try:
        store = FirestoreStore(f'batch_pipeline_{sync_stage.current_stage()}')
        return {'allowed': store.run_read_only(lambda view: may_resume(view, uid, body))}
    except BatchPrivacyBlocked:
        return {'allowed': False}
    except Exception:
        raise HTTPException(
            status_code=503, detail='Sync privacy check unavailable', headers={'Retry-After': '60'}
        ) from None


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
    from utils.sync.stage import current_stage

    try:
        release_for_open(FirestoreStore(f'batch_pipeline_{current_stage()}'), uid, job_id, time.time())
    except BatchPrivacyBlocked as error:
        return privacy_blocked_response(error)
    return {'accepted': True}


async def _sync_status_deadline(request: Request):
    # Set the context before FastAPI copies it into the synchronous auth worker.
    start = getattr(request.state, 'omi_request_started_monotonic', None)
    budget = make_status_read_budget(start)
    if budget is None:
        yield None
        return
    with request_deadline_at(budget.deadline):
        yield budget


@router.get("/v2/sync-local-files/{job_id}", response_model=SyncJobStatusResponse, response_model_exclude_none=True)
def get_sync_job_status(
    job_id: str,
    budget: Annotated[ArtifactReadBudget | None, Depends(_sync_status_deadline)] = None,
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
    return status_receipt(_read_sync_job_status(job_id, uid, x_omi_custody_repair_protocol, budget=budget))


def _read_sync_job_status(job_id: str, uid: str, x_omi_custody_repair_protocol: Optional[str], *, budget=None):
    try:
        if job_id.startswith(RECORDING_PART_PREFIX):
            from utils.batch_pipeline import recording_parts

            receipt = recording_parts.status(uid, job_id)
            if receipt is None:
                raise HTTPException(status_code=404, detail='Recording unavailable')
            return receipt
        if job_id.startswith(GO_BATCH_STATUS_PREFIX):
            return read_go_sync_job_status(job_id, uid, artifact_retry=x_omi_custody_repair_protocol == '1')
        if not job_id.startswith('bp_'):
            budget = None
        try:
            with status_read_scope(budget):
                durable = (
                    get_durable_job_status(job_id, uid, artifact_retry=True)
                    if x_omi_custody_repair_protocol == '1'
                    else get_durable_job_status(job_id, uid)
                )
        except (DeadlineExceeded, ArtifactReadDeadline):
            if budget is None:
                raise
            # No authority to ACK custody or expose a result until a poll succeeds.
            record_fallback(
                component='sync_dispatch', from_mode='none', to_mode='none', reason='timeout', outcome='degraded'
            )
            return {'job_id': job_id, 'status': 'processing', 'poll_after_ms': 3000}
        except (Unknown, ServiceUnavailable, InternalServerError, Cancelled, ResourceExhausted) as error:
            if isinstance(error, Unknown) and 'Stream removed' not in error.message:
                raise
            # The transaction has unwound. Let the next poll resolve even an uncertain commit.
            raise sync_finalization_retrying() from error
    except BatchPrivacyBlocked as error:
        return privacy_blocked_response(error)
    except Exception as error:
        if not isinstance(error, record_wal_handoff.HandoffConflict) and not is_transaction_retry_failure(error):
            raise
        raise sync_finalization_retrying() from error
    if durable is not None:
        return with_custody_hold_poll_hint(durable)
    job = get_sync_job(job_id)
    if job and job['uid'] != uid:
        raise HTTPException(status_code=403, detail="Not authorized to view this sync job")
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


# The sync-jobs preamble must end below every wall that can end the attempt first: the
# TimeoutMiddleware cap (HTTP_SYNC_JOBS_RUN_TIMEOUT) and the Cloud Tasks dispatch deadline.
# An explicit SYNC_JOB_HANDLER_BUDGET_SECONDS override still wins (the local stacks set 20s).
SYNC_JOB_RESPONSE_MARGIN_SECONDS = 120.0
SYNC_JOB_ROUTE_TIMEOUT_SECONDS = float(os.environ.get('HTTP_SYNC_JOBS_RUN_TIMEOUT') or 1500)


def _resolve_sync_job_handler_budget(
    route_timeout_seconds: float,
    override: Optional[str],
    *,
    dispatch_deadline_seconds: float = DISPATCH_DEADLINE_SECONDS,
) -> float:
    attempt_cap_seconds = min(route_timeout_seconds, dispatch_deadline_seconds)
    budget_seconds = (
        float(override) if override not in (None, '') else (attempt_cap_seconds - SYNC_JOB_RESPONSE_MARGIN_SECONDS)
    )
    if not 0 < budget_seconds < attempt_cap_seconds:
        raise ValueError(
            'SYNC_JOB_HANDLER_BUDGET_SECONDS must be positive and strictly below the earliest attempt wall '
            f'(HTTP_SYNC_JOBS_RUN_TIMEOUT and the Cloud Tasks dispatch deadline, {attempt_cap_seconds!r}s); '
            f'got {budget_seconds!r}'
        )
    return budget_seconds


SYNC_JOB_HANDLER_BUDGET_SECONDS = _resolve_sync_job_handler_budget(
    SYNC_JOB_ROUTE_TIMEOUT_SECONDS, os.environ.get('SYNC_JOB_HANDLER_BUDGET_SECONDS')
)


def _preamble_deferral_fallback() -> JSONResponse:
    """The 409 keeps the queue owning the retry; record the switch so it cannot fail dark."""
    record_fallback(
        component='sync_dispatch',
        from_mode='budget_replacement',
        to_mode='queue_retry',
        reason='preamble_timeout',
        outcome='degraded',
    )
    return JSONResponse(status_code=409, content={'status': 'locked'})


@router.post("/v2/sync-jobs/run", include_in_schema=False)
@sync_snapshot_resolve_job
async def run_sync_job(request: Request, task_retry_count: int = Depends(verify_cloud_tasks_oidc)):
    """Serve the batch tasks that still share the sync-jobs queue.

    Legacy sync transcription is deleted (plan C C11): any other delivery, including a
    stale legacy job task, is consumed with a 200 so Cloud Tasks never retries it.
    """
    # The preamble (parse, fence read, cohort warm) ends before the earliest attempt
    # wall, anchored at the middleware's request-start stamp; a stall answers 409 so
    # the queue, not this handler, owns the retry.
    middleware_request_start = getattr(getattr(request, 'state', None), 'omi_request_started_monotonic', None)
    budget_anchor = middleware_request_start if isinstance(middleware_request_start, float) else time.monotonic()
    route_deadline = budget_anchor + SYNC_JOB_HANDLER_BUDGET_SECONDS
    try:
        async with asyncio.timeout_at(route_deadline):
            payload = await request.json()
    except TimeoutError:
        logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=parse')
        return _preamble_deferral_fallback()
    except Exception:
        payload = None
    kind = payload.get('kind') if isinstance(payload, dict) else None
    if kind in ('batch_final_pass', 'sync_reprocess', 'speaker_label_rerun'):
        try:
            async with asyncio.timeout_at(route_deadline):
                fence_mode = await run_blocking(db_executor, get_sync_ledger_fence_mode)
        except TimeoutError:
            logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=fence_read')
            return _preamble_deferral_fallback()
        if fence_mode is SyncLedgerFenceMode.STANDBY:
            return JSONResponse(status_code=503, content={'status': 'cutover_standby'})
    if kind == 'batch_final_pass':
        from routers.enrichment import _task
        from utils.conversations.final_pass_retry import consume as consume_speaker_pass

        task = _task(payload)
        if task is None:
            return JSONResponse(status_code=400, content={'status': 'invalid_speaker_task'})
        return JSONResponse(
            status_code=200, content=await run_blocking(postprocess_executor, consume_speaker_pass, *task)
        )
    if kind == 'speaker_label_rerun':
        rerun = label_rerun.parse_task(payload)
        if rerun is None:
            return JSONResponse(status_code=400, content={'status': 'invalid_speaker_task'})
        if not label_rerun.try_slot():
            # 409 is the task-target retry contract; 429 or 503 would throttle the whole queue (#22371).
            if task_retry_count >= get_sync_tasks_max_attempts() - 1:
                label_rerun.count_dropped_busy()
                return JSONResponse(status_code=200, content={'status': 'dropped_busy'})
            return JSONResponse(status_code=409, content={'status': 'retry'})
        try:
            return JSONResponse(
                status_code=200, content=await run_blocking(postprocess_executor, label_rerun.run, *rerun)
            )
        finally:
            label_rerun.release_slot()
    if kind == 'sync_reprocess':
        if isinstance(payload.get('uid'), str):
            try:
                async with asyncio.timeout_at(route_deadline):
                    await warm_rollout_cohorts(payload['uid'])
            except TimeoutError:
                logger.warning('event=sync_transcription_job outcome=handler_preamble_expired phase=cohort_warm')
                return _preamble_deferral_fallback()
        return await enrichment_response(payload)
    legacy_dark.record_dark_ack(legacy_dark.LegacyDarkReason.LEGACY_RETIRED)
    logger.warning('event=sync_transcription_job outcome=dropped reason=legacy_retired')
    return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'legacy_retired'})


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


async def _mark_unavailable_or_defer(payload: dict, task_retry_count: int, mark, *args) -> JSONResponse | None:
    """Persist a terminal playback verdict; None means the caller may ack.

    Acking the task without the marker leaves /urls pending, and the named
    task's tombstone blocks a re-enqueue. A destructive-operation fence on the
    marker write therefore defers the task, or asks Cloud Tasks to retry while
    it still has attempts. On the last attempt a retry buys nothing, so the
    caller's own ack stands.
    """
    from database.legal_holds import DestructiveOperationInProgress

    try:
        await run_blocking(storage_executor, mark, *args)
        return None
    except DestructiveOperationInProgress:
        logger.info('audio_merge: unavailable marker deferred reason=destructive_operation')
        deferred = await _defer_merge_for_destructive_operation(payload)
        if deferred is not None:
            return deferred
        if task_retry_count < get_sync_tasks_max_attempts() - 1:
            return JSONResponse(status_code=503, content={'status': 'retry'})
        return None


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


async def _await_build_holding_lock(lock_key: str, lock_token: str, build_coro):
    """Await a background audio build; if cancelled while running, release the lock when the build ends."""
    build_task = asyncio.ensure_future(build_coro)
    try:
        return await asyncio.shield(build_task)
    except asyncio.CancelledError:

        def _release_when_done(finished_task) -> None:
            try:
                finished_task.exception()
            except (asyncio.CancelledError, Exception):
                pass
            submit_with_context(db_executor, release_job_run_lock, lock_key, lock_token)

        build_task.add_done_callback(_release_when_done)
        raise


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
        return JSONResponse(status_code=409, content={'status': 'account_pending_deletion'})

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

    release_lock = True
    build_in_flight = False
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
                build_in_flight = True
                try:
                    mp3_data = await _await_build_holding_lock(
                        lock_key,
                        lock_token,
                        run_blocking(
                            postprocess_executor,
                            sync_playback.build_playback_artifact,
                            uid,
                            conversation_id,
                            timestamps,
                            **(
                                {'source_fingerprint': payload.get('source_fingerprint')}
                                if payload.get('source_fingerprint')
                                else {}
                            ),
                        ),
                    )
                finally:
                    build_in_flight = False
        except PlaybackSourceChanged:
            return await _refuse_changed_playback_source(payload)
        except FileNotFoundError:
            logger.warning(f'audio_merge: chunks missing conv={conversation_id} file={audio_file_id}, dropping')
            # Persist the verdict or /urls reports pending forever and clients
            # poll to exhaustion (named-task tombstones block re-enqueues too)
            if retry := await _mark_unavailable_or_defer(
                payload,
                task_retry_count,
                mark_playback_unavailable,
                uid,
                conversation_id,
                audio_file_id,
                'chunks_missing',
            ):
                return retry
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
                if retry := await _mark_unavailable_or_defer(
                    payload,
                    task_retry_count,
                    mark_playback_unavailable,
                    uid,
                    conversation_id,
                    audio_file_id,
                    'merge_failed',
                ):
                    return retry
                return JSONResponse(status_code=200, content={'status': 'failed_final'})
            logger.warning(
                f'audio_merge: attempt {task_retry_count + 1} failed conv={conversation_id} '
                f'file={audio_file_id}, will retry: {e}'
            )
            return JSONResponse(status_code=500, content={'status': 'retry'})

        if not mp3_data:
            logger.warning(f'audio_merge: no audio data conv={conversation_id} file={audio_file_id}, dropping')
            if retry := await _mark_unavailable_or_defer(
                payload, task_retry_count, mark_playback_unavailable, uid, conversation_id, audio_file_id, 'empty_audio'
            ):
                return retry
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
                if retry := await _mark_unavailable_or_defer(
                    payload,
                    task_retry_count,
                    mark_playback_unavailable,
                    uid,
                    conversation_id,
                    audio_file_id,
                    'merge_failed',
                ):
                    return retry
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
    except asyncio.CancelledError:
        # When cancelled while the executor build is running, _await_build_holding_lock
        # releases the lock as soon as the build finishes. Pre-build cancellations release immediately.
        if build_in_flight:
            release_lock = False
        raise
    finally:
        if release_lock:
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

    release_lock = True
    build_in_flight = False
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
                build_in_flight = True
                try:
                    mp3_size, spans = await _await_build_holding_lock(
                        lock_key,
                        lock_token,
                        run_blocking(
                            postprocess_executor,
                            playback_build.ensure_conversation_artifact,
                            uid,
                            conversation_id,
                            audio_files,
                            started_at_ts,
                            artifact_fingerprint,
                            strict_sources=demand,
                            **(
                                {'conversation': conversation}
                                if conversation.get('recording_pieces') is not None
                                else {}
                            ),
                        ),
                    )
                finally:
                    build_in_flight = False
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
            if retry := await _mark_unavailable_or_defer(
                payload,
                task_retry_count,
                mark_conversation_playback_unavailable,
                uid,
                conversation_id,
                fingerprint,
                'chunks_missing',
            ):
                return retry
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'chunks_missing'})
        except Exception as e:
            if isinstance(e, DestructiveOperationInProgress):
                deferred = await _defer_merge_for_destructive_operation(payload)
                if deferred is not None:
                    return deferred
            max_attempts = get_sync_tasks_max_attempts()
            if task_retry_count >= max_attempts - 1:
                logger.error(f'audio_merge_failed_final conversation artifact conv={conversation_id}: {e}')
                if retry := await _mark_unavailable_or_defer(
                    payload,
                    task_retry_count,
                    mark_conversation_playback_unavailable,
                    uid,
                    conversation_id,
                    fingerprint,
                    'merge_failed',
                ):
                    return retry
                return JSONResponse(status_code=200, content={'status': 'failed_final'})
            logger.warning(
                f'audio_merge: conversation attempt {task_retry_count + 1} failed conv={conversation_id}, will retry: {e}'
            )
            return JSONResponse(status_code=500, content={'status': 'retry'})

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
    except asyncio.CancelledError:
        # When cancelled while the executor build is running, _await_build_holding_lock
        # releases the lock as soon as the build finishes. Pre-build cancellations release immediately.
        if build_in_flight:
            release_lock = False
        raise
    finally:
        if release_lock:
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
        ages = await batch_census.hourly_waiting_ages()
        if ages['outcome'] != 'already_run':  # One people count per hour, on the same fleet-wide claim.
            ages['people'] = await stuck_people.measure()
        return JSONResponse(status_code=200, content=ages)
    return JSONResponse(status_code=200, content=await batch_census.snapshot())
