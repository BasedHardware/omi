"""Authenticated internal builder/sweep routes; no public or client control plane."""

import asyncio
import logging
import os
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, Field, ValidationInfo, ValidatorFunctionWrapHandler, field_validator
from starlette.responses import JSONResponse

from database import conversations_v3 as store, conversations_v3_leases as leases, early_name_budget
from database.conversation_effect_fence import ConversationEffectSourceChanged
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversation_revisions import SyncConversationPersistenceFenced
from database.conversations_v3_fence import ProcessingPersistenceFenced
from database.firestore_write_probe import count_delivery_writes
from utils.cloud_tasks import verify_cloud_tasks_oidc
from utils.conversations.v3 import (
    Conflict,
    backfill,
    bind_request_log_trace,
    delivery_origin,
    card_trace,
    handoff,
    memory,
    metrics,
    models,
    pass_budget,
    recovery_sweep,
    service,
    triggers,
    wake_attribution,
)
from utils.executors import db_executor, llm_executor, run_blocking
from utils.llm.gateway_client import is_gateway_model_not_found
from utils.observability.fallback import record_fallback
from utils.observability.reasons import RetryReason
from utils.other.firestore_transient import is_firestore_transient
from utils.workers.retry import exhausted_transaction_retry_class, retry_response
from utils.llm.gateway_error_contract import (
    is_retryable_processing_http_exception,
    retryable_provider_failure_http_exception,
)
from config.conversations_v3 import backfill_enabled, live_title_enabled, settle_older_enabled

logger = logging.getLogger(__name__)
router = APIRouter()
_SOURCE_FENCES = (SyncConversationPersistenceFenced, ConversationEffectSourceChanged)
# Accepted only for owners #26771 is on for (ReconcileRequest keeps main's trigger type for everyone else).
SETTLEMENT_DEADLINE: str = 'settlement_deadline'


class ReconcileRequest(BaseModel):
    """A builder task. ``stage`` and ``cid`` can target one summary or outline recovery. ``lane`` routes
    split-queue accounts (utils/conversations/v3/handoff.py). ``finish_landed_at`` carries the
    speech timestamp for a held End's post-commit wake."""

    uid: str = Field(min_length=1, max_length=128, pattern=r'^[^/]+$')
    origin: Literal['sweep'] | None = None
    trigger: Literal['native_manual_ready'] | None = None
    stage: Literal['summary', 'outline_open'] | None = None
    cid: str | None = Field(default=None, min_length=1, max_length=128, pattern=r'^[^/]+$')
    lane: Literal['user'] | None = None
    finish_landed_at: AwareDatetime | None = None
    card_wake_ms: tuple[int, int] | None = None
    c1_cohort: Literal['on', 'passes'] | None = None
    c1_wake_ms: int | None = Field(default=None, ge=0, le=2**63 - 1)

    @field_validator('trigger', mode='wrap')
    @classmethod
    def _settlement_when_enabled(cls, trigger, handler: ValidatorFunctionWrapHandler, info: ValidationInfo):
        # A settlement wake (#26771) is accepted only for an owner it is on for. Anything else, a settlement task
        # queued before the owner left the allowlist included, goes through main's own validation and errors.
        if trigger == SETTLEMENT_DEADLINE and settle_older_enabled(info.data.get('uid')):
            return trigger
        return handler(trigger)


# Cloud Tasks maxAttempts includes the initial delivery. Keep in sync with the queues
# (no maxRetryDuration). Unknown queues have no proven last attempt.
_RECONCILE_ATTEMPTS = {
    'conversations-v3': 10,
    'conversations-v3-summary': 10,
    'conversations-v3-memory': 10,
    'conversations-v3-user': 25,
}


