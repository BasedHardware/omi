"""Private pushd entry point for realtime app integrations.

Accepted work stays in Python: the legacy app catalogue, webhook processing,
proactive processor and user-facing sinks remain behind this handler.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from database import pushd_app_integration_claims as claims
from database.account_deletion_marker import account_deletion_blocks_user_work
from utils.cloud_tasks import verify_configured_cloud_tasks_oidc
from utils.app_integrations import trigger_realtime_integrations
from utils.executors import db_executor, run_blocking, start_background_task
from utils.journey_metrics_contract import bounded_client_kind

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_BODY_BYTES = (4 * 1024 * 1024) + 4096
MAX_ACTIVE_PER_PROCESS = 24
_slots = threading.BoundedSemaphore(MAX_ACTIVE_PER_PROCESS)

_LEGACY_INVOKER_ENV = (
    'SYNC_TASKS_INVOKER_SA',
    'LISTEN_FINALIZATION_TASKS_INVOKER_SA',
    'ENRICHMENT_TASKS_INVOKER_SA',
    'PIPELINE_LEDGER_CENSUS_INVOKER_SA',
    'FRONTEND_INVOKER_SA',
    'PUBLIC_SHARED_CONVERSATION_CHAT_FRONTEND_INVOKER_SA',
    'PLAY_RECONCILE_INVOKER_SA',
    'COMMITMENT_FOLLOWUP_TASKS_INVOKER_SA',
)


class RealtimeIntegrationsRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    request_id: str = Field(min_length=1, max_length=128)
    uid: str = Field(min_length=1, max_length=128)
    client_kind: str = Field(default='unknown', max_length=32)
    conversation_id: str | None = Field(default=None, max_length=256)
    segments: list[dict[str, Any]] = Field(max_length=256)


def app_integrations_enabled() -> bool:
    return os.getenv('PUSHD_APP_INTEGRATIONS_ENABLED', 'false').strip().lower() == 'true'


def validate_pushd_app_integrations_config() -> None:
    """Validate the dedicated caller identity when the private route is enabled."""
    if not app_integrations_enabled():
        return
    audience = os.getenv('PUSHD_APP_INTEGRATIONS_AUDIENCE', '').strip()
    caller = os.getenv('PUSHD_APP_INTEGRATIONS_INVOKER_SA', '').strip()
    speaker_caller = os.getenv('PUSHD_SPEAKER_TASKS_INVOKER_SA', '').strip()
    if os.getenv('PUSHD_APP_INTEGRATIONS_AUTHORIZATION_APPROVED', '').strip().lower() != 'true':
        raise RuntimeError('enabled pushd app integrations need authorization approval')
    if os.getenv('PUSHD_APP_INTEGRATIONS_HEADROOM_APPROVED', '').strip().lower() != 'true':
        raise RuntimeError('enabled pushd app integrations need backend-sync headroom approval')
    if os.getenv('PUSHD_APP_INTEGRATIONS_RETENTION_APPROVED', '').strip().lower() != 'true':
        raise RuntimeError('enabled pushd app integrations need durable owner-record retention approval')
    if not audience or not caller:
        raise RuntimeError('enabled pushd app integrations need a dedicated OIDC audience and invoker service account')
    if speaker_caller and speaker_caller == caller:
        raise RuntimeError('pushd app integrations and speaker tasks need distinct service accounts')
    accepted = {os.getenv(key, '').strip() for key in _LEGACY_INVOKER_ENV}
    accepted.discard('')
    if caller in accepted:
        raise RuntimeError('pushd app integrations service account must be distinct from existing route callers')


def _authorize_pushd_app_integrations(request: Request) -> None:
    if not app_integrations_enabled():
        raise HTTPException(status_code=503, detail='pushd app integrations are disabled')
    audience = os.getenv('PUSHD_APP_INTEGRATIONS_AUDIENCE', '').strip()
    caller = os.getenv('PUSHD_APP_INTEGRATIONS_INVOKER_SA', '').strip()
    if (
        os.getenv('PUSHD_APP_INTEGRATIONS_AUTHORIZATION_APPROVED', '').strip().lower() != 'true'
        or os.getenv('PUSHD_APP_INTEGRATIONS_HEADROOM_APPROVED', '').strip().lower() != 'true'
        or os.getenv('PUSHD_APP_INTEGRATIONS_RETENTION_APPROVED', '').strip().lower() != 'true'
    ):
        raise HTTPException(status_code=503, detail='pushd app integration live gates are closed')
    if not audience or not caller:
        raise HTTPException(status_code=503, detail='pushd app integrations are not configured')
    speaker_caller = os.getenv('PUSHD_SPEAKER_TASKS_INVOKER_SA', '').strip()
    if speaker_caller and speaker_caller == caller:
        raise HTTPException(status_code=503, detail='pushd app integration identity is not isolated')
    if caller in {os.getenv(key, '').strip() for key in _LEGACY_INVOKER_ENV}:
        raise HTTPException(status_code=503, detail='pushd app integration identity is not isolated')
    verify_configured_cloud_tasks_oidc(request, audience=audience, invoker_sa=caller, log_failure=False)


class RequestOwner:
    """Async facade over the Redis lease, with a thread-safe local lost-token signal."""

    def __init__(self, claim: claims.Claim):
        self.claim = claim
        self._lost = threading.Event()
        self._deletion_checked = False
        self._deletion_lock = threading.Lock()

    def check_sync(self) -> None:
        if self._lost.is_set():
            raise claims.AppIntegrationOwnershipLost('app integration request token was lost')
        with self._deletion_lock:
            if not self._deletion_checked:
                claims.check_live(self.claim)
                self._deletion_checked = True
                return
        claims.check_token_live(self.claim)

    async def check(self) -> None:
        await run_blocking(db_executor, self.check_sync)

    def mark_lost(self) -> None:
        self._lost.set()

    def begin_sync(self, effect_id: str) -> bool:
        self.check_sync()
        return claims.begin_effect(self.claim, effect_id, request_checked=True)

    async def begin(self, effect_id: str) -> bool:
        return await run_blocking(db_executor, self.begin_sync, effect_id)

    def finish_sync(self, effect_id: str) -> bool:
        return claims.finish_effect(self.claim, effect_id)

    async def finish(self, effect_id: str) -> bool:
        return await run_blocking(db_executor, self.finish_sync, effect_id)


async def _refresh_lease(owner: RequestOwner) -> None:
    while True:
        await asyncio.sleep(claims.LEASE_SECONDS / 3)
        try:
            refreshed = await run_blocking(db_executor, claims.refresh, owner.claim)
        except Exception:
            refreshed = False
        if not refreshed:
            owner.mark_lost()
            return


async def _read_bounded_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail='request body too large')
    return bytes(body)


def _revalidate_before_claim(uid: str) -> None:
    if account_deletion_blocks_user_work(uid, fresh=True):
        raise HTTPException(status_code=410, detail='account_blocked')


async def _run_accepted(owner: RequestOwner, payload: RealtimeIntegrationsRequest) -> None:
    refresher = start_background_task(_refresh_lease(owner), name='pushd_app_integrations_lease')
    failed = False
    try:
        await owner.check()
        await trigger_realtime_integrations(
            payload.uid,
            payload.segments,
            payload.conversation_id,
            client_kind=bounded_client_kind(payload.client_kind),
            ownership=owner,
        )
    except (claims.AppIntegrationAccountBlocked, claims.AppIntegrationOwnershipLost):
        failed = True
    except Exception as exc:
        failed = True
        logger.warning('pushd app integrations failed error_type=%s', type(exc).__name__)
    finally:
        refresher.cancel()
        await asyncio.gather(refresher, return_exceptions=True)
        try:
            await run_blocking(db_executor, claims.finish_request, owner.claim, failed=failed)
        except Exception:
            logger.warning('pushd app integration terminal record unavailable')
        _slots.release()


async def _admit_accepted(payload: RealtimeIntegrationsRequest) -> dict[str, str] | HTTPException:
    """Own the admission slot until claim setup settles or the worker takes it."""
    slot_owned = True
    claimed = None
    try:
        claimed = await run_blocking(db_executor, claims.claim, payload.uid, payload.request_id)
        if claimed.duplicate:
            return {'outcome': 'duplicate'}

        assert claimed.claim is not None
        durable_claim = await run_blocking(db_executor, claims.register_durable_owner, claimed.claim)
        owner = RequestOwner(durable_claim)
        start_background_task(
            _run_accepted(owner, payload),
            name='pushd_realtime_app_integrations',
        )
        slot_owned = False
        return {'outcome': 'accepted'}
    except claims.AppIntegrationAccountBlocked:
        if claimed is not None and claimed.claim is not None:
            try:
                await run_blocking(db_executor, claims.finish_request, claimed.claim, failed=True)
            except Exception:
                pass
        return HTTPException(status_code=410, detail='account_blocked')
    except HTTPException as exc:
        return exc
    except Exception as exc:
        if claimed is not None and claimed.claim is not None:
            try:
                await run_blocking(db_executor, claims.finish_request, claimed.claim, failed=True)
            except Exception:
                pass
        logger.warning('pushd app integration admission failed error_type=%s', type(exc).__name__)
        return HTTPException(status_code=503, detail='app integration ownership unavailable')
    finally:
        if slot_owned:
            _slots.release()


@router.post('/internal/pushd/realtime-integrations', status_code=202)
async def run_realtime_integrations(
    request: Request,
    _caller: None = Depends(_authorize_pushd_app_integrations),
):
    raw = await _read_bounded_body(request)
    try:
        payload = RealtimeIntegrationsRequest.model_validate_json(raw)
    except (ValidationError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail='invalid pushd app integration request') from exc

    if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/json':
        raise HTTPException(status_code=415, detail='application/json required')
    try:
        await run_blocking(db_executor, _revalidate_before_claim, payload.uid)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail='app integration authorization unavailable') from exc

    if not _slots.acquire(blocking=False):
        raise HTTPException(status_code=503, detail='queue_timeout')
    try:
        admission = start_background_task(
            _admit_accepted(payload),
            name='pushd_realtime_app_integration_admission',
        )
    except Exception as exc:
        _slots.release()
        raise HTTPException(status_code=503, detail='app integration admission unavailable') from exc

    # A disconnected caller must not cancel a submitted claim or owner registration.
    # The tracked admission task retains the permit until it settles or transfers it.
    try:
        outcome = await asyncio.shield(admission)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail='app integration admission unavailable') from exc
    if isinstance(outcome, HTTPException):
        raise outcome
    return outcome
