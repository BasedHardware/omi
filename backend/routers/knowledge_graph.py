from utils.generated_compute import generated_compute_allowed, require_generated_compute, generated_compute_configured
import importlib
import logging
import sys
from enum import Enum

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, Field
from typing import List, Dict, Any, Callable, Optional, cast

from database import knowledge_graph as kg_db
from database._client import get_firestore_client
from database.auth import get_user_name
from utils.memory import canonical_graph as canonical_graph_service
from utils.memory.memory_service import MemoryService
from utils.executors import db_executor, llm_executor, run_blocking
from utils.observability.fallback import record_fallback
from utils.other import endpoints as auth

router = APIRouter()
logger = logging.getLogger(__name__)
Payload = Dict[str, Any]
MemoryPayloads = List[Payload]
RebuildKnowledgeGraph = Callable[[str, MemoryPayloads, str], Payload]
RateLimitFactory = Callable[[Any, str], Any]
with_rate_limit: RateLimitFactory = cast(RateLimitFactory, getattr(auth, "with_rate_limit"))
CANONICAL_GRAPH_MUTATION_CONFLICT = (
    "Canonical knowledge graph state is derived from canonical memories and cannot be deleted or rebuilt directly."
)
CANONICAL_GRAPH_STATE_UNVERIFIED = (
    "Knowledge graph state could not be verified right now, so it was left untouched. Please try again."
)


def _knowledge_graph_llm_module() -> Any:
    return sys.modules.get("utils.llm.knowledge_graph") or importlib.import_module("utils.llm.knowledge_graph")


def _run_rebuild_knowledge_graph(uid: str, memories: MemoryPayloads, user_name: str) -> Payload:
    rebuild_knowledge_graph = cast(
        RebuildKnowledgeGraph, getattr(_knowledge_graph_llm_module(), "rebuild_knowledge_graph")
    )
    return rebuild_knowledge_graph(uid, memories, user_name)


class LegacyGraphMutation(str, Enum):
    """Whether the legacy rebuild/delete path may run for this account."""

    ALLOWED = 'allowed'
    #: Derived state exists and owns this graph — the legacy mutation is a conflict.
    CONFLICT = 'conflict'
    #: We could not establish whether derived state exists. Not the same as "it does not".
    UNVERIFIED = 'unverified'


def _legacy_graph_mutation_decision(uid: str) -> LegacyGraphMutation:
    """Decide, per account, whether the legacy graph may still be rebuilt or deleted.

    This must stay a real per-account probe. Answering ``CONFLICT`` unconditionally
    protects derived state that does not exist and denies every account the legacy
    rebuild/delete their graph still needs.

    The probe is deliberately tri-state. ``GET`` may fail open on any unavailable
    canonical read because the worst case is a stale view; these routes destroy the
    legacy store, so only a *positive* "there is no state head" answer may unlock
    them. A read timeout, a corrupt head, or an unsupported schema is an unanswered
    question, and answering it as "unestablished" would let a transient Firestore
    blip delete the graph.
    """
    state = canonical_graph_service.probe_canonical_graph_state(uid)
    if state is canonical_graph_service.CanonicalGraphState.ESTABLISHED:
        return LegacyGraphMutation.CONFLICT
    if state is canonical_graph_service.CanonicalGraphState.INDETERMINATE:
        return LegacyGraphMutation.UNVERIFIED
    if kg_db.has_stored_memory_graph_assertions(uid, db_client=get_firestore_client()):
        return LegacyGraphMutation.CONFLICT
    return LegacyGraphMutation.ALLOWED


def _require_legacy_graph_mutation(uid: str) -> None:
    decision = _legacy_graph_mutation_decision(uid)
    if decision is LegacyGraphMutation.CONFLICT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=CANONICAL_GRAPH_MUTATION_CONFLICT,
        )
    if decision is LegacyGraphMutation.UNVERIFIED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=CANONICAL_GRAPH_STATE_UNVERIFIED,
        )
    # Fail-open path: this account has no canonical state, so the mutation is
    # served by the pre-canonical store instead of the derived one.
    record_fallback(
        component='knowledge_graph',
        from_mode='canonical_graph',
        to_mode='legacy_graph',
        reason='unmigrated_principal',
        outcome='degraded',
    )