def _observe_final_refusal(request: Request, retry: int, body: ReconcileRequest, reason: str) -> None:
    def record():
        queue = request.headers.get('x-cloudtasks-queuename')
        if queue is None or retry + 1 != _RECONCILE_ATTEMPTS.get(queue):
            return
        task_type = (
            'outline_open'
            if body.stage == 'outline_open'
            else wake_attribution.name_class(request.headers.get('x-cloudtasks-taskname'))
        )
        metrics.FINAL_REFUSALS.labels(task_type, reason).inc()

    metrics.safe_metric(record)


def _refuse(seen: dict, reason: RetryReason):
    seen['refusal'] = reason.value
    return retry_response(reason)


async def chase_recording(uid, cid):
    if not await run_blocking(db_executor, leases.go_chase_allowed, uid, cid):
        return JSONResponse({'status': 'held'})
    result = await _builder_task(ReconcileRequest(uid=uid))
    return JSONResponse(result) if isinstance(result, dict) else result


async def _builder_task(body: ReconcileRequest, seen: dict | None = None):
    seen = {} if seen is None else seen
    if body.stage == 'outline_open':
        if not body.cid:
            raise HTTPException(422, 'Missing outline recovery conversation ID')
        outcome = await service.reconcile(
            body.uid, on_open=True, promote_llm=True, outline_retry=True, conversation_id=body.cid
        )
    elif body.stage == handoff.SUMMARY and body.cid:
        # One conversation's summary, handed off by the task that grouped the account.
        outcome = await service.run_summary_task(body.uid, body.cid)
    elif body.finish_landed_at is not None:
        outcome = await service.reconcile(
            body.uid, lane=body.lane or handoff.BACKGROUND, finish_landed_at=body.finish_landed_at
        )
    elif body.lane == handoff.USER:
        # A user's End on its own queue: group the account, then write that conversation's summary in
        # this task. A busy owner is retried by the queue instead of leaving the End to a later wake.
        outcome = await service.reconcile(body.uid, lane=handoff.USER)
    elif body.trigger == SETTLEMENT_DEADLINE:
        # A held older stretch's settlement deadline (#26771): a background pass the queue retries while the
        # owner is busy, so the deadline is never acknowledged unplanned.
        outcome = await service.reconcile(body.uid, background=True)
    elif body.trigger != 'native_manual_ready':
        seen['outcome'] = await service.reconcile(body.uid, background=True)
        return {'outcome': seen['outcome']}
    else:
        outcome = await service.reconcile(body.uid)
    seen['outcome'] = outcome
    if outcome in ('busy', 'deferred'):
        # Contract (d): a task target answers an expected retry with 409, never 503.
        return _refuse(seen, RetryReason.LOCKED)
    return {'outcome': outcome}


class EarlyNameRequest(BaseModel):
    uid: str = Field(min_length=1, max_length=128, pattern=r'^[^/]+$')
    cid: str = Field(min_length=1, max_length=128, pattern=r'^[^/]+$')
    revision: int = Field(gt=0)
    due: int = Field(gt=0)


