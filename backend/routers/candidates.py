"""Canonical Candidate lifecycle API."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status

import database.candidates as candidates_db
import database.task_intelligence_control as task_control_db
from models.candidate import (
    CandidateResolutionReceipt,
    CandidateResolutionRequest,
)
from utils.other import endpoints as auth
from utils.task_intelligence import candidate_service
from utils.task_intelligence.chat_first_eligibility import resolve_task_intelligence_for_user

router = APIRouter()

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
