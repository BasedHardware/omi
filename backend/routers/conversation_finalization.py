"""Protected Cloud Tasks worker for durable listen conversation finalization."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from utils.llm.finalization_notes_operation import finalization_notes_operation
from utils.enrichment.retry_reason import expected_retry_reason
from fastapi.responses import JSONResponse

from config.conversation_processing_retry import TRANSIENT_PROCESSING_FAILURE, finalization_attempt_is_terminal
from config.listen_finalization import durable_attempt_cap_enabled as _durable_attempt_cap_enabled

from models.finalization_owner import REFUSAL as FINALIZATION_OWNER_REFUSAL, python_owns_finalization
from database import conversation_finalization_jobs as jobs_db
from utils.other.firestore_transient import is_firestore_transient
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.sync_jobs import release_job_run_lock, try_acquire_job_run_lock
from services.conversation_finalization import (
    final_attempt_failed,
    get_listen_finalization_tasks_max_attempts_for_worker,
)
from utils.cloud_tasks import verify_listen_finalization_cloud_tasks_oidc
from utils.account_cutover.access import should_skip_background_account_mutation
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations import quiet_finalization
from utils.conversations.finalization_failure import classify_finalization_failure
from utils.conversations.processing_trigger import ProcessingTrigger, trigger_for_finalization_job
from utils.conversations.processing_retry import processing_failure_code
from utils.conversations.recovery import RecoveryStructureUnavailableError, recovery_minimum_terminal_enabled
from utils.conversations.finalizer import (
    ConversationFinalizationDisposition,
    ConversationFinalizationError,
    ServerBatchArchiveNotClosed,
    finalize_persisted_conversation,
)
from utils.executors import db_executor, postprocess_executor, run_blocking
from utils.llm.gateway_error_contract import byok_failure_class_of
from utils.metrics import LISTEN_FINALIZATION_RETRIES_TOTAL
from utils.observability.journeys import (
    record_capture_finalization_terminal,
    record_conversation_finalization_client_terminal,
)
from utils.observability.finalization import finalization_diagnostic_id
from utils.observability.reasons import RetryReason
from utils.workers.retry import retry_response

logger = logging.getLogger(__name__)

router = APIRouter()


def _parse_task_payload(payload: Any) -> tuple[str, int] | None:
    """Accept exactly the opaque durable task schema, never credential fields."""
    if not isinstance(payload, dict) or set(payload) != {'job_id', 'dispatch_generation'}:
        return None
    job_id = payload.get('job_id')
    generation = payload.get('dispatch_generation')
    if not isinstance(job_id, str) or not job_id or len(job_id) > 128:
        return None
    if not isinstance(generation, int) or isinstance(generation, bool) or generation < 1:
        return None
    return job_id, generation


def _this_attempt(task_retry_count: int, failed_attempts: int) -> int:
    # Cloud Tasks resets its retry header when reconciliation issues a new
    # dispatch generation. The job's failed-processing count survives that
    # handoff and is the authoritative budget (as on the pusher path).
    return max(task_retry_count, failed_attempts) + 1


def _integration_delivery_is_final(task_retry_count: int, failed_attempts: int) -> bool:
    """Whether a failed app delivery on this attempt would dead-letter the job.

    A retryable delivery failure classifies as transient, so the same rule
    `_retry_or_dead_letter` applies tells the fanout to drop it instead.
    """
    return finalization_attempt_is_terminal(
        _this_attempt(task_retry_count, failed_attempts),
        get_listen_finalization_tasks_max_attempts_for_worker(),
        TRANSIENT_PROCESSING_FAILURE,
    )


async def _drop_privacy_refusal(
    error: BatchPrivacyBlocked, job_id: str, dispatch_generation: int, lease_epoch: int, job: dict[str, Any]
) -> JSONResponse:
    # Honor the existing decision for this delivery. The policy
    # check owns its freshness window, so do not retry a refusal.
    completed = await run_blocking(
        db_executor,
        jobs_db.mark_finalization_fenced,
        job_id,
        dispatch_generation,
        lease_epoch,
        privacy_reason=error.reason,
    )
    if not completed:
        return JSONResponse(status_code=409, content={'status': 'completion_conflict'})
    logger.warning(
        'listen finalization dropped job_hash=%s dispatch_generation=%s failure=%s reason=%s',
        finalization_diagnostic_id(job_id),
        dispatch_generation,
        jobs_db.BATCH_PRIVACY_BLOCKED,
        error.reason.value,
    )
    delivered = job.get('fanout_status') == 'completed'
    record_capture_finalization_terminal('success' if delivered else 'stale', job.get('created_at'))
    record_conversation_finalization_client_terminal('success' if delivered else 'cancelled', job)
    return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': jobs_db.BATCH_PRIVACY_BLOCKED})


async def _retry_or_dead_letter(
    job_id: str,
    dispatch_generation: int,
    lease_epoch: int,
    task_retry_count: int,
    failed_attempts: int,
    reason: str,
) -> str:
    """Record a task failure; return the durable disposition of this delivery.

    ``'dead_letter'`` (terminal), ``'requeued'`` (the one delayed budget
    requeue was granted; the exhausted task must still be ACKed or Cloud Tasks
    would redeliver it into the parked row), or ``'conflict'``/``'retryable'``
    (this delivery stays retryable).
    """
    max_attempts = get_listen_finalization_tasks_max_attempts_for_worker()
    this_attempt = _this_attempt(task_retry_count, failed_attempts)
    if finalization_attempt_is_terminal(this_attempt, max_attempts, reason):
        return await run_blocking(
            db_executor,
            final_attempt_failed,
            job_id,
            dispatch_generation,
            lease_epoch,
            this_attempt,
            failure_code=reason,
        )

    await run_blocking(
        db_executor,
        jobs_db.mark_finalization_retryable,
        job_id,
        dispatch_generation,
        lease_epoch,
        reason,
    )
    LISTEN_FINALIZATION_RETRIES_TOTAL.inc()
    return 'retryable'


async def _terminalize_oversized_finalization_job(
    job: dict[str, Any],
    job_id: str,
    dispatch_generation: int,
    claimed_lease_epoch: int,
    this_attempt: int,
) -> JSONResponse:
    """Close a durable finalization job whose conversation hit Firestore's 1 MiB ceiling."""
    if job.get('fanout_status') == 'completed':
        completed = await run_blocking(
            db_executor,
            jobs_db.mark_finalization_completed,
            job_id,
            dispatch_generation,
            claimed_lease_epoch,
        )
        if not completed:
            return JSONResponse(status_code=409, content={'status': 'completion_conflict'})
        record_capture_finalization_terminal('success', job.get('created_at'))
        record_conversation_finalization_client_terminal('success', job)
        return JSONResponse(status_code=200, content={'status': 'done'})
    disposition = await run_blocking(
        db_executor,
        final_attempt_failed,
        job_id,
        dispatch_generation,
        claimed_lease_epoch,
        this_attempt,
        failure_code='document_size_limit',
    )
    if disposition == 'dead_letter':
        logger.warning(
            'listen finalization document size limit terminal job_hash=%s dispatch_generation=%s',
            finalization_diagnostic_id(job_id),
            dispatch_generation,
        )
        return JSONResponse(status_code=200, content={'status': 'dead_letter'})
    if disposition == 'requeued':
        return JSONResponse(status_code=200, content={'status': 'delayed_requeue'})
    return JSONResponse(status_code=409, content={'status': 'completion_conflict'})


