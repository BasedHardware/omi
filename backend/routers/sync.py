"""Offline capture sync surface: manifest admission, /v2/sync-local-files intake,
the OIDC sync/audio-merge job runners, and playback URL serving.

Fresh and backfill traffic are deliberately split -- backfill never falls back
into fresh/inline capacity and fresh keeps only a bounded inline fallback -- and
job polling is window-admitted because an unbounded reconciler drain produced the
2026-10 edge 429 storm (app/docs/sync-poll-storm.md documents the mechanism).
"""

from database.sync_snapshot_resolve_cache import sync_snapshot_resolve_job
from utils.sync import playback_build
from utils.other.playback_identity import PlaybackSourceChanged
from utils.capture.coverage_endpoint import router as coverage_router
from utils.capture import shared_receipt_http
from utils.sync.owner_cancel_endpoint import router as owner_cancel_router
from utils.sync.audio_resend_endpoint import router as audio_resend_router
import asyncio
import logging
import os
import time
import uuid as _uuid
from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, Header
from fastapi.responses import JSONResponse
from google.api_core.exceptions import (
    Cancelled,
    DeadlineExceeded,
    InternalServerError,
    ResourceExhausted,
    ServiceUnavailable,
    Unknown,
)

from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline.artifact_reads import (
    ArtifactReadBudget,
    ArtifactReadDeadline,
    make_status_read_budget,
    status_read_scope,
)
from utils.sync.resume_policy import ResumeCheck, may_resume
from utils.batch_pipeline.go_engine import GO_STATUS_PREFIX as GO_BATCH_STATUS_PREFIX
from utils.sync.go_batch_status import read_go_sync_job_status
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.batch_pipeline.intake import (
    get_durable_job_status,
)
from models.sync_job_status import (
    RECORDING_PART_PREFIX,
    SyncJobStatusResponse,
    SyncCaptureManifestRequest,
    SyncUploadHoldReleaseResponse,
)
from routers.enrichment import enrichment_response
from database import conversations as conversations_db
from utils.conversations import speaker_label_rerun as label_rerun
from utils.sync import upload_retry_mark as retry_mark
from database import record_wal_handoff
from database.firestore_transaction_retry import is_transaction_retry_failure
from database.firestore_read_origin import read_origin
from database.sync_jobs import (
    SyncLedgerFenceMode,
    delete_sync_job_run_lock_epoch,
    get_sync_ledger_fence_mode,
    get_sync_job,
    is_sync_job_stale,
    sync_job_uses_ledger_fence,
    try_acquire_sync_job_run_lock,
    try_acquire_job_run_lock,
    release_job_run_lock,
)
from database.sync_ledger import (
    release_sync_content_claim_after_job_retired,
)
from routers.listen.contracts import persisted_started_seconds
from utils.sync.admission_responses import sync_finalization_retrying
from utils.sync.admission_responses import privacy_blocked_response
from utils.batch_pipeline.intake_support import status_receipt
from utils.other import endpoints as auth
from utils.other.request_deadline import reset_request_deadline, set_request_deadline
from utils.account_cutover.access import should_skip_background_account_mutation
from utils.other.storage import (
    get_playback_artifact_signed_url,
    upload_playback_artifact,
    mark_playback_unavailable,
    compute_audio_files_fingerprint,
    get_conversation_playback_signed_url,
    mark_conversation_playback_unavailable,
)
from utils.cloud_tasks import (
    DISPATCH_DEADLINE_SECONDS,
    enqueue_audio_merge_job_deferred,
    get_sync_tasks_max_attempts,
    verify_audio_merge_cloud_tasks_oidc,
    verify_cloud_tasks_oidc,
)
from utils.executors import (
    db_executor,
    postprocess_executor,
    storage_executor,
    sync_executor,
    run_blocking,
)
from utils.observability.fallback import record_fallback
from utils.multipart import MultipartMaxPartSizeRoute
from utils.metrics import (
    OMI_SYNC_COVERAGE_PRECHECK_AVOIDED_AUDIO_BYTES_TOTAL,
    OMI_SYNC_COVERAGE_PRECHECK_DEFERRALS_TOTAL,
    OMI_SYNC_JOB_POLL_REQUESTS_TOTAL,
    OMI_SYNC_JOB_POLL_THROTTLED_TOTAL,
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
from utils.client_device import resolve_client_device
from utils.sync import playback as sync_playback
from config.rollout_cohorts import warm_rollout_cohorts
from utils.sync.legacy_segment_core import finalize_sync_job_failure_now
from utils.sync.ledger_completion import SyncJobRunLeaseLost, bind_or_converge_sync_ledger_completion
from utils.sync.job_retry_policy import terminal_repeat_failure_kwargs
from utils.stt.outcomes import TranscriptionOutcome
from utils.sync.backfill import (
    release_backfill_slot,
)
from config.batch_pipeline_coverage_wait import (
    coverage_precheck_enabled,
    coverage_wait_memo_enabled,
    coverage_wait_retry_after_seconds,
)
from database.sync_record_wait_cache import (
    cached_coverage_wait,
)
from utils.batch_pipeline.live_upload import (
    memoized_record_wait,
)
from utils.sync.wal_receipt_lookup import accepted_wal_receipt, prepare_coverage_recovery
from utils.sync.capture_manifest import (
    RECOVERY_HEADER,
    verify_coverage_ticket,
    valid_retry_handle,
)
from utils.sync.lanes import SyncLane
from utils.sync import legacy_dark, stage as sync_stage

from utils.sync import batch_census, cap_hold_redrive, stuck_people

logger = logging.getLogger(__name__)

_V1_DEPRECATION_HEADERS = {'Deprecation': 'true', 'Link': '</v2/sync-local-files>; rel="successor-version"'}

router = APIRouter(route_class=MultipartMaxPartSizeRoute, dependencies=[Depends(sync_stage.require_http_stage)])
router.include_router(coverage_router)
router.include_router(shared_receipt_http.router)
router.include_router(owner_cancel_router)
router.include_router(audio_resend_router)  # Before ``/v2/sync-local-files/{job_id}``, which would match it.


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
    token = set_request_deadline(budget.deadline - time.monotonic())
    try:
        yield budget
    finally:
        reset_request_deadline(token)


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
        ages = await batch_census.hourly_waiting_ages()
        if ages['outcome'] != 'already_run':  # One people count per hour, on the same fleet-wide claim.
            ages['people'] = await stuck_people.measure()
        return JSONResponse(status_code=200, content=ages)
    return JSONResponse(status_code=200, content=await batch_census.snapshot())
