"""Canonical Candidate lifecycle API."""

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status

import database.candidates as candidates_db
import database.task_intelligence_control as task_control_db
from database.summary_task_links import SummaryTaskConflictError, SummaryTaskNotFoundError
from models.candidate import (
    CandidateAcceptanceRequest,
    CandidateCreate,
    CandidateMigrationReport,
    CandidateMigrationRequest,
    CandidateRecord,
    CandidateResolutionReceipt,
    CandidateResolutionRequest,
    SummaryTaskReference,
)
from models.task_intelligence import TaskWorkflowControl, TaskWorkflowMode
from utils.action_item_visibility import visible_action_items
from utils.other import endpoints as auth
from utils.task_intelligence import candidate_service
from utils.task_intelligence.chat_first_eligibility import resolve_task_intelligence_for_user
from utils.task_intelligence import chat_first_e2e_fixture
from utils.task_intelligence.task_links import TaskLinkValidationError
from utils.task_intelligence.staged_migration import migrate_staged_tasks
from utils.task_intelligence.summary_tasks import prepare_summary_task

router = APIRouter()

IdempotencyHeader = Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=512)]
AccountGenerationHeader = Annotated[int, Header(alias='X-Account-Generation', ge=0)]


def _require_candidate_write_control(uid: str, account_generation: int) -> None:
    control = task_control_db.get_task_workflow_control(uid)
    rollout = resolve_task_intelligence_for_user(
        uid=uid,
        workflow_mode=control.workflow_mode,
        account_generation=control.account_generation,
    )
    if not rollout.intelligence_product_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Not found')
    if control.account_generation != account_generation:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='Account generation mismatch')