@router.post('/v1/conversations-v3/early-name', include_in_schema=False)
async def early_name(body: EarlyNameRequest, _retry: int = Depends(verify_cloud_tasks_oidc)):
    if not live_title_enabled():
        return {}
    metrics.safe_metric(lambda: metrics.EARLY_NAME_TASKS.labels('delivered').inc())
    retried = _retry > 0
    if retried and not await run_blocking(db_executor, early_name_budget.reserve, early_name_budget.TASK_USD):
        metrics.safe_metric(lambda: metrics.EARLY_NAME_TASKS.labels('budget').inc())
        return {}
    args = body.uid, body.cid, [body.revision, body.due]
    try:
        rewrites = await run_blocking(db_executor, early_name_budget.rewrites_allowed)
        claim = await run_blocking(db_executor, store.update_early_name, *args, retry=retried, rewrites=rewrites)
        if claim.get('held'):
            metrics.safe_metric(lambda: metrics.EARLY_NAME_TASKS.labels('rewrite_held').inc())
        elif 'wake' in claim:
            await run_blocking(db_executor, triggers.enqueue_early_name, body.uid, body.cid, claim['wake'])
        elif 'attempt' in claim and live_title_enabled():
            try:
                result = await run_blocking(llm_executor, models.early_name, body.uid, claim['transcript'])
            except Exception as error:
                if is_gateway_model_not_found(error):
                    await run_blocking(
                        db_executor, store.update_early_name, *args, attempt=claim['attempt'], refund=True
                    )
                    return retry_response(RetryReason.DEPENDENCY_WARMING)
                # An ambiguous transport failure may already have been charged.
                metrics.safe_metric(lambda: metrics.EARLY_NAME_TASKS.labels('model_error').inc())
                return {}
            if result and live_title_enabled():
                saved = await run_blocking(
                    db_executor, store.update_early_name, *args, attempt=claim['attempt'], result=result
                )
                if 'delay' in saved:
                    metrics.safe_metric(lambda: metrics.EARLY_NAME_DELAY.observe(saved['delay']))
                    outcome = 'first' if saved['first'] else 'rewrite'
                    metrics.safe_metric(lambda: metrics.EARLY_NAME_TASKS.labels(outcome).inc())
    except Exception as error:
        metrics.safe_metric(lambda: metrics.EARLY_NAME_TASKS.labels('retry').inc())
        if is_firestore_transient(error):
            return retry_response(RetryReason.DEPENDENCY_WARMING)
        raise HTTPException(status_code=500, detail='early_name_unavailable') from None
    return {}


@router.post('/v1/conversations-v3/reconcile', include_in_schema=False)
async def reconcile(body: ReconcileRequest, request: Request, _retry: int = Depends(verify_cloud_tasks_oidc)):
    # SCA-6050 Phase 0: count each delivery by its class, how it was answered, and whether it
    # committed no write, only lease bookkeeping, or work. Observation only; the answer is unchanged.
    seen = {'outcome': 'error'}
    task_name = request.headers.get('x-cloudtasks-taskname')
    with count_delivery_writes() as writes, wake_attribution.delivery(task_name, body.c1_cohort, body.c1_wake_ms):
        try:
            result = await _reconcile(body, request, _retry, seen)
        except Exception as error:
            reason = 'http_error' if isinstance(error, HTTPException) else 'unexpected'
            _observe_final_refusal(request, _retry, body, reason)
            raise
        else:
            if 'refusal' in seen:
                _observe_final_refusal(request, _retry, body, seen['refusal'])
            return result
        finally:
            wake_attribution.delivered(
                task_name,
                seen['outcome'],
                writes,
                outline_open=body.stage == 'outline_open',
                c1_cohort=body.c1_cohort,
            )


async def _continue_now(
    body: ReconcileRequest, request: Request, retry: int, *, hand_back_to_builder: bool = False
) -> bool:
    """Re-create this task after a short unwind delay on the delivering queue, or hand background back to
    ``conversations-v3`` (without ``lane='user'``) when a user-queue delivery yielded after its manual Ends."""
    queue_name = request.headers.get('x-cloudtasks-queuename')
    # Charge the extra delivery to the original cohort. Only the write wake supplies latency.
    payload = body.model_dump(mode='json', exclude_none=True, exclude={'c1_wake_ms'})
    if hand_back_to_builder and queue_name == triggers.queue(handoff.USER):
        queue_name = triggers.queue()
        payload.pop('lane', None)
    try:
        return await run_blocking(
            db_executor,
            triggers.enqueue_continuation,
            body.uid,
            payload,
            queue_name=queue_name,
            task_name=request.headers.get('x-cloudtasks-taskname'),
            retry=retry,
        )
    except Exception as error:
        logger.warning('event=v3_budget_continuation outcome=queue_retry exception_type=%s', type(error).__name__)
        record_fallback(
            component='conversations_v3',
            from_mode='budget_continuation',
            to_mode='queue_retry',
            reason='input_missing' if isinstance(error, ValueError) else 'enqueue_failed',
            outcome='degraded',
        )
        return False


