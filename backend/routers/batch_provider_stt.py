"""Batch provider-STT route ``POST /v2/batch-pipeline/provider-stt/run`` (contracts (a), (d)).

A Cloud Tasks wake ``pst-{row_id}-{wake_token}`` for one ``provider_stt`` outbox row. The row is the only state.
Responses follow contract (d): 200 for every consumed delivery, 409 ``retry`` for expected retries, 400 for a
malformed task, 500 only for an unexpected exception. Never 429 or 503.

Mounted once in ``main.py`` by lane 1 after #22388's ``main.py`` edit reaches integration.
"""

import os
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from config import batch_pipeline_ambient as ambient
from config.batch_pipeline import merge_head_wait_seconds, provider_merge_membership_enabled
from database.firestore_transaction_retry import transaction_retry_deadline_scope
from database.outbox import Outbox, OutboxKind, outbox_for
from utils.batch_pipeline.provider_drain import OwnerDrainCoalescer
from utils.batch_pipeline.provider_stt import ProviderSttConsumer
from utils.batch_pipeline.serving import serving_for_stage
from utils.db_preflight import DbPreflightExpired, db_preflight_budget
from utils.executors import batch_serving_executor, db_executor, provider_stt_executor, run_blocking
from utils.observability.reasons import RetryReason
from utils.sync.stage import current_stage
from utils.workers.consumer import Result, http_response, run_push, run_push_async

from utils.workers.retry import firestore_retry_reason, retry_response

ROUTE = '/v2/batch-pipeline/provider-stt/run'
_BOUNDED_ID = 128
# Leave time before the 600s POST cutoff for an attempt already in flight.
_TRANSACTION_RETRY_WINDOW_SECONDS = 480.0


def verify_provider_stt_task(request: Request) -> int:
    from utils.cloud_tasks import verify_configured_cloud_tasks_oidc

    audience = (
        os.getenv('PROVIDER_STT_TASKS_OIDC_AUDIENCE', '').strip()
        or os.getenv('PROVIDER_STT_TASKS_HANDLER_URL', '').strip()
    )
    return verify_configured_cloud_tasks_oidc(
        request, audience=audience, invoker_sa=os.getenv('SYNC_TASKS_INVOKER_SA', '').strip()
    )


router = APIRouter()


def _bounded(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= _BOUNDED_ID and '/' not in value


def _malformed() -> JSONResponse:
    return JSONResponse(status_code=400, content={'status': 'malformed'})


def run_delivery(
    row_id: str, wake_token: str, *, consumer: ProviderSttConsumer | None = None, outbox: Outbox | None = None
) -> Result:
    return run_push(
        consumer or ProviderSttConsumer(),
        outbox or outbox_for(OutboxKind.PROVIDER_STT),
        row_id,
        wake_token,
        now=time.time(),
    )


async def _run_sync(fn, *args, **kwargs):
    return await run_blocking(provider_stt_executor(), fn, *args, **kwargs)


async def _drain_owner(owner_id: str) -> bool:
    service = await run_blocking(batch_serving_executor(), serving_for_stage, current_stage())
    await service.drain_settled_async(owner_id)
    due = service.merge.wait_due(owner_id)
    return due is not None and due <= time.time() + ambient.HEAD_WAIT_SECONDS


# Per process; created on first use so importing this router constructs nothing.
_owner_drains: OwnerDrainCoalescer | None = None


def wake_owner_merge(owner_id: str) -> None:
    """The settled-unit hook: one coalesced ordered-merge drain for the owner (kill-switched)."""
    global _owner_drains
    if not provider_merge_membership_enabled():
        return
    if _owner_drains is None:
        fast = ambient.fast_merge()
        _owner_drains = OwnerDrainCoalescer(
            _drain_owner,
            head_wait=merge_head_wait_seconds,
            retry_delays=(ambient.HEAD_WAIT_SECONDS,) if fast else (),
            wake_on_settle=fast,
            fold_settle=fast,
        )
    _owner_drains.request(owner_id)


def pump_gpu_overflow(stage) -> None:
    """After a delivery: move the oldest GPU units past the overflow threshold into free vendor slots."""
    from utils.batch_pipeline.overflow_pump import maybe_pump

    maybe_pump(stage.protocol.store)


async def run_delivery_async(
    row_id: str, wake_token: str, *, consumer: ProviderSttConsumer | None = None, outbox: Outbox | None = None
) -> Result:
    """The serving delivery: store/GCS/VAD work on the provider executor, the vendor call awaited on the
    event loop (Velma batch is synchronous-only, so its open request must not hold a thread)."""
    if outbox is None:
        # The vendor privacy check needs a DB worker after protocol.start records
        # a paid intent. Check that pool while resolving the outbox, before claim.
        async with db_preflight_budget():
            outbox = await run_blocking(db_executor, outbox_for, OutboxKind.PROVIDER_STT)
    return await run_push_async(
        consumer or ProviderSttConsumer(settled=wake_owner_merge, pump=pump_gpu_overflow),
        outbox,
        row_id,
        wake_token,
        now=time.time(),
        run_sync=_run_sync,
    )


@router.post(ROUTE, include_in_schema=False)
async def run_provider_stt(request: Request, _retry_count: int = Depends(verify_provider_stt_task)):
    try:
        body = await request.json()
    except ValueError:
        return _malformed()
    if (
        not isinstance(body, dict)
        or set(body) != {'kind', 'row_id', 'wake_token'}
        or body['kind'] != OutboxKind.PROVIDER_STT.value
        or not _bounded(body['row_id'])
        or not _bounded(body['wake_token'])
    ):
        return _malformed()
    try:
        with transaction_retry_deadline_scope(time.monotonic() + _TRANSACTION_RETRY_WINDOW_SECONDS):
            return http_response(await run_delivery_async(body['row_id'], body['wake_token']))
    except DbPreflightExpired:
        return retry_response(RetryReason.DEPENDENCY_WARMING)
    except Exception as error:
        reason = firestore_retry_reason(error)
        if reason is None:
            raise
        return retry_response(reason)