def _raise_store_error(exc: candidates_db.CandidateStoreError) -> None:
    if isinstance(exc, candidates_db.CandidateNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Candidate or task not found') from exc
    if isinstance(exc, candidates_db.CandidateGenerationMismatchError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='Account generation mismatch') from exc
    if isinstance(exc, candidates_db.WorkstreamCandidateResolverUnavailableError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


def _require_suggested_rollout(uid: str):
    control = task_control_db.get_task_workflow_control(uid)
    rollout = resolve_task_intelligence_for_user(
        uid=uid,
        workflow_mode=control.workflow_mode,
        account_generation=control.account_generation,
    )
    if not rollout.intelligence_product_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Not found')
    return rollout


@router.post('/v1/candidates', response_model=CandidateRecord, tags=['candidates'])
def create_candidate(
    request: CandidateCreate,
    idempotency_key: IdempotencyHeader,
    account_generation: AccountGenerationHeader,
    uid: str = Depends(auth.get_current_user_uid),
):
    _require_candidate_write_control(uid, account_generation)
    try:
        return candidate_service.create_candidate(
            uid,
            request,
            idempotency_key=idempotency_key,
            account_generation=account_generation,
        )
    except candidates_db.CandidateConflictError as exc:
        # This key can never succeed. Released Mac apps retry a 409 without end and drop the row after three 422s.
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except candidates_db.CandidateStoreError as exc:
        _raise_store_error(exc)


@router.post('/v1/candidates/migrate-staged', response_model=CandidateMigrationReport, tags=['candidates'])
def migrate_staged_candidates(
    request: CandidateMigrationRequest,
    uid: str = Depends(auth.get_current_user_uid),
):
    control = task_control_db.get_task_workflow_control(uid)
    rollout = resolve_task_intelligence_for_user(
        uid=uid,
        workflow_mode=control.workflow_mode,
        account_generation=control.account_generation,
    )
    if not rollout.intelligence_product_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Not found')
    return migrate_staged_tasks(
        uid,
        control.model_copy(update={'workflow_mode': TaskWorkflowMode.read}),
        after_id=request.after_id,
        limit=request.limit,
    )


@router.get('/v1/candidates/control', response_model=TaskWorkflowControl, tags=['candidates'])
def get_candidate_workflow_control(uid: str = Depends(auth.get_current_user_uid)) -> TaskWorkflowControl:
    # The named E2E bundle exercises the real desktop transport failure path,
    # rather than accepting a client-supplied capability override.  This is
    # false for every non-local/offline account and unavailable in production.
    if chat_first_e2e_fixture.is_control_unreachable(uid):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail='Control temporarily unavailable')
    try:
        control = task_control_db.get_task_workflow_control(uid)
    except Exception:
        # This endpoint selects a shell. An unavailable control record must not
        # expose a partial new experience or hide the legacy-safe response.
        return TaskWorkflowControl()

    try:
        rollout = resolve_task_intelligence_for_user(
            uid=uid,
            workflow_mode=control.workflow_mode,
            account_generation=control.account_generation,
        )
    except Exception:
        # Control resolution is intentionally fail-closed: a backend outage or
        # malformed generation fence keeps this user in the existing shell.
        return control.model_copy(
            update={
                'workflow_mode': TaskWorkflowMode.off,
            }
        )

    # Preserve the generation while projecting the server-owned product decision.
    return control.model_copy(
        update={
            'workflow_mode': TaskWorkflowMode.read if rollout.intelligence_product_enabled else TaskWorkflowMode.off
        }
    )


@router.post('/v1/candidates/integrations/drain', tags=['candidates'])
def drain_candidate_integrations(
    account_generation: AccountGenerationHeader,
    limit: int = Query(default=100, ge=1, le=500),
    uid: str = Depends(auth.get_current_user_uid),
) -> dict[str, int]:
    _require_candidate_write_control(uid, account_generation)
    return {
        'scheduled': candidate_service.drain_candidate_integrations(
            uid,
            account_generation=account_generation,
            limit=limit,
        )
    }


@router.post('/v1/candidates/from-conversation', response_model=CandidateRecord, tags=['candidates'])
def prepare_conversation_task_candidate(
    request: SummaryTaskReference,
    account_generation: AccountGenerationHeader,
    idempotency_key: IdempotencyHeader,
    uid: str = Depends(auth.get_current_user_uid),
):
    """Prepare only; the reader must separately accept to materialize a task."""
    _require_candidate_write_control(uid, account_generation)
    try:
        return prepare_summary_task(
            uid,
            request,
            idempotency_key=idempotency_key,
            account_generation=account_generation,
        )
    except SummaryTaskNotFoundError as exc:
        raise HTTPException(status_code=404, detail='Summary action item not found') from exc
    except SummaryTaskConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except candidates_db.CandidateStoreError as exc:
        _raise_store_error(exc)


@router.get('/v1/candidates/{candidate_id}', response_model=CandidateRecord, tags=['candidates'])
def get_candidate(candidate_id: str, uid: str = Depends(auth.get_current_user_uid)):
    rollout = _require_suggested_rollout(uid)
    candidate = candidates_db.get_candidate(uid, candidate_id)
    if candidate is None or candidate.account_generation != rollout.account_generation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Candidate not found')
    if not visible_action_items(uid, [candidate.model_dump(mode='json')], include_evidence=True):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Candidate not found')
    return candidate


@router.post('/v1/candidates/{candidate_id}/accept', response_model=CandidateResolutionReceipt, tags=['candidates'])
def accept_candidate(
    candidate_id: str,
    account_generation: AccountGenerationHeader,
    uid: str = Depends(auth.get_current_user_uid),
    request: Optional[CandidateAcceptanceRequest] = None,
):
    _require_candidate_write_control(uid, account_generation)
    try:
        if request and request.summary_item:
            return candidate_service.accept_candidate(
                uid, candidate_id, account_generation=account_generation, summary_item=request.summary_item
            )
        return candidate_service.accept_candidate(uid, candidate_id, account_generation=account_generation)
    except TaskLinkValidationError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except candidates_db.CandidateStoreError as exc:
        _raise_store_error(exc)


@router.post('/v1/candidates/{candidate_id}/reject', response_model=CandidateResolutionReceipt, tags=['candidates'])
def reject_candidate(
    candidate_id: str,
    request: CandidateResolutionRequest,
    account_generation: AccountGenerationHeader,
    uid: str = Depends(auth.get_current_user_uid),
):
    _require_candidate_write_control(uid, account_generation)
    try:
        return candidate_service.reject_candidate(
            uid,
            candidate_id,
            reason=request.reason,
            account_generation=account_generation,
        )
    except candidates_db.CandidateStoreError as exc:
        _raise_store_error(exc)


@router.post('/v1/candidates/{candidate_id}/expire', response_model=CandidateResolutionReceipt, tags=['candidates'])
def expire_candidate(
    candidate_id: str,
    request: CandidateResolutionRequest,
    account_generation: AccountGenerationHeader,
    uid: str = Depends(auth.get_current_user_uid),
):
    _require_candidate_write_control(uid, account_generation)
    try:
        return candidate_service.expire_candidate(
            uid,
            candidate_id,
            reason=request.reason,
            account_generation=account_generation,
        )
    except candidates_db.CandidateStoreError as exc:
        _raise_store_error(exc)


__all__ = ['router']