async def _reconcile(body: ReconcileRequest, request: Request, _retry: int, seen: dict):
    budget = None
    try:
        with delivery_origin(body.origin), bind_request_log_trace(dict(request.headers.raw)), card_trace.delivery(
            body.uid, request.headers, _retry, body.card_wake_ms
        ):
            if os.getenv('CONVERSATIONS_V3_PASS_BUDGET', 'on').strip().lower() == 'off':
                return await _builder_task(body, seen)
            with pass_budget.limit() as budget:
                return await _builder_task(body, seen)
    except pass_budget.PassBudgetSpent:
        # Retry the same delivery, preserving an End's lane or a summary's conversation ID.
        # No work is detached: the next delivery starts after this pass unwound its leases.
        seen['outcome'] = 'budget_yield'
        metrics.safe_metric(lambda: metrics.RECONCILES.labels('budget_yield').inc())
        # A pass that settled a summary made progress: re-queue after a short unwind delay instead of
        # waiting for the queue's backoff. A refused name or a failed create keeps the 409 retry.
        if (
            budget is not None
            and budget.progressed
            and await _continue_now(body, request, _retry, hand_back_to_builder=budget.background_continuation)
        ):
            seen['outcome'] = 'continued'
            return {'outcome': 'continued'}
        return _refuse(seen, RetryReason.POLICY_DEFER)
    except Exception as error:
        # Keep the shared boundary's metric, but adapt its mobile 503 contract
        # to the task-target 409 contract; Cloud Tasks ignores Retry-After.
        if isinstance(error, HTTPException):
            if is_retryable_processing_http_exception(error):
                seen['outcome'] = 'retry'
                return _refuse(seen, RetryReason.DEPENDENCY_WARMING)
            raise
        if is_firestore_transient(error):
            seen['outcome'] = 'retry'
            return _refuse(seen, RetryReason.DEPENDENCY_WARMING)
        if service.reconcile_retry_response_enabled():
            if isinstance(error, ConversationMarkersUnavailable):
                seen['outcome'] = 'retry'
                return _refuse(seen, RetryReason.DEPENDENCY_WARMING)
            retry_class = exhausted_transaction_retry_class(error)
            reason = RetryReason.DEPENDENCY_WARMING
            if isinstance(error, ProcessingPersistenceFenced):
                retry_class = 'v3_processing_not_completed'
                reason = RetryReason.PERSISTENCE_FENCED
            elif isinstance(error, _SOURCE_FENCES) or (
                isinstance(error, Conflict) and str(error) == 'processing_source_changed'
            ):
                retry_class = 'processing_source_changed'
                reason = RetryReason.PERSISTENCE_FENCED
            if retry_class is not None:
                metrics.RACES.labels(retry_class).inc()
                seen['outcome'] = 'retry'
                return _refuse(seen, reason)
        # Classify and record provider faults with the shared adapter, then use
        # the contract-(d) response shape for this Cloud Tasks target.
        retryable = retryable_provider_failure_http_exception(error, route='conversations_v3_reconcile')
        if retryable is None:
            raise
        seen['outcome'] = 'retry'
        return _refuse(seen, RetryReason.DEPENDENCY_WARMING)


class MemoryRequest(BaseModel):
    uid: str = Field(min_length=1, max_length=128, pattern=r'^[^/]+$')
    cid: str | None = Field(default=None, min_length=1, max_length=128, pattern=r'^[^/]+$')