class RebuildResponse(BaseModel):
    status: str
    nodes_count: int
    edges_count: int


class ExtractKnowledgeGraphRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=100_000)
    user_name: Optional[str] = None
    include_existing: bool = False


class ExtractKnowledgeGraphResponse(BaseModel):
    nodes: List[Dict[str, Any]]
    edges: List[Dict[str, Any]]


def _rebuild_graph_task(uid: str, user_name: str) -> None:
    # The gate is re-checked here because it was last answered before the response
    # was returned. Bailing out must leave the graph exactly as it was, so nothing
    # upstream of `rebuild_knowledge_graph` may delete it.
    if not generated_compute_allowed(uid, 'knowledge_graph'):
        return
    if _legacy_graph_mutation_decision(uid) is not LegacyGraphMutation.ALLOWED:
        return
    memories: MemoryPayloads = [
        {"id": memory.id, "content": memory.content}
        for memory in MemoryService(db_client=get_firestore_client()).read(uid, limit=500)
        if not getattr(memory, "is_locked", False)
    ]
    _run_rebuild_knowledge_graph(uid, memories, user_name)


@router.post('/v1/knowledge-graph/rebuild', tags=['knowledge_graph'], response_model=RebuildResponse)
def rebuild_graph(
    background_tasks: BackgroundTasks,
    uid: str = Depends(with_rate_limit(auth.get_current_user_uid, "knowledge_graph:rebuild")),
):
    require_generated_compute(uid, 'knowledge_graph')
    _require_legacy_graph_mutation(uid)
    user_name = get_user_name(uid) or ""
    # No eager delete here: `rebuild_knowledge_graph` clears the graph itself as its
    # first step, so deleting before scheduling only widens the window where the user
    # has no graph and nothing is rebuilding one — a task that never runs, or one that
    # bails on the re-checked gate, would leave them with nothing.
    background_tasks.add_task(_rebuild_graph_task, uid, user_name)
    return RebuildResponse(status="rebuilding", nodes_count=0, edges_count=0)


@router.post(
    '/v1/knowledge-graph/extract',
    tags=['knowledge_graph'],
    response_model=ExtractKnowledgeGraphResponse,
)
async def extract_knowledge_graph(
    body: ExtractKnowledgeGraphRequest,
    uid: str = Depends(with_rate_limit(auth.get_current_user_uid, "knowledge_graph:extract")),
):
    """Return-only KG extraction through the managed knowledge_graph feature (OpenRouter Luna).

    Does not write Firestore. Desktop onboarding/file-index should call this instead of
    inventing nodes/edges via chat_agent, then persist locally via save_knowledge_graph.

    The endpoint still accepts ``include_existing`` for compatibility. Even when true,
    it no longer adds stored node labels or aliases to the model prompt.

    ``strict_parse`` is on at this HTTP boundary so a malformed model response fails
    closed (502) instead of returning 200 with an empty graph, which a client cannot
    tell apart from a genuine "no entities" answer.
    """
    if generated_compute_configured():
        await run_blocking(db_executor, require_generated_compute, uid, 'knowledge_graph')
    kg_mod = _knowledge_graph_llm_module()
    resolved_name = body.user_name or await run_blocking(db_executor, get_user_name, uid)
    user_name = (resolved_name or "User").strip() or "User"
    extraction = await run_blocking(
        llm_executor,
        lambda: getattr(kg_mod, "extract_kg_from_text")(
            uid,
            body.text,
            user_name=user_name,
            load_existing_from_db=False,
            strict_parse=True,
            usage_memory_id="http-extract",
        ),
    )
    if extraction is None:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="knowledge_graph_extract_failed")
    graph = getattr(kg_mod, "extraction_to_client_graph")(extraction, uid=uid)
    return ExtractKnowledgeGraphResponse(nodes=graph['nodes'], edges=graph['edges'])
