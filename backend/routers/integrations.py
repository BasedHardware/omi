from utils.generated_compute import require_generated_compute, generated_compute_configured

# async-blockers: no-import-scope
# async-blockers: no-changed-range-scope  # pre-existing patterns surfaced by type-annotation import changes
from fastapi import APIRouter, Depends, HTTPException
from typing import Any, Callable, List, Literal, cast
from pydantic import BaseModel, Field
from utils.other import endpoints as auth
from utils.llm.gateway_error_contract import (
    BYOK_QUOTA_ERROR_DETAIL,
    BYOK_RATE_LIMIT_ERROR_DETAIL,
    is_byok_quota_error,
    is_byok_rate_limit_gateway_error,
)
from utils.executors import run_blocking, db_executor, llm_executor
import logging

logger = logging.getLogger(__name__)

router = APIRouter()
_auth_module = cast(Any, auth)


class ConnectorSynthesisRequest(BaseModel):
    model_config = {"extra": "forbid"}

    source: Literal['calendar', 'gmail', 'notes']
    items: List[str] = Field(..., min_length=1, max_length=200)
    existing_memories: List[str] = Field(default_factory=list, max_length=200)


class ConnectorSynthesisTask(BaseModel):
    model_config = {"extra": "forbid"}

    description: str
    priority: str = "medium"
    due_at: str = ""


class ConnectorSynthesisResponse(BaseModel):
    model_config = {"extra": "forbid"}

    memories: List[str]
    tasks: List[ConnectorSynthesisTask]
    profile: str = ""


@router.post("/v1/connectors/synthesize", tags=['integrations'], response_model=ConnectorSynthesisResponse)
async def synthesize_connector_data(
    body: ConnectorSynthesisRequest,
    uid: str = Depends(
        cast(Callable[..., str], _auth_module.with_rate_limit(auth.get_current_user_uid, "connectors:synthesize"))
    ),
):
    """Return-only calendar/gmail/notes synthesis through the managed memories feature.

    Does not write Firestore. Desktop connector importers call this instead of building
    their own prompts and inventing memories via Anthropic Haiku chat completions, then
    persist through the normal memory/task write APIs.
    """
    if generated_compute_configured():
        await run_blocking(db_executor, require_generated_compute, uid, 'memories')
    from utils.llm import connector_synthesis

    try:
        synthesis = await run_blocking(
            llm_executor,
            lambda: connector_synthesis.synthesize_connector_items(
                uid,
                body.source,
                body.items,
                existing_memories=body.existing_memories,
            ),
        )
    except Exception as e:
        if is_byok_quota_error(e):
            # The LLM error callback already logged the account-state warning.
            raise HTTPException(status_code=429, detail=BYOK_QUOTA_ERROR_DETAIL) from None
        if not is_byok_rate_limit_gateway_error(e):
            raise
        logger.warning('Connector synthesis halted because the configured BYOK provider is rate limited')
        raise HTTPException(status_code=429, detail=BYOK_RATE_LIMIT_ERROR_DETAIL) from None
    if synthesis is None:
        raise HTTPException(status_code=502, detail="connector_synthesis_failed")
    return ConnectorSynthesisResponse(
        memories=list(synthesis.memories),
        tasks=[
            ConnectorSynthesisTask(description=t.description, priority=t.priority, due_at=t.due_at)
            for t in synthesis.tasks
        ],
        profile=synthesis.profile or "",
    )