@router.post('/v1/conversations-v3/memory', include_in_schema=False)
async def extract_memory(body: MemoryRequest, request: Request, _retry: int = Depends(verify_cloud_tasks_oidc)):
    """Drain the owner's owed memory extractions, including legacy conversation tasks.

    Its own route on purpose: a revision without it answers 404 and the queue retries the task on a
    revision that has it, instead of an older handler acknowledging work it cannot do.
    """
    try:
        with bind_request_log_trace(dict(request.headers.raw)):
            outcome = await memory.run_task(body.uid, body.cid)
    except pass_budget.PassBudgetSpent:
        return retry_response(RetryReason.POLICY_DEFER)
    except ConversationMarkersUnavailable:
        if not service.reconcile_retry_response_enabled():
            raise
        return retry_response(RetryReason.DEPENDENCY_WARMING)
    except _SOURCE_FENCES:
        metrics.safe_metric(lambda: metrics.RACES.labels('processing_source_changed').inc())
        return retry_response(RetryReason.PERSISTENCE_FENCED)
    except Exception as error:
        # Contract (d): a task target answers an expected retry with 409, never 503. Cloud Tasks
        # slows the whole queue's dispatch rate on 503, so a provider fault or a busy owner must
        # not throttle every other owner's memory work. An already-typed provider 503 was counted
        # at the composition boundary; translate it without recording the failure twice.
        if isinstance(error, HTTPException):
            if is_retryable_processing_http_exception(error):
                return retry_response(RetryReason.DEPENDENCY_WARMING)
            raise
        retryable = retryable_provider_failure_http_exception(error, route='conversations_v3_memory')
        if retryable is None:
            raise
        return retry_response(RetryReason.DEPENDENCY_WARMING)
    if outcome in ('lock', 'claim'):
        metrics.safe_metric(lambda: metrics.MEMORY_BUSY.labels(outcome).inc())
        return retry_response(RetryReason.LOCKED)
    return {'outcome': outcome}


async def _start_planned():
    try:
        async with asyncio.timeout(recovery_sweep.BACKFILL_SECONDS):
            return await backfill.start_planned()
    except TimeoutError as error:
        recovery_sweep.failure('backfill', error)
        raise service.SweepIncomplete('v3 planned backfills timed out') from error


@router.post('/v1/conversations-v3/sweep', include_in_schema=False)
async def sweep(_retry: int = Depends(verify_cloud_tasks_oidc)):
    try:
        enqueued = await service.sweep()
    except service.SweepIncomplete:
        # Planned backfills still get their turn; the scheduler still sees the failure.
        await _start_planned()
        raise
    return {'enqueued': enqueued, 'backfill_started': await _start_planned()}


@router.post('/v1/conversations-v3/sweep-transcript-parts', include_in_schema=False)
async def sweep_transcript_parts(_retry: int = Depends(verify_cloud_tasks_oidc)):
    await recovery_sweep.sweep_transcript_parts()
    return {'outcome': 'finished'}


class BackfillRequest(BaseModel):
    uid: str = Field(min_length=1, max_length=128, pattern=r'^[^/]+$')
    run_id: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9-]+$')
    partition: int = Field(ge=0, le=10000)
    phase: Literal['derive', 'drain'] = 'derive'


@router.post('/v1/conversations-v3/backfill', include_in_schema=False)
async def run_backfill(body: BackfillRequest, _retry: int = Depends(verify_cloud_tasks_oidc)):
    """One step of an operator-planned per-owner run; nothing reaches this without a ledger entry."""
    if not backfill_enabled():
        raise HTTPException(404, 'Backfill is disabled')
    try:
        return await backfill.run_step(body.uid, body.run_id, body.partition, body.phase)
    except backfill.BackfillRetry:
        return retry_response(RetryReason.LOCKED)
    except Exception as error:
        # An already-typed provider 503 has been counted at the composition
        # boundary; translate it without recording the same failure twice.
        if isinstance(error, HTTPException):
            if is_retryable_processing_http_exception(error):
                return retry_response(RetryReason.DEPENDENCY_WARMING)
            raise
        retryable = retryable_provider_failure_http_exception(error, route='conversations_v3_backfill')
        if retryable is None:
            raise
        return retry_response(RetryReason.DEPENDENCY_WARMING)


@router.post('/v1/conversations-v3/legacy-users', include_in_schema=False)
async def legacy_users(_retry: int = Depends(verify_cloud_tasks_oidc)):
    return await service.measure_legacy_users()