@router.post('/v1/conversation-finalization-jobs/run', include_in_schema=False)
async def run_listen_finalization_job(
    request: Request,
    task_retry_count: int = Depends(verify_listen_finalization_cloud_tasks_oidc),
):
    try:
        payload = await request.json()
    except Exception:
        payload = None
    if isinstance(payload, dict) and payload.get('kind') == 'sync_reprocess':
        # The same OIDC identity owns both durable queues. This preserves the
        # existing outbox protocol for listen/pusher hosts without sync bindings.
        from utils.batch_pipeline.enrichment import run_enrichment

        if set(payload) != {'kind', 'key', 'task_token'}:
            return JSONResponse(status_code=400, content={'status': 'invalid_enrichment_task'})
        try:
            executor = postprocess_executor
            status = await run_blocking(executor, run_enrichment, payload['key'], payload['task_token'])
            if status == 'busy':
                logger.info('event=conversation_finalization_sync_reprocess outcome=busy')
                return JSONResponse(status_code=409, content={'status': status})
            return JSONResponse(status_code=200, content={'status': status})
        except (ValueError, TypeError):
            return JSONResponse(status_code=400, content={'status': 'invalid_enrichment_task'})
        except Exception as error:
            # Same mapping as routers.enrichment.enrichment_response: an expected retry (for example a
            # first summary whose callback is still pending) answers 409; only an unexpected failure is 500.
            # Never 503 (contract (d)): Cloud Tasks system-throttles the whole queue on it.
            if is_firestore_transient(error):
                return retry_response(RetryReason.DEPENDENCY_WARMING)
            reason = expected_retry_reason(error)
            if reason is None:
                logger.error(
                    'event=conversation_finalization_sync_reprocess outcome=retry retry_class=unexpected '
                    'exception_type=%s',
                    type(error).__name__,
                )
                return JSONResponse(status_code=500, content={'status': 'retry'})
            logger.warning('event=conversation_finalization_sync_reprocess outcome=retry retry_class=%s', reason)
            return retry_response(RetryReason(reason))
    parsed = _parse_task_payload(payload)
    if parsed is None:
        logger.warning('listen finalization handler dropped invalid opaque task payload')
        return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': 'invalid_payload'})

    job_id, dispatch_generation = parsed
    if job_id.startswith('merge-'):
        status = await lifecycle_service.merge_jobs.run(job_id, dispatch_generation)
        if status == 'account_pending_deletion':
            return retry_response(RetryReason.PERSISTENCE_FENCED)
        return JSONResponse(status_code=200, content={'status': status})
    if job_id.startswith('quiet-'):
        status = await run_blocking(db_executor, quiet_finalization.run, job_id, dispatch_generation)
        if status == 'storage_unavailable':
            return retry_response(RetryReason.DEPENDENCY_WARMING)
        if status == 'account_pending_deletion':
            return retry_response(RetryReason.PERSISTENCE_FENCED)
        return JSONResponse(status_code=200, content={'status': status})
    # Read the owner and marker before admitting a lease. The transaction in
    # claim_finalization_job repeats this fence to close the race with deletion.
    pending_job = await run_blocking(db_executor, jobs_db.get_finalization_job, job_id)
    if pending_job is not None and not python_owns_finalization(pending_job):
        return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': FINALIZATION_OWNER_REFUSAL})
    if pending_job and isinstance(pending_job.get('uid'), str):
        if await run_blocking(db_executor, account_deletion_blocks_user_work, pending_job['uid']):
            return retry_response(RetryReason.PERSISTENCE_FENCED)
    from utils.conversations.demand_processing import admit

    if not await run_blocking(db_executor, admit, job_id, token=dispatch_generation):
        return JSONResponse(status_code=200, content={'status': 'priority_wait'})
    lock_key = f'listen-finalization:{job_id}'
    lock_token = await run_blocking(db_executor, try_acquire_job_run_lock, lock_key)
    if not lock_token:
        return JSONResponse(status_code=409, content={'status': 'locked'})

    release_lock = True
    claimed_lease_epoch: int | None = None
    failed_attempts = 0
    job: dict[str, Any] | None = None
    try:
        claim = await run_blocking(
            db_executor,
            jobs_db.claim_finalization_job,
            job_id,
            dispatch_generation,
            count_worker_claim=True,
        )
        claim_status = claim['status']
        if claim_status == 'completed':
            return JSONResponse(status_code=200, content={'status': 'acked', 'job_status': 'completed'})
        if claim_status == 'leased':
            return JSONResponse(status_code=409, content={'status': claim_status})
        if claim_status == 'account_pending_deletion':
            return retry_response(RetryReason.PERSISTENCE_FENCED)
        if claim_status == 'stale_generation':
            # The reconciler has already enqueued the newer generation. An old
            # named task is no longer actionable and must be acknowledged so
            # Cloud Tasks does not retry this permanently fenced payload.
            logger.info(
                'listen finalization stale generation task acknowledged job=%s dispatch_generation=%s',
                job_id,
                dispatch_generation,
            )
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': claim_status})
        if claim_status != 'claimed':
            return JSONResponse(status_code=200, content={'status': 'dropped', 'reason': claim_status})
        claimed_lease_epoch = claim['lease_epoch']
        failed_attempts = int(claim.get('attempt_count') or 0) if _durable_attempt_cap_enabled() else 0
        if claimed_lease_epoch is None:
            logger.error('listen finalization claim returned no lease epoch job=%s', job_id)
            return JSONResponse(status_code=500, content={'status': 'retry'})

        job = await run_blocking(db_executor, jobs_db.get_finalization_job, job_id)
        if not job or not isinstance(job.get('uid'), str) or not isinstance(job.get('conversation_id'), str):
            disposition = await _retry_or_dead_letter(
                job_id, dispatch_generation, claimed_lease_epoch, task_retry_count, failed_attempts, 'invalid_job'
            )
            if disposition == 'dead_letter':
                logger.error(
                    'listen finalization final attempt failed job_hash=%s error=invalid_job',
                    finalization_diagnostic_id(job_id),
                )
                return JSONResponse(status_code=200, content={'status': 'dead_letter'})
            if disposition == 'requeued':
                return JSONResponse(status_code=200, content={'status': 'delayed_requeue'})
            return JSONResponse(status_code=500, content={'status': 'retry'})

        if await run_blocking(db_executor, should_skip_background_account_mutation, job['uid']):
            # Prequeued finalization must not mutate migrating/new accounts.
            completed = await run_blocking(
                db_executor,
                lifecycle_service.complete_fenced_finalization,
                job_id,
                dispatch_generation,
                claimed_lease_epoch,
            )
            if not completed:
                return JSONResponse(status_code=409, content={'status': 'completion_conflict'})
            record_capture_finalization_terminal('stale', job.get('created_at'))
            record_conversation_finalization_client_terminal('cancelled', job)
            return JSONResponse(status_code=200, content={'status': 'skipped', 'reason': 'account_cutover'})

        # A killed worker cannot record its failure. Its fenced claim still
        # consumed a durable slot, so close an already exhausted generation
        # before paying for another processing attempt.
        if (
            _durable_attempt_cap_enabled()
            and failed_attempts >= get_listen_finalization_tasks_max_attempts_for_worker()
        ):
            if job.get('fanout_status') == 'completed':
                completed = await run_blocking(
                    db_executor, jobs_db.mark_finalization_completed, job_id, dispatch_generation, claimed_lease_epoch
                )
                if not completed:
                    return JSONResponse(status_code=409, content={'status': 'completion_conflict'})
                record_capture_finalization_terminal('success', job.get('created_at'))
                record_conversation_finalization_client_terminal('success', job)
                logger.info(
                    'listen finalization completed committed fanout job_hash=%s', finalization_diagnostic_id(job_id)
                )
                return JSONResponse(status_code=200, content={'status': 'done'})
            disposition = await run_blocking(
                db_executor, final_attempt_failed, job_id, dispatch_generation, claimed_lease_epoch, failed_attempts
            )
            if disposition == 'dead_letter':
                logger.error(
                    'listen finalization attempt budget exhausted job_hash=%s failed_attempts=%s',
                    finalization_diagnostic_id(job_id),
                    failed_attempts,
                )
                return JSONResponse(status_code=200, content={'status': 'dead_letter'})
            if disposition == 'requeued':
                # ACK the exhausted delivery so Cloud Tasks stops redelivering
                # it into the parked row; the delay bounds system retries only.
                return JSONResponse(status_code=200, content={'status': 'delayed_requeue'})
            return JSONResponse(status_code=409, content={'status': 'completion_conflict'})

        try:
            trigger = trigger_for_finalization_job(job)
            with finalization_notes_operation(job_id, job.get('notes_gateway_protocol'), job.get('created_at')):
                disposition = await finalize_persisted_conversation(
                    job['uid'],
                    job['conversation_id'],
                    finalization_job_id=job_id,
                    dispatch_generation=dispatch_generation,
                    lease_epoch=claimed_lease_epoch,
                    trigger=trigger,
                    selfheal_pilot_id=job.get('selfheal_pilot_id'),
                    background_flex_eligible=trigger is ProcessingTrigger.CAPTURE_END,
                    final_attempt=_integration_delivery_is_final(task_retry_count, failed_attempts),
                )
        except ServerBatchArchiveNotClosed:
            yielded = await run_blocking(
                db_executor,
                jobs_db.mark_finalization_retryable,
                job_id,
                dispatch_generation,
                claimed_lease_epoch,
                jobs_db.LIVE_ARCHIVE_UNCOMMITTED,
                count_attempt=False,
            )
            if yielded:
                return JSONResponse(status_code=200, content={'status': 'deferred'})
            return JSONResponse(status_code=409, content={'status': 'completion_conflict'})
        except BatchPrivacyBlocked as error:
            return await _drop_privacy_refusal(error, job_id, dispatch_generation, claimed_lease_epoch, job)
        except ConversationFinalizationError as error:
            if isinstance(error.__cause__, BatchPrivacyBlocked):
                return await _drop_privacy_refusal(
                    error.__cause__, job_id, dispatch_generation, claimed_lease_epoch, job
                )
            if (
                error.__cause__ is not None
                and classify_finalization_failure(error.__cause__, job['conversation_id']).conversation_at_size_limit
            ):
                return await _terminalize_oversized_finalization_job(
                    job,
                    job_id,
                    dispatch_generation,
                    claimed_lease_epoch,
                    _this_attempt(task_retry_count, failed_attempts),
                )
            if recovery_minimum_terminal_enabled() and isinstance(error.__cause__, RecoveryStructureUnavailableError):
                # A completed fanout wins even if its worker failed before
                # acknowledging the job. The lease-fenced transaction also
                # preserves a still-bound conversation as visible transcript.
                if job.get('fanout_status') == 'completed':
                    completed = await run_blocking(
                        db_executor,
                        jobs_db.mark_finalization_completed,
                        job_id,
                        dispatch_generation,
                        claimed_lease_epoch,
                    )
                    if not completed:
                        return JSONResponse(status_code=409, content={'status': 'completion_conflict'})
                    return JSONResponse(status_code=200, content={'status': 'done'})
                disposition = await run_blocking(
                    db_executor,
                    final_attempt_failed,
                    job_id,
                    dispatch_generation,
                    claimed_lease_epoch,
                    max(task_retry_count, failed_attempts) + 1,
                    failure_code='recovery_structure_unavailable',
                )
                if disposition == 'dead_letter':
                    logger.error(
                        'listen finalization recovery minimum terminal job_hash=%s dispatch_generation=%s',
                        finalization_diagnostic_id(job_id),
                        dispatch_generation,
                    )
                    return JSONResponse(status_code=200, content={'status': 'dead_letter'})
                if disposition == 'requeued':
                    return JSONResponse(status_code=200, content={'status': 'delayed_requeue'})
                return JSONResponse(status_code=409, content={'status': 'completion_conflict'})
            failure_code = processing_failure_code(error) if error.code == 'processing_failed' else error.code
            disposition = await _retry_or_dead_letter(
                job_id, dispatch_generation, claimed_lease_epoch, task_retry_count, failed_attempts, failure_code
            )
            if disposition == 'dead_letter':
                # A BYOK provider failure is the user's own account state even at
                # dead-letter terminality; keep it out of severity>=ERROR counts.
                byok_class = byok_failure_class_of(error)
                log = logger.error if byok_class is None else logger.warning
                log(
                    'listen finalization final attempt failed job_hash=%s failure=processing_failed '
                    'byok=%s failure_class=%s',
                    finalization_diagnostic_id(job_id),
                    byok_class is not None,
                    byok_class or 'none',
                )
                return JSONResponse(status_code=200, content={'status': 'dead_letter'})
            if disposition == 'requeued':
                return JSONResponse(status_code=200, content={'status': 'delayed_requeue'})
            return JSONResponse(status_code=500, content={'status': 'retry'})

        if disposition == ConversationFinalizationDisposition.deferred:
            # Acknowledge this delivery: the queued durable job is re-dispatched
            # by reconciliation with a new generation, not a retry-header budget.
            return JSONResponse(status_code=200, content={'status': 'deferred'})
        if disposition == ConversationFinalizationDisposition.fenced:
            completed = await run_blocking(
                db_executor,
                lifecycle_service.complete_fenced_finalization,
                job_id,
                dispatch_generation,
                claimed_lease_epoch,
            )
        else:
            # Discarded is terminal success, just like completed; do not defer or retry it.
            completed = await run_blocking(
                db_executor,
                jobs_db.mark_finalization_completed,
                job_id,
                dispatch_generation,
                claimed_lease_epoch,
            )
        if not completed:
            return JSONResponse(status_code=409, content={'status': 'completion_conflict'})
        accepted_at = job.get('created_at') if job else None
        if disposition == ConversationFinalizationDisposition.fenced:
            record_capture_finalization_terminal('stale', accepted_at)
            record_conversation_finalization_client_terminal('cancelled', job)
        else:
            record_capture_finalization_terminal('success', accepted_at)
            record_conversation_finalization_client_terminal('success', job)
            logger.info('listen finalization completed job_hash=%s', finalization_diagnostic_id(job_id))
        return JSONResponse(status_code=200, content={'status': 'done'})
    except asyncio.CancelledError:
        release_lock = False
        logger.warning('listen finalization handler cancelled job=%s; preserving run lock until TTL', job_id)
        raise
    except Exception as error:
        if (
            claimed_lease_epoch is not None
            and job is not None
            and isinstance(job.get('conversation_id'), str)
            and classify_finalization_failure(error, job['conversation_id']).conversation_at_size_limit
        ):
            try:
                return await _terminalize_oversized_finalization_job(
                    job,
                    job_id,
                    dispatch_generation,
                    claimed_lease_epoch,
                    _this_attempt(task_retry_count, failed_attempts),
                )
            except Exception:
                logger.error(
                    'listen finalization oversized terminal update failed job=%s',
                    job_id,
                )
        logger.warning(
            'listen finalization worker failed stage=handler exception_type=%s job_hash=%s dispatch_generation=%s '
            'reason=worker_failed',
            type(error).__name__,
            finalization_diagnostic_id(job_id),
            dispatch_generation,
        )
        transient = is_firestore_transient(error)
        if claimed_lease_epoch is not None:
            try:
                disposition = await _retry_or_dead_letter(
                    job_id,
                    dispatch_generation,
                    claimed_lease_epoch,
                    task_retry_count,
                    failed_attempts,
                    'worker_failed',
                )
            except Exception:
                logger.error('listen finalization recovery update failed job=%s failure=worker_failed', job_id)
            else:
                if disposition == 'dead_letter':
                    logger.error(
                        'listen finalization final attempt failed job_hash=%s failure=worker_failed',
                        finalization_diagnostic_id(job_id),
                    )
                    return JSONResponse(status_code=200, content={'status': 'dead_letter'})
                if disposition == 'requeued':
                    return JSONResponse(status_code=200, content={'status': 'delayed_requeue'})
                if not transient:
                    return JSONResponse(status_code=500, content={'status': 'retry'})
        if transient:
            return retry_response(RetryReason.DEPENDENCY_WARMING)
        logger.error('listen finalization handler failed job=%s failure=worker_failed', job_id)
        return JSONResponse(status_code=500, content={'status': 'retry'})
    finally:
        if release_lock:
            await run_blocking(db_executor, release_job_run_lock, lock_key, lock_token)
