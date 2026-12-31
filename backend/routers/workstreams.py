"""Thread-behind-a-task APIs; workstream creation is intentionally intent-only."""

import logging
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException

import database.workstreams as workstreams_db
from models.workstream import (
    TaskGoalLinkImportReport,
    TaskGoalLinkImportRequest,
    Workstream,
    WorkstreamUpdate,
)
from routers.canonical_task_access import require_canonical_task_user
from utils.log_sanitizer import sanitize
from utils.task_intelligence.workstream_index import refresh_workstream_association_index

logger = logging.getLogger(__name__)

router = APIRouter()
IdempotencyHeader = Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=256)]
AccountGenerationHeader = Annotated[int, Header(alias='X-Account-Generation', ge=0)]


def _clean_id(id_val: str | None, field_name: str = 'id') -> str:
    cleaned = (id_val or '').strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail=f'{field_name} must not be empty or whitespace')
    return cleaned


def _raise_store_error(exc: Exception) -> NoReturn:
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, workstreams_db.WorkstreamNotFoundError):
        raise HTTPException(status_code=404, detail='Workflow resource not found') from exc
    if isinstance(
        exc,
        (workstreams_db.WorkstreamConflictError, workstreams_db.WorkstreamGenerationMismatchError),
    ):
        raise HTTPException(status_code=409, detail='Workflow operation conflicts with current state') from exc
    # Everything unmapped is a server-side fault and is masked: that includes
    # ValueError/TypeError raised while deserializing a malformed stored document,
    # which must not be reclassified as a client error. Client input is rejected
    # at the edges (Pydantic 422, _clean_id 400, header guards).
    logger.error('Unhandled workstreams error: %s', sanitize(str(exc)), exc_info=True)
    raise HTTPException(status_code=500, detail='An internal server error occurred') from exc


@router.patch('/v1/workstreams/{workstream_id}', tags=['tasks'], response_model=Workstream)
def update_workstream(
    workstream_id: str,
    request: WorkstreamUpdate,
    idempotency_key: IdempotencyHeader,
    account_generation: AccountGenerationHeader,
    uid: str = Depends(require_canonical_task_user),
) -> Workstream:
    clean_workstream_id = _clean_id(workstream_id, 'workstream_id')
    try:
        workstream = workstreams_db.update_workstream(
            uid,
            clean_workstream_id,
            request,
            idempotency_key=idempotency_key,
            account_generation=account_generation,
        )
        refresh_workstream_association_index(uid, workstream.workstream_id)
        return workstream
    except HTTPException:
        raise
    except Exception as exc:
        _raise_store_error(exc)


@router.post('/v1/workflow-migrations/task-goal-links', tags=['tasks'], response_model=TaskGoalLinkImportReport)
def import_task_goal_links(
    request: TaskGoalLinkImportRequest,
    idempotency_key: IdempotencyHeader,
    account_generation: AccountGenerationHeader,
    uid: str = Depends(require_canonical_task_user),
) -> TaskGoalLinkImportReport:
    try:
        return workstreams_db.import_task_goal_links(
            uid,
            request,
            idempotency_key=idempotency_key,
            account_generation=account_generation,
        )
    except HTTPException:
        raise
    except Exception as exc:
        _raise_store_error(exc)


__all__ = ['router']
