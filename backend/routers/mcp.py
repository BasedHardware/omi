import asyncio
import contextvars
from utils.mcp_dates import local_date_window, rest_datetime_window, localize_timestamps
from datetime import datetime
from typing import Annotated, Any, Dict, List, Literal, Optional, Sequence, Tuple, Union

from utils.external_list_reads import ExternalListCacheRoute, cached_external_list, lever_enabled
from utils.other.list_budget import (
    LIST_READ_MIN_PAGE_SECONDS,
    ListReadBudget,
    ListReadBudgetExhausted,
    finish_list_budget,
    list_read_budget_for_request,
    resolve_list_read_budget_seconds,
)
from utils.executors import (
    ExecutorSaturatedError,
    conversation_list_executor,
    mcp_memory_search_executor,
    postprocess_executor,
)

from fastapi import APIRouter, HTTPException, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from google.api_core.exceptions import DeadlineExceeded
from pydantic import BaseModel, Field, ValidationError

import database.users as users_db
import dependencies
from database import voice_chat_wake
from database._client import db
from database.conversation_markers import ConversationMarkersUnavailable
import database.phone_calls as phone_calls_db
from firebase_admin import auth as firebase_auth

# from database.vector_db import query_vectors_by_metadata
from config.mcp_scopes import CONNECTOR_ACCESS_REGISTRY
from models.connector_access import ConnectorAccess, connector_access
from models.memories import Memory, MemoryCategory
from models.conversation_enums import CategoryEnum
from models.conversation import AppResult
from models.screen_activity import ScreenActivityCoverage
from utils.conversations.render import populate_speaker_names
from utils.observability import transcript_omissions
from utils.conversations.mcp_transcript_search import attach_match_snippets_to_conversations
from utils.apps import update_personas_async
from utils.llm.memories import identify_category_for_memory
from utils.memory.memory_service import fetch_memory_dict, mcp_keyword_budget
from dependencies import (
    ApiKeyAuth,
    require_mcp_scope,
    require_mcp_scope_auth,
    get_current_user_id,
    get_mcp_memory_default_memory_read_context,
    get_mcp_memory_default_memory_write_context,
)
from database.person_aliases import normalized_person_alias
from utils.other.endpoints import with_rate_limit, with_rate_limit_context
from utils.log_sanitizer import sanitize_pii
from utils.scopes import has_scope
from utils.memory.product_authorization import (
    ProductAuthorizationContext,
    authorize_memory_external_default_memory_read,
    authorize_memory_external_default_memory_write,
)
from utils.mcp_memories import (
    McpVerifiedAuth,
    build_mcp_default_memory_read_context,
    parse_mcp_bool,
    parse_mcp_datetime,
    parse_mcp_int,
    parse_optional_mcp_bool,
    parse_sync_timestamp,
)
import database.mcp_oauth as mcp_oauth_db
import database.mcp_token_cache as mcp_token_cache_db
from utils.mcp_server.constants import (
    MCP_REST_CONVERSATION_LIST_TRANSCRIPT_MAX_CHARS,
    MCP_REST_CONVERSATION_LIST_TRANSCRIPT_MAX_LIMIT,
    MCP_REST_CONVERSATION_MAX_CHARS,
    MCP_REST_CONVERSATION_MAX_SEGMENTS,
)
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import action_items as mcp_action_item_handlers
from utils.mcp_server.handlers import conversations as mcp_conversation_handlers
from utils.mcp_server.handlers import memories as mcp_memory_handlers
from utils.mcp_server.handlers import other as mcp_other_handlers
from utils.mcp_server.handlers import sync as mcp_sync_handlers
from utils.conversations import transcribing_hold
from utils.mcp_server.helpers import bounded_transcript_segments, conversation_card, public_transcript_timing
from utils.mcp_server.registry import TOOL_REQUIRED_SCOPE, spec_for_tool
import logging

logger = logging.getLogger(__name__)

# Generic retry hint on the incremental-sync 503 gates and mapped tool 429/503
# errors. The real per-credential window still reaches clients on every 429
# raised by the with_rate_limit* dependencies — this covers the rest.
_REST_RETRY_AFTER = "60"


class _McpRoute(ExternalListCacheRoute):
    """Ensure every 429 leaving this router carries a Retry-After hint.

    The Redis-backed limiter sets its own windowed value; the in-process
    fallback dependency raises a bare HTTPException(429) with no header, so
    the route layer fills it in without touching an existing one.
    """

    def get_route_handler(self):
        original = super().get_route_handler()

        async def route_handler(request: Request):
            try:
                return await original(request)
            except RequestValidationError:
                if self.endpoint is edit_memory:
                    # Validation details can include the submitted memory.
                    raise HTTPException(status_code=422, detail="Invalid memory edit") from None
                raise
            except HTTPException as exc:
                if exc.status_code != 429:
                    raise
                headers = dict(exc.headers or {})
                headers.setdefault("Retry-After", _REST_RETRY_AFTER)
                raise HTTPException(status_code=exc.status_code, detail=exc.detail, headers=headers) from exc

        return route_handler


router = APIRouter(route_class=_McpRoute)

# REST and hosted tools resolve requirements from the same registry. Profile
# uses memories.read but does not read canonical memories or require a grant.
get_uid_with_mcp_memories_read = require_mcp_scope(TOOL_REQUIRED_SCOPE["get_user_profile"])
get_uid_with_mcp_conversations_read = require_mcp_scope(TOOL_REQUIRED_SCOPE["get_conversations"])
get_uid_with_mcp_conversations_list_read = require_mcp_scope(
    TOOL_REQUIRED_SCOPE["get_conversations"], auth_timeout_route="mcp_conversations"
)
get_uid_with_mcp_conversations_detail_read = require_mcp_scope(
    TOOL_REQUIRED_SCOPE["get_conversation_by_id"], auth_timeout_route="mcp_conversation_detail"
)
get_auth_with_mcp_conversations_read = require_mcp_scope_auth(TOOL_REQUIRED_SCOPE["get_daily_summaries"])
get_uid_with_mcp_action_items_read = require_mcp_scope(TOOL_REQUIRED_SCOPE["get_action_items"])
get_uid_with_mcp_action_items_write = require_mcp_scope(TOOL_REQUIRED_SCOPE["create_action_item"])
get_uid_with_mcp_goals_read = require_mcp_scope(TOOL_REQUIRED_SCOPE["get_goals"])
get_uid_with_mcp_chat_read = require_mcp_scope(TOOL_REQUIRED_SCOPE["get_chat_messages"])
get_uid_with_mcp_people_read = require_mcp_scope(TOOL_REQUIRED_SCOPE["get_people"])
get_uid_with_mcp_people_rename = require_mcp_scope(TOOL_REQUIRED_SCOPE["rename_person"])
get_uid_with_mcp_people_cleanup = require_mcp_scope(TOOL_REQUIRED_SCOPE["dismiss_person"])
get_uid_with_mcp_screen_activity_read = require_mcp_scope(TOOL_REQUIRED_SCOPE["get_screen_activity"])

# Owner-management operations use Firebase identity rather than resource scopes.
MCP_REST_SCOPE_EXEMPTIONS = {
    ("GET", "/v1/mcp/oauth/grants"): "Firebase-authenticated owner lists their OAuth grants",
    ("DELETE", "/v1/mcp/oauth/grants/{grant_id}"): "Firebase-authenticated owner revokes their OAuth grant",
}

# REST detail/list reads project one extra card field beyond the hosted tool
# reads: the released desktop client consumes apps_results off the card.
_REST_CONVERSATION_EXTRA_FIELD_PATHS = ["apps_results", *transcribing_hold.READ_FIELDS]

# Detail additionally fetches the manual speaker-assignment receipt so the
# shared prepare-for-read seam can decode it exactly like the legacy full-doc
# read did (it drives the released client's person->speaker_name mapping).
_REST_CONVERSATION_DETAIL_EXTRA_FIELD_PATHS = _REST_CONVERSATION_EXTRA_FIELD_PATHS + [
    "manual_speaker_assignments",
    "manual_speaker_assignments_compressed",
]


def _next_cursor_header(response: Response, next_cursor: Optional[str]) -> None:
    """Carry pagination state in ``X-Next-Cursor`` so list bodies stay arrays."""
    if next_cursor:
        response.headers["X-Next-Cursor"] = next_cursor


def _parse_updated_since(value: Optional[str]) -> Optional[datetime]:
    """Parse the strict ISO-8601 ``updated_since`` input; 400 on malformed/naive."""
    if value is None:
        return None
    try:
        return parse_sync_timestamp(value, "updated_since")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _incremental_sync_unsupported(resource: str, alternative: str) -> None:
    """Permanent capability gate: this resource cannot serve a revision-ordered
    feed at all, so the answer is a stable 400 — not a retryable 503."""
    raise HTTPException(
        status_code=400,
        detail=(
            f"incremental_sync_unsupported: {resource} do not persist a queryable "
            f"updated_at revision field, so updated_since cannot be served truthfully. "
            f"Supported alternative: {alternative}."
        ),
    )


def _http_error_from_tool_error(exc: ToolExecutionError) -> HTTPException:
    """Map a shared-handler failure back to the REST status surface."""
    if exc.http_status is not None:
        status_code = exc.http_status
    elif exc.analytics_authorization_denied:
        status_code = 403
    elif exc.analytics_rate_limited:
        status_code = 429
    else:
        status_code = {
            -32602: 400,
            -32000: 400,
            -32001: 404,
            -32002: 402,
            -32009: 503,
        }.get(exc.code, 500)
    headers = {"Retry-After": _REST_RETRY_AFTER} if status_code in (429, 503) else None
    return HTTPException(status_code=status_code, detail=exc.message, headers=headers)


def _call_tool_handler(
    tool_name: str,
    uid: str,
    arguments: Dict[str, Any],
    auth_context: Optional[ProductAuthorizationContext] = None,
) -> Dict[str, Any]:
    """Invoke the shared registry handler, translating its errors to HTTP."""
    spec = spec_for_tool(tool_name)
    assert spec is not None
    try:
        return spec.handler(uid, arguments, auth_context)
    except ToolExecutionError as e:
        raise _http_error_from_tool_error(e)


class McpStatusResponse(BaseModel):
    status: str


class McpOauthGrantsResponse(BaseModel):
    grants: List[Dict[str, Any]] = []
    connector_access: Dict[str, ConnectorAccess] = {}


class McpScreenActivityRow(BaseModel):
    id: Optional[str] = None
    timestamp: Optional[datetime] = None
    app_name: Optional[str] = None
    window_title: Optional[str] = None
    ocr_text: Optional[str] = None


class McpScreenActivityAppSummary(BaseModel):
    count: int = 0
    first_seen: Optional[datetime] = None
    last_seen: Optional[datetime] = None
    window_titles: List[str] = []


class McpScreenActivitySummaryResponse(BaseModel):
    apps: Dict[str, McpScreenActivityAppSummary] = {}
    total_screenshots: int = 0
    coverage: Optional[ScreenActivityCoverage] = None


@router.get("/v1/mcp/oauth/grants", tags=["mcp"], response_model=McpOauthGrantsResponse)
def get_oauth_grants(uid: str = Depends(get_current_user_id)):
    return {
        "grants": mcp_oauth_db.list_user_grants(uid),
        "connector_access": {name: connector_access(name) for name in CONNECTOR_ACCESS_REGISTRY},
    }


@router.delete("/v1/mcp/oauth/grants/{grant_id}", status_code=204, tags=["mcp"])
def revoke_oauth_grant(grant_id: str, uid: str = Depends(get_current_user_id)):
    try:
        revoked = mcp_oauth_db.revoke_user_grant(uid, grant_id)
    except mcp_token_cache_db.McpTokenStoreUnavailable as exc:
        # Revocation fails closed when the Redis marker cannot be written —
        # report a retryable 503, never a 204 for a revoke that did not stick.
        raise HTTPException(
            status_code=503, detail="OAuth token store unavailable", headers={"Retry-After": _REST_RETRY_AFTER}
        ) from exc
    if not revoked:
        raise HTTPException(status_code=404, detail="OAuth grant not found")
    return


@router.post("/v1/mcp/memories", tags=["mcp"], response_model=Memory)
def create_memory(
    memory: Memory,
    auth_context: ProductAuthorizationContext = Depends(
        with_rate_limit_context(get_mcp_memory_default_memory_write_context, "memories:create")
    ),
):
    # Fail closed: a legacy/read-only MCP key (no persisted memories.write grant)
    # must not mutate canonical memories.
    write_grant = authorize_memory_external_default_memory_write(auth_context, db_client=db)
    if not write_grant.allowed:
        raise HTTPException(
            status_code=write_grant.status_code,
            detail=write_grant.observability,
        )
    uid = auth_context.uid
    memory.category = identify_category_for_memory(memory.content)
    # Shared write core with the MCP memory tools; REST keeps its released
    # operation label. `upsert_vector` is wire-compat only — the canonical
    # write path deletes the flag, so this passes no extra behavior beyond
    # what the MCP tools' create_memory already performs.
    memory_db = mcp_memory_handlers._create_one_memory(
        uid,
        memory,
        operation="mcp_memory_create",
        upsert_vector=True,
    )
    postprocess_executor.submit(update_personas_async, uid)
    return memory_db


def _validate_mcp_memory(uid: str, memory_id: str) -> dict:
    return fetch_memory_dict(uid, memory_id, db_client=db)


@router.delete("/v1/mcp/memories/{memory_id}", tags=["mcp"], response_model=McpStatusResponse)
def delete_memory(
    memory_id: str,
    auth_context: ProductAuthorizationContext = Depends(get_mcp_memory_default_memory_write_context),
):
    # Fail closed: a legacy/read-only MCP key (no persisted memories.write grant)
    # must not mutate canonical memories.
    write_grant = authorize_memory_external_default_memory_write(auth_context, db_client=db)
    if not write_grant.allowed:
        raise HTTPException(
            status_code=write_grant.status_code,
            detail=write_grant.observability,
        )
    _call_tool_handler("delete_memory", auth_context.uid, {"memory_id": memory_id}, auth_context)
    return {"status": "ok"}


class McpMemoryEdit(BaseModel):
    model_config = {"extra": "forbid"}

    value: str


@router.patch("/v1/mcp/memories/{memory_id}", tags=["mcp"], response_model=McpStatusResponse)
def edit_memory(
    memory_id: str,
    value: Annotated[Optional[str], Query(deprecated=True)] = None,
    auth_context: ProductAuthorizationContext = Depends(get_mcp_memory_default_memory_write_context),
    body: Optional[McpMemoryEdit] = None,
):
    if body is not None:
        value = body.value
    if value is None:
        raise HTTPException(status_code=422, detail="Invalid memory edit")

    # Fail closed: a legacy/read-only MCP key (no persisted memories.write grant)
    # must not mutate canonical memories.
    write_grant = authorize_memory_external_default_memory_write(auth_context, db_client=db)
    if not write_grant.allowed:
        raise HTTPException(
            status_code=write_grant.status_code,
            detail=write_grant.observability,
        )
    uid = auth_context.uid
    _validate_mcp_memory(uid, memory_id)
    _call_tool_handler("edit_memory", uid, {"memory_id": memory_id, "content": value}, auth_context)
    return {"status": "ok"}


class UserProfile(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone_number: Optional[str] = None
    profile_text: Optional[str] = None
    generated_at: Optional[str] = None
    data_sources_used: Optional[int] = None


def _get_user_contact(uid: str) -> dict:
    """Best-effort name/email/phone for the profile. Never raises — a contact
    lookup failure must not break the profile response."""
    name = email = phone_number = None
    try:
        user = firebase_auth.get_user(uid)
        name = user.display_name or None
        email = user.email or None
        phone_number = user.phone_number or None
    except Exception as e:
        # Expected for uids with no Firebase Auth record; warn (no traceback).
        logger.warning("get_user_profile: firebase contact lookup failed uid=%s: %s", uid, e)
    if not phone_number:
        try:
            # get_phone_numbers returns decrypted dicts; prefer the primary one.
            numbers = phone_calls_db.get_phone_numbers(uid) or []
            primary = next((n for n in numbers if n.get("is_primary")), None) or (numbers[0] if numbers else None)
            if primary:
                phone_number = primary.get("phone_number")
        except Exception as e:
            logger.warning("get_user_profile: phone_numbers lookup failed uid=%s: %s", uid, e)
    return {"name": name, "email": email, "phone_number": phone_number}


@router.get("/v1/mcp/profile", tags=["mcp"], response_model=UserProfile)
def get_user_profile(uid: str = Depends(get_uid_with_mcp_memories_read)):
    """Omi's cached high-level user profile, if one has been generated."""
    profile = users_db.get_ai_user_profile(uid) or {}
    generated_at = profile.get("generated_at")
    contact = _get_user_contact(uid)
    return UserProfile(
        name=contact["name"],
        email=contact["email"],
        phone_number=contact["phone_number"],
        profile_text=profile.get("profile_text"),
        generated_at=str(generated_at) if generated_at is not None else None,
        data_sources_used=profile.get("data_sources_used"),
    )


class CleanerMemory(BaseModel):
    source_at: Optional[datetime] = None
    extracted_at: Optional[datetime] = None
    id: str
    content: str
    category: MemoryCategory
    category_source: Optional[str] = None
    reviewed: Optional[bool] = None
    reviewed_source: Optional[str] = None
    manually_added: Optional[bool] = None
    manually_added_source: Optional[str] = None
    memory_default_memory: Optional[bool] = None
    archive_default_visible: Optional[bool] = None
    policy: Optional[dict] = None


class SearchedMemory(CleanerMemory):
    relevance_score: float


@router.get("/v1/mcp/memories/search", tags=["mcp"], response_model=List[SearchedMemory])
async def search_memories(
    query: str,
    limit: int = 10,
    auth_context: ProductAuthorizationContext = Depends(get_mcp_memory_default_memory_read_context),
    request: Request = None,
):
    uid = auth_context.uid
    budget = list_read_budget_for_request(request, route='historical-search', owner_uid=uid, context=auth_context)
    # A keyword RPC can consume its entire budget. Allow time to return the
    # canonical hits in that case, keeping four seconds for the GET response.
    outer = list_read_budget_for_request(
        request,
        route='mcp_memory_search',
        seconds=resolve_list_read_budget_seconds() + 2,
        owner_uid=uid,
        context=auth_context,
    )

    def read_search():
        outer.check()
        app_key_grant = authorize_memory_external_default_memory_read(auth_context, db_client=db)
        if not app_key_grant.allowed:
            raise HTTPException(
                status_code=app_key_grant.status_code,
                detail=app_key_grant.observability,
            )

        logger.info(f"search_memories {uid} query={sanitize_pii(query)} limit={limit}")
        token = mcp_keyword_budget.set(budget)
        try:
            result = _call_tool_handler("search_memories", uid, {"query": query, "limit": limit}, auth_context)
            return result["memories"]
        finally:
            mcp_keyword_budget.reset(token)

    try:
        return await _read_within_budget(read_search, outer, executor=mcp_memory_search_executor)
    except (ListReadBudgetExhausted, ExecutorSaturatedError):
        raise HTTPException(
            status_code=503,
            detail="Memory search temporarily unavailable. Try again shortly.",
            headers={"Retry-After": "1"},
        ) from None


@router.get("/v1/mcp/memories", tags=["mcp"], response_model=List[CleanerMemory])
def get_memories(
    response: Response,
    request: Request = None,
    auth_context: ProductAuthorizationContext = Depends(get_mcp_memory_default_memory_read_context),
    limit: int = 25,
    offset: int = 0,
    categories: Optional[str] = None,
    sort: str = "created_desc",
    reviewed: Optional[bool] = None,
    manually_added: Optional[bool] = None,
    updated_after: Optional[str] = None,
    updated_since: Optional[str] = None,
    include_activity: bool = False,
    include_sensitive: bool = True,
    cursor: Optional[str] = None,
):
    uid = auth_context.uid
    if _parse_updated_since(updated_since) is not None:
        # The mixed canonical+historical view cannot order on persisted
        # updated_at (legacy docs lack it), so a partial feed would silently
        # drop updates — a permanent capability gap, not a transient outage.
        _incremental_sync_unsupported(
            "memories",
            "page this endpoint without updated_since using sort, offset/limit, or the X-Next-Cursor cursor",
        )
    try:
        limit = parse_mcp_int(limit, "limit", default=25, minimum=1, maximum=500)
        offset = parse_mcp_int(offset, "offset", default=0, minimum=0, maximum=100000)
        reviewed = parse_optional_mcp_bool(reviewed, "reviewed")
        manually_added = parse_optional_mcp_bool(manually_added, "manually_added")
        include_activity = parse_mcp_bool(include_activity, "include_activity", default=False)
        include_sensitive = parse_mcp_bool(include_sensitive, "include_sensitive", default=True)
        parsed_updated_after = parse_mcp_datetime(updated_after, "updated_after")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if sort not in {"scoring_desc", "created_desc", "updated_desc", "manual_first"}:
        raise HTTPException(
            status_code=400,
            detail="Invalid sort. Expected one of: scoring_desc, created_desc, updated_desc, manual_first.",
        )
    category_list = []
    if categories:
        try:
            category_list = [MemoryCategory(c.strip()) for c in categories.split(",") if c.strip()]
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"Invalid category {str(e)}")

    app_key_grant = authorize_memory_external_default_memory_read(auth_context, db_client=db)
    if not app_key_grant.allowed:
        raise HTTPException(
            status_code=app_key_grant.status_code,
            detail=app_key_grant.observability,
        )

    budget = (
        list_read_budget_for_request(request, route='mcp-memories', owner_uid=uid, context=auth_context)
        if sort in {'created_desc', 'updated_desc', 'manual_first'}
        and lever_enabled('OMI_MCP_MEMORY_LIST_BUDGET_ENABLED')
        else None
    )
    cached = cached_external_list(request, response, auth_context, locals())
    if cached is not None:
        return cached
    try:
        result = mcp_memory_handlers.memories_page_core(
            uid,
            limit=limit,
            offset=offset,
            cursor_token=cursor,
            reviewed=reviewed,
            manually_added=manually_added,
            include_activity=include_activity,
            include_sensitive=include_sensitive,
            updated_after=parsed_updated_after,
            sort=sort,
            categories=[category.value for category in category_list],
            # Preserve the released REST candidate window. The shared
            # reader proves completeness within this cap or returns an
            # explicit bound error instead of a partial sorted prefix.
            max_scan=5000,
            cursor_kind="rest_get_memories",
            **({'budget': budget} if budget is not None else {}),
        )
    except ToolExecutionError as e:
        raise _http_error_from_tool_error(e)
    if budget is not None:
        finish_list_budget(response, budget)
    _next_cursor_header(response, result.get("next_cursor"))
    if result.get("scan_truncated"):
        response.headers["X-Scan-Truncated"] = "true"
    return result["memories"]


class SimpleStructured(BaseModel):
    title: str
    overview: str
    category: CategoryEnum


class SimpleTranscriptSegment(BaseModel):
    id: Optional[str] = None
    text: str
    original_text: Optional[str] = None
    speaker_id: Optional[int] = None
    speaker_key: Optional[str] = None
    speaker_label: Optional[str] = None
    speaker_name: Optional[str] = None
    start: float
    end: float


class TranscriptMatchSnippet(BaseModel):
    """Grep-style transcript evidence for MCP search hits (#6621)."""

    text: str
    segment_id: Optional[str] = None
    start: Optional[float] = None
    end: Optional[float] = None
    start_ms: Optional[int] = None
    end_ms: Optional[int] = None
    speaker_id: Optional[int] = None
    speaker_key: Optional[str] = None
    speaker_label: Optional[str] = None


class SimpleConversation(BaseModel):
    id: str
    started_at: Optional[datetime]
    finished_at: Optional[datetime]
    arrival_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    clock: Optional[str] = None
    structured: SimpleStructured
    language: Optional[str] = None
    apps_results: List[AppResult] = []
    match_snippets: List[TranscriptMatchSnippet] = []
    participants_included: bool = False
    participants: List[dict] = Field(default_factory=list)
    person_ids: List[str] = Field(default_factory=list)
    source: Optional[str] = None
    is_call: Optional[bool] = None
    call_platform: Optional[str] = None
    calendar_event_id: Optional[str] = None


class FullConversation(SimpleConversation):
    transcript_segments: List[SimpleTranscriptSegment] = []
    # Additive: true only when the bounded shared reader clipped the transcript.
    truncated: bool = False


class ListedConversationWithTranscript(FullConversation):
    # include_transcript=true on the list: why this card carries no transcript
    # (paid_plan_required, not_found, or read_budget_exhausted); null when attached.
    transcript_error: Optional[str] = None


@router.get(
    "/v1/mcp/conversations",
    response_model=List[SimpleConversation],
    tags=["mcp"],
    description=(
        "Newest-first conversation cards. A page cut by the request read budget returns 200 with "
        "X-Omi-List-Truncated: true and X-Next-Cursor. Retry the same position on an empty truncated page. "
        "A failed visibility check returns 503 with Retry-After and a JSON detail message."
    ),
)
async def get_conversations(
    response: Response,
    request: Request = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    categories: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    cursor: Optional[str] = None,
    updated_since: Optional[str] = None,
    timezone: Optional[str] = None,
    include_transcript: bool = False,
    uid: str = Depends(get_uid_with_mcp_conversations_list_read),
):
    if request is not None:
        request.state.mcp_list_entered = True
    logger.info('get_conversations include_transcript=%s', include_transcript)
    if _parse_updated_since(updated_since) is not None:
        # Generic writes do not persist a queryable updated_at on conversations,
        # so a revision-ordered feed would silently drop updates — a permanent
        # capability gap, not a transient outage.
        _incremental_sync_unsupported(
            "conversations",
            "page this endpoint with the opaque X-Next-Cursor cursor (created_at DESC, id keyset); "
            "deletions are served by GET /v1/mcp/conversations/deleted?deleted_since=",
        )
    # Keep negative and unbounded limits and offsets out of Firestore.
    limit = max(1, min(limit, MCP_REST_CONVERSATION_LIST_TRANSCRIPT_MAX_LIMIT if include_transcript else 1000))
    offset = max(0, min(offset, 100000))
    try:
        category_list = (
            [CategoryEnum(c.strip()).value for c in categories.split(",") if c.strip()] if categories else []
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Invalid category {str(e)}")

    budget = list_read_budget_for_request(request, route='mcp_conversations')
    start_dt, end_dt, zone = rest_datetime_window(uid, start_date, end_date, timezone)

    def read_page() -> Tuple[Union[List[SimpleConversation], JSONResponse], Optional[str]]:
        # Every row read, projection and card conversion stays on one worker of
        # the conversation-list bulkhead, under the request budget.
        page, next_cursor = mcp_conversation_handlers.conversation_cards_page_core(
            uid,
            limit=limit,
            offset=offset,
            cursor_token=cursor,
            start_dt=start_dt,
            end_dt=end_dt,
            categories=category_list,
            cursor_kind="rest_get_conversations",
            extra_field_paths=_REST_CONVERSATION_EXTRA_FIELD_PATHS,
            budget=budget,
        )
        if include_transcript:
            return (
                _conversations_with_transcripts(
                    uid,
                    page,
                    next_cursor,
                    zone=zone,
                    start_date=start_dt,
                    end_date=end_dt,
                    categories=category_list,
                    budget=budget,
                    cursor=cursor,
                    offset=offset,
                ),
                None,
            )
        return _card_list_payload(page, zone), next_cursor

    try:
        payload, next_cursor = await _read_within_budget(read_page, budget)
    except ToolExecutionError as e:
        raise _http_error_from_tool_error(e) from e
    except (ConversationMarkersUnavailable, DeadlineExceeded) as exc:
        raise _http_error_from_tool_error(
            ToolExecutionError("Conversation list temporarily unavailable. Retry shortly.", code=-32009)
        ) from exc
    except ListReadBudgetExhausted:
        # No cards were admitted. Return a truncated 200 at the caller's position.
        payload = []
        next_cursor = cursor or mcp_conversation_handlers.rest_conversation_retry_cursor(
            uid, offset, start_dt, end_dt, category_list
        )
    if isinstance(payload, JSONResponse):
        return payload
    _next_cursor_header(response, next_cursor)
    finish_list_budget(response, budget)
    return payload


def _card_list_payload(page: List[Dict[str, Any]], zone: Any) -> List[SimpleConversation]:
    """Project admitted cards onto the released wire shape (no transcripts)."""
    valid_conversations = []
    for conv in page:
        card = conversation_card(transcribing_hold.project(conv))
        card["apps_results"] = conv.get("apps_results") or []
        try:
            valid_conversations.append(SimpleConversation.model_validate(card))
        except Exception as e:  # noqa: BLE001 - one bad record must not 500 the page
            transcript_omissions.record_invalid_row('mcp_rest_list', e)
    return [
        SimpleConversation.model_validate(localize_timestamps(conv.model_dump(), zone)) for conv in valid_conversations
    ]


async def _read_within_budget(read: Any, budget: ListReadBudget, *, executor: Any = None) -> Any:
    """Count queue time and blocking work against the request deadline."""
    if executor is None:
        executor = conversation_list_executor
    if budget.remaining_seconds < LIST_READ_MIN_PAGE_SECONDS:
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline')
    context = contextvars.copy_context()
    future = executor.submit(context.run, read)
    try:
        return await asyncio.wait_for(asyncio.wrap_future(future), timeout=budget.remaining_seconds)
    except (asyncio.TimeoutError, TimeoutError):
        budget.mark_exhausted('deadline')
        if not future.cancelled():
            future.add_done_callback(_log_abandoned_read_failure)
        raise ListReadBudgetExhausted('deadline') from None
    finally:
        # Cancel queued work. A running sync read retains its slot until it exits.
        future.cancel()


def _log_abandoned_read_failure(future: Any) -> None:
    """Record, never raise, the outcome of a read abandoned at the budget deadline."""
    if future.cancelled():
        return
    error = future.exception()
    if error is not None:
        logger.warning(f"MCP read abandoned after the budget deadline: {type(error).__name__}")


# Transcript documents read per batch while admitting REST list cards.
_REST_LIST_TRANSCRIPT_READ_CHUNK = 10


def _conversations_with_transcripts(
    uid: str,
    page: List[Dict[str, Any]],
    next_cursor: Optional[str],
    *,
    zone: Any,
    start_date: Any,
    end_date: Any,
    categories: List[str],
    budget: ListReadBudget,
    cursor: Optional[str],
    offset: int,
) -> JSONResponse:
    """``include_transcript=true``: the same card page, each with its bounded verbatim transcript.

    Transcript documents are read in small batches as cards are admitted, in order, until their
    transcripts reach the page character budget; X-Next-Cursor then resumes after the
    last admitted card, so a sync client pages every conversation without gaps.
    """

    def name_speakers(rows: List[Dict[str, Any]]) -> None:
        readable = [row for row in rows if not row.get("is_locked", False)]
        if readable:
            budget.check()
            populate_speaker_names(uid, readable, budget=budget)

    transcripts = mcp_conversation_handlers.CardTranscripts(
        uid,
        page,
        chunk=_REST_LIST_TRANSCRIPT_READ_CHUNK,
        on_batch=name_speakers,
        site='mcp_rest_list',
        budget=budget,
        extra_field_paths=_REST_CONVERSATION_EXTRA_FIELD_PATHS,
    )
    items: List[dict] = []
    used_chars = 0
    last_returned = None
    for index, conv in enumerate(page):
        # The card page may already have spent the shared budget. Its cards were
        # admitted, so return them with an explicit transcript error and keep the
        # page's post-card cursor instead of discarding them at the request cursor.
        if budget.truncated:
            card = conversation_card(transcribing_hold.project(conv))
            card["apps_results"] = conv.get("apps_results") or []
            card["transcript_error"] = "read_budget_exhausted"
        else:
            try:
                full = transcripts.get(index)
            except ListReadBudgetExhausted:
                next_cursor = (
                    mcp_conversation_handlers.conversation_list_cursor_after(
                        uid,
                        last_returned,
                        cursor_kind='rest_get_conversations',
                        start_dt=start_date,
                        end_dt=end_date,
                        categories=categories,
                    )
                    if last_returned is not None
                    else None
                )
                if next_cursor is None:
                    next_cursor = cursor or mcp_conversation_handlers.rest_conversation_retry_cursor(
                        uid, offset, start_date, end_date, categories
                    )
                break
            if full is None:
                continue
            # The second read can revoke metadata along with transcript lines.
            card = conversation_card(full)
            card["apps_results"] = full.get("apps_results") or []
            if full.get("is_locked", False):
                card["transcript_error"] = "paid_plan_required"
            else:
                segments, truncated = bounded_transcript_segments(
                    full.get("transcript_segments"),
                    max_segments=MCP_REST_CONVERSATION_MAX_SEGMENTS,
                    max_chars=MCP_REST_CONVERSATION_MAX_CHARS,
                    extra_keys=("speaker_name",),
                )
                chars = sum(len(str(s.get("text") or "")) + len(str(s.get("original_text") or "")) for s in segments)
                if items and used_chars + chars > MCP_REST_CONVERSATION_LIST_TRANSCRIPT_MAX_CHARS:
                    next_cursor = mcp_conversation_handlers.conversation_list_cursor_after(
                        uid,
                        page[index - 1],
                        cursor_kind="rest_get_conversations",
                        start_dt=start_date,
                        end_dt=end_date,
                        categories=categories,
                    )
                    break
                used_chars += chars
                card["transcript_segments"] = segments
                card["truncated"] = truncated
        try:
            model = ListedConversationWithTranscript.model_validate(card)
        except Exception as e:  # noqa: BLE001 - one malformed record must not 500 the page
            transcript_omissions.record_invalid_row('mcp_rest_list', e)
            continue
        # Same localize-then-revalidate step as the card list, then pydantic's JSON form,
        # so timestamps serialize exactly as they do without include_transcript.
        localized = ListedConversationWithTranscript.model_validate(localize_timestamps(model.model_dump(), zone))
        items.append(localized.model_dump(mode="json"))
        last_returned = conv
    headers = {"X-Next-Cursor": next_cursor} if next_cursor else None
    response = JSONResponse(content=items, headers=headers)
    finish_list_budget(response, budget)
    return response


class DeletedConversation(BaseModel):
    id: str
    deleted_at: datetime


# Declared before /v1/mcp/conversations/{conversation_id} so "deleted" is never read as an id.
@router.get("/v1/mcp/conversations/deleted", response_model=List[DeletedConversation], tags=["mcp"])
def get_deleted_conversations(
    response: Response,
    deleted_since: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
    cursor: Optional[str] = None,
    uid: str = Depends(get_uid_with_mcp_conversations_read),
):
    """Deletion feed for clients that keep copies: ``(deleted_at ASC, id ASC)``, ``X-Next-Cursor`` paging."""
    try:
        since = parse_sync_timestamp(deleted_since, "deleted_since")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        rows, next_cursor = mcp_sync_handlers.deleted_conversations_page_core(
            uid,
            deleted_since=since,
            limit=limit,
            cursor_token=cursor,
            cursor_kind="rest_get_deleted_conversations",
        )
    except ToolExecutionError as e:
        raise _http_error_from_tool_error(e)
    _next_cursor_header(response, next_cursor)
    return [DeletedConversation(**row) for row in rows]


@router.get("/v1/mcp/conversations/search", response_model=List[SimpleConversation], tags=["mcp"])
def search_conversations(
    query: str,
    limit: int = 10,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    timezone: Optional[str] = None,
    uid: str = Depends(get_uid_with_mcp_conversations_read),
):
    logger.info(f"search_conversations {uid} query={sanitize_pii(query)} limit={limit}")

    try:
        start_dt, end_dt, zone = local_date_window(uid, start_date, end_date, timezone)
    except ToolExecutionError as exc:
        raise _http_error_from_tool_error(exc)

    # Summary vectors miss transcript-only phrases; the shared resolver merges
    # transcript-chunk hits and returns lean docs (no photos) for shaping.
    try:
        conversations = mcp_conversation_handlers.search_conversations_core(
            uid,
            query,
            limit=limit,
            start_dt=start_dt,
            end_dt=end_dt,
            extra_field_paths=_REST_CONVERSATION_EXTRA_FIELD_PATHS,
        )
    except ToolExecutionError as e:
        raise _http_error_from_tool_error(e)
    if not conversations:
        return []

    # conversation_card() applies redact_conversation_for_list in place, so a
    # locked row reaches the snippet attacher already stripped of transcript.
    cards = [conversation_card(transcribing_hold.project(conv)) for conv in conversations]
    # Snippets after redaction so locked list rows never leak transcript evidence (#6621).
    conversations = attach_match_snippets_to_conversations(conversations, query)
    for conv, card in zip(conversations, cards):
        card["apps_results"] = conv.get("apps_results") or []
        card["match_snippets"] = [public_transcript_timing(snippet) for snippet in conv.get("match_snippets") or []]
    valid = []
    for card in cards:
        try:
            valid.append(SimpleConversation.model_validate(card))
        except Exception as e:  # noqa: BLE001 - one malformed record must not 500 the page
            transcript_omissions.record_invalid_row('mcp_rest_search', e)
    return [SimpleConversation.model_validate(localize_timestamps(conv.model_dump(), zone)) for conv in valid]


@router.get(
    "/v1/mcp/conversations/{conversation_id}",
    response_model=FullConversation,
    tags=["mcp"],
)
async def get_conversation_by_id(
    conversation_id: str,
    response: Response = None,
    request: Request = None,
    uid: str = Depends(get_uid_with_mcp_conversations_detail_read),
):
    logger.info(f"get_conversation_by_id {uid} {conversation_id}")
    if not mcp_conversation_handlers.is_safe_conversation_id(conversation_id):
        raise HTTPException(status_code=400, detail="conversation_id is not a valid document id")
    budget = list_read_budget_for_request(request, route='mcp_conversation_detail', owner_uid=uid)

    def read_detail() -> FullConversation:
        return _conversation_detail_payload(uid, conversation_id, budget)

    try:
        payload = await _read_within_budget(read_detail, budget)
    except ToolExecutionError as exc:
        finish_list_budget(response, budget)
        raise _http_error_from_tool_error(exc) from exc
    except ListReadBudgetExhausted:
        finish_list_budget(response, budget)
        raise HTTPException(
            status_code=503,
            detail="Conversation read temporarily unavailable. Try again shortly.",
            headers={"Retry-After": "1"},
        ) from None
    finish_list_budget(response, budget)
    return payload


def _conversation_detail_payload(uid: str, conversation_id: str, budget: ListReadBudget) -> FullConversation:
    conversation = mcp_conversation_handlers.fetch_conversation_for_detail(
        uid,
        conversation_id,
        extra_field_paths=_REST_CONVERSATION_DETAIL_EXTRA_FIELD_PATHS,
        budget=budget,
    )
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found. Use the full id from get_conversations.")

    if conversation.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")

    try:
        mcp_conversation_handlers.require_available_transcript(conversation)
    except ToolExecutionError as error:
        raise _http_error_from_tool_error(error) from error
    populate_speaker_names(uid, [conversation], budget=budget)

    # The shared bounded reader keeps released clients' full-transcript reads
    # (4096 segments / 500k chars) while flagging clipped output.
    transcript_segments, truncated = bounded_transcript_segments(
        conversation.get("transcript_segments"),
        max_segments=MCP_REST_CONVERSATION_MAX_SEGMENTS,
        max_chars=MCP_REST_CONVERSATION_MAX_CHARS,
        extra_keys=("speaker_name",),
    )
    payload = conversation_card(transcribing_hold.project(conversation))
    payload["apps_results"] = conversation.get("apps_results") or []
    payload["transcript_segments"] = transcript_segments
    payload["truncated"] = truncated

    # A legacy/poisoned record (e.g. a structured.category no longer in CategoryEnum)
    # must not 500 this single-item fetch via response_model coercion — mirror the
    # per-record guard already used by the list/search siblings above.
    try:
        return FullConversation.model_validate(payload)
    except Exception as e:  # noqa: BLE001 - malformed legacy record must not 500
        logger.warning(f"Conversation {conversation_id} failed MCP response validation: {e}")
        raise HTTPException(status_code=404, detail="Conversation not found")


# ---------------------------------------------------------------------------
# Action items — the user's actionable task layer (to-dos with due dates)
# ---------------------------------------------------------------------------


class SimpleActionItem(BaseModel):
    id: str
    description: str
    completed: bool = False
    created_at: Optional[datetime] = None
    due_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    conversation_id: Optional[str] = None
    source: Optional[str] = None
    owner: Optional[str] = None
    # The updated_since feed includes the persisted revision and a tombstone
    # only on rows with deleted:true. Hard deletes leave no row.
    updated_at: Optional[datetime] = None
    deleted: Optional[bool] = None

    def __getitem__(self, item: str) -> Any:
        return getattr(self, item)


def _validate_simple_action_items(items: Sequence[Any], uid: str) -> List[dict]:
    """Validate each action item individually so one malformed row cannot 500 the whole page."""
    valid_items: List[dict] = []
    for item in items:
        if not isinstance(item, (dict, SimpleActionItem)):
            continue
        try:
            if isinstance(item, dict):
                SimpleActionItem.model_validate(item)
                valid_items.append(item)
            else:
                valid_items.append(item.model_dump())
        except Exception as e:  # noqa: BLE001 - one malformed record must not 500 the page
            item_id = item.get("id") if isinstance(item, dict) else getattr(item, "id", "unknown")
            logger.warning(f"Skipping malformed action item {item_id} for uid {uid}: {e}")
            continue
    return valid_items


@router.get("/v1/mcp/action-items", response_model=List[SimpleActionItem], tags=["mcp"])
def get_action_items(
    response: Response,
    completed: Optional[bool] = None,
    due_start_date: Optional[datetime] = None,
    due_end_date: Optional[datetime] = None,
    limit: int = 100,
    offset: int = 0,
    cursor: Optional[str] = None,
    updated_since: Optional[str] = None,
    uid: str = Depends(get_uid_with_mcp_action_items_read),
    request: Request = None,
):
    logger.info(f"get_action_items {uid} completed={completed} limit={limit} offset={offset}")
    limit = max(1, min(limit, 500))
    offset = max(0, offset)

    sync_since = _parse_updated_since(updated_since)
    if sync_since is not None:
        if completed is not None or due_start_date is not None or due_end_date is not None:
            raise HTTPException(
                status_code=400, detail="completed/due-date filters are not supported with updated_since."
            )
        if offset != 0:
            raise HTTPException(status_code=400, detail="offset is not supported with updated_since; use cursor.")

    budget = list_read_budget_for_request(request, route='mcp_action_items', owner_uid=uid)
    page = dict(limit=limit, cursor_token=cursor, cursor_kind="rest_get_action_items", budget=budget)
    try:
        if sync_since is not None:
            items, next_cursor = mcp_action_item_handlers.action_items_sync_page_core(
                uid, updated_since=sync_since, **page
            )
        else:
            items, next_cursor = mcp_action_item_handlers.action_items_list_page_core(
                uid, completed=completed, due_start=due_start_date, due_end=due_end_date, offset=offset, **page
            )
    except (DeadlineExceeded, ListReadBudgetExhausted, ConversationMarkersUnavailable):
        budget.mark_partial()
        raise _http_error_from_tool_error(mcp_action_item_handlers.action_items_unavailable()) from None
    except ToolExecutionError as e:
        error = _http_error_from_tool_error(e)
        if error.status_code == 503:
            budget.mark_partial()
        raise error from e
    finally:
        finish_list_budget(response, budget)
    _next_cursor_header(response, next_cursor)
    return _validate_simple_action_items(items, uid)


class McpCreateActionItem(BaseModel):
    description: str
    due_at: Optional[datetime] = None
    completed: bool = False


class McpUpdateActionItem(BaseModel):
    description: Optional[str] = None
    due_at: Optional[datetime] = None


def _action_item_http_error(exc: ToolExecutionError) -> HTTPException:
    """Map a shared action-item handler error to the released REST statuses."""
    if exc.http_status is not None:
        status_code = exc.http_status
    elif exc.analytics_authorization_denied:
        status_code = 403
    elif exc.analytics_rate_limited:
        status_code = 429
    else:
        status_code = {
            -32602: 422,
            -32000: 422,
            -32001: 404,
            -32002: 402,
            # -32009 is the "temporarily unavailable" domain code (index still
            # building, store outage) — it maps to a retryable 503, not a 500.
            -32009: 503,
        }.get(exc.code, 500)
    headers = {"Retry-After": _REST_RETRY_AFTER} if status_code in (429, 503) else None
    return HTTPException(status_code=status_code, detail=exc.message, headers=headers)


def _call_action_item_handler(tool_name: str, uid: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    spec = spec_for_tool(tool_name)
    assert spec is not None
    try:
        return spec.handler(uid, arguments, None)
    except ToolExecutionError as e:
        raise _action_item_http_error(e)


@router.get("/v1/mcp/action-items/search", response_model=List[SimpleActionItem], tags=["mcp"])
def search_action_items(
    query: str,
    limit: int = 10,
    uid: str = Depends(get_uid_with_mcp_action_items_read),
):
    logger.info(f"search_action_items {uid} limit={limit}")
    result = _call_action_item_handler("search_action_items", uid, {"query": query, "limit": limit})
    action_items = result.get("action_items") if isinstance(result, dict) else []
    return _validate_simple_action_items(action_items or [], uid)


@router.post("/v1/mcp/action-items", response_model=SimpleActionItem, tags=["mcp"])
def create_action_item(
    body: McpCreateActionItem,
    uid: str = Depends(with_rate_limit(get_uid_with_mcp_action_items_write, "action_items:write")),
):
    logger.info(f"create_action_item {uid} completed={body.completed} has_due={body.due_at is not None}")
    result = _call_action_item_handler(
        "create_action_item",
        uid,
        {"description": body.description, "due_at": body.due_at, "completed": body.completed},
    )
    return result["action_item"]


@router.post("/v1/mcp/action-items/{action_item_id}/complete", response_model=SimpleActionItem, tags=["mcp"])
def complete_action_item(
    action_item_id: str,
    completed: bool = True,
    uid: str = Depends(with_rate_limit(get_uid_with_mcp_action_items_write, "action_items:write")),
):
    logger.info(f"complete_action_item {uid} id={action_item_id} completed={completed}")
    result = _call_action_item_handler(
        "complete_action_item", uid, {"action_item_id": action_item_id, "completed": completed}
    )
    return result["action_item"]


@router.patch("/v1/mcp/action-items/{action_item_id}", response_model=SimpleActionItem, tags=["mcp"])
def update_action_item(
    action_item_id: str,
    body: McpUpdateActionItem,
    uid: str = Depends(with_rate_limit(get_uid_with_mcp_action_items_write, "action_items:write")),
):
    logger.info(f"update_action_item {uid} id={action_item_id}")
    result = _call_action_item_handler(
        "update_action_item",
        uid,
        {"action_item_id": action_item_id, "description": body.description, "due_at": body.due_at},
    )
    return result["action_item"]


@router.delete("/v1/mcp/action-items/{action_item_id}", tags=["mcp"], response_model=McpStatusResponse)
def delete_action_item(
    action_item_id: str,
    uid: str = Depends(with_rate_limit(get_uid_with_mcp_action_items_write, "action_items:write")),
):
    logger.info(f"delete_action_item {uid} id={action_item_id}")
    _call_action_item_handler("delete_action_item", uid, {"action_item_id": action_item_id})
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Goals — the user's stated objectives
# ---------------------------------------------------------------------------


@router.get("/v1/mcp/goals", tags=["mcp"], response_model=List[Dict[str, Any]])
def get_goals(
    include_inactive: bool = False,
    uid: str = Depends(get_uid_with_mcp_goals_read),
):
    logger.info(f"get_goals {uid} include_inactive={include_inactive}")
    # Shared with the hosted MCP tool of the same name; the REST response is
    # the unwrapped list while the tool wraps it in {"goals": [...]}.
    spec = spec_for_tool("get_goals")
    assert spec is not None
    return spec.handler(uid, {"include_inactive": include_inactive}, None)["goals"]


# ---------------------------------------------------------------------------
# Chat — the user's prior conversations with Omi (intent / preferences signal)
# ---------------------------------------------------------------------------


class SimpleChatMessage(BaseModel):
    id: str
    text: str
    sender: str
    type: Optional[str] = None
    created_at: Optional[datetime] = None

    input_source: Optional[Literal["voice_upload"]] = None


@router.get("/v1/mcp/chat", response_model=List[SimpleChatMessage], response_model_exclude_unset=True, tags=["mcp"])
def get_chat_messages(
    response: Response,
    limit: int = 50,
    offset: int = 0,
    cursor: Optional[str] = None,
    uid: str = Depends(get_uid_with_mcp_chat_read),
):
    logger.info(f"get_chat_messages {uid} limit={limit} offset={offset}")
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    result = _call_tool_handler(
        "get_chat_messages",
        uid,
        {"limit": limit, "offset": offset, "cursor": cursor},
    )
    _next_cursor_header(response, result.get("next_cursor"))
    return result["messages"]


class VoiceChatWake(BaseModel):
    cursor: str
    message_ids: List[str]


@router.get("/v1/mcp/chat/wait", response_model=VoiceChatWake, tags=["mcp"])
async def wait_for_voice_chat_messages(
    request: Request,
    response: Response,
    after: str = Query("0-1", pattern=r"^[0-9]{1,19}-[0-9]{1,19}$"),
    wait_seconds: int = Query(20, ge=1, le=50),
    uid: str = Depends(get_uid_with_mcp_chat_read),
):
    """Wait for recent voice uploads on this account. Read message bodies through GET /v1/mcp/chat."""
    response.headers["Cache-Control"] = "private, no-store"
    try:
        cursor, ids = await voice_chat_wake.wait_for_voice(uid, after, wait_seconds)
    except voice_chat_wake.WaitUnavailable as exc:
        exc.log_refusal('chat')
        raise HTTPException(503, "Voice wake temporarily unavailable", headers={"Retry-After": "5"}) from None
    if ids:
        # Scope, key revocation, and deletion may change during the wait.
        auth = await dependencies.get_mcp_api_key_auth(request.headers.get("Authorization", ""), request, response)
        if auth.uid != uid or not has_scope(auth.scopes, TOOL_REQUIRED_SCOPE["get_chat_messages"]):
            raise HTTPException(status_code=403, detail="Chat access is no longer available")
    return VoiceChatWake(cursor=cursor, message_ids=ids)


# ---------------------------------------------------------------------------
# People — the contacts/speakers the user interacts with
# ---------------------------------------------------------------------------


class SimplePerson(BaseModel):
    id: str
    name: str
    created_at: Optional[datetime] = None
    speech_sample_transcripts: List[str] = []

    def __getitem__(self, item: str) -> Any:
        return getattr(self, item)


class McpPersonRenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)


class McpPersonMutationResponse(BaseModel):
    success: bool
    person_id: str
    name: Optional[str] = None
    dismissed: Optional[bool] = None


@router.get("/v1/mcp/people", response_model=List[SimplePerson], tags=["mcp"])
def get_people(uid: str = Depends(get_uid_with_mcp_people_read)):
    logger.info(f"get_people {uid}")
    # Shared with the hosted MCP tool of the same name; identical privacy
    # cleaning via utils.mcp_data.clean_person, unwrapped to the REST list.
    spec = spec_for_tool("get_people")
    assert spec is not None
    result = spec.handler(uid, {}, None)
    raw_people = result.get("people", []) if isinstance(result, dict) else []
    valid_people: List[dict] = []
    for person in raw_people:
        if not isinstance(person, (dict, SimplePerson)):
            continue
        try:
            if isinstance(person, dict):
                SimplePerson.model_validate(person)
                valid_people.append(person)
            else:
                valid_people.append(person.model_dump())
        except Exception as e:  # noqa: BLE001 - one malformed record must not 500 the page
            person_id = person.get("id") if isinstance(person, dict) else getattr(person, "id", "unknown")
            logger.warning(f"Skipping malformed person {person_id} for uid {uid}: {e}")
            continue
    return valid_people


@router.patch(
    "/v1/mcp/people/{person_id}/name",
    response_model=McpPersonMutationResponse,
    tags=["mcp"],
)
def rename_person(
    person_id: str,
    request: McpPersonRenameRequest,
    uid: str = Depends(get_uid_with_mcp_people_rename),
):
    person_id = person_id.strip()
    if not person_id:
        raise HTTPException(status_code=422, detail="person_id is required")
    normalized_name = normalized_person_alias(request.name)
    if normalized_name is None:
        raise HTTPException(status_code=422, detail="name must contain 1 to 128 characters")
    if not users_db.update_person(uid, person_id, normalized_name):
        raise HTTPException(status_code=404, detail="Person not found")
    return {"success": True, "person_id": person_id, "name": normalized_name}


@router.post(
    "/v1/mcp/people/{person_id}/dismiss",
    response_model=McpPersonMutationResponse,
    responses={404: {"description": "Person not found"}},
    tags=["mcp"],
)
def dismiss_person(person_id: str, uid: str = Depends(get_uid_with_mcp_people_cleanup)):
    person_id = person_id.strip()
    if not person_id:
        raise HTTPException(status_code=422, detail="person_id is required")
    if not users_db.dismiss_person(uid, person_id):
        raise HTTPException(status_code=404, detail="Person not found")
    return {"success": True, "person_id": person_id, "dismissed": True}


# ---------------------------------------------------------------------------
# Screen activity — desktop Rewind (app, window title, OCR text)
# ---------------------------------------------------------------------------


@router.get(
    "/v1/mcp/screen-activity",
    tags=["mcp"],
    response_model=Union[List[McpScreenActivityRow], McpScreenActivitySummaryResponse],
)
def get_screen_activity(
    response: Response,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    app: Optional[str] = None,
    summary: bool = False,
    limit: int = 200,
    cursor: Optional[str] = None,
    timezone: Optional[str] = None,
    timestamp_format: Optional[str] = None,
    uid: str = Depends(get_uid_with_mcp_screen_activity_read),
):
    logger.info(f"get_screen_activity {uid} summary={summary} app={app} limit={limit}")
    limit = max(1, min(limit, 200))
    try:
        start_date, end_date, zone = rest_datetime_window(uid, start_date, end_date, timezone)
        result = mcp_other_handlers.screen_activity_core(
            uid,
            start=start_date,
            end=end_date,
            app=app,
            summary=summary,
            group_by="none",
            limit=limit,
            cursor_token=cursor,
            cursor_kind="rest_get_screen_activity",
            timezone_name=str(zone),
            timestamp_format=timestamp_format,
            use_iso_offset=timezone is not None,
        )
    except ToolExecutionError as e:
        raise _http_error_from_tool_error(e)
    _next_cursor_header(response, result.get("next_cursor"))
    if summary:
        return result
    return result["screen_activity"]


# ---------------------------------------------------------------------------
# Daily summaries — Omi's per-day digest of the user's life
# ---------------------------------------------------------------------------


@router.get("/v1/mcp/daily-summaries", tags=["mcp"], response_model=List[Dict[str, Any]])
def get_daily_summaries(
    response: Response,
    limit: int = 30,
    offset: int = 0,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    cursor: Optional[str] = None,
    timezone: Optional[str] = None,
    auth: ApiKeyAuth = Depends(get_auth_with_mcp_conversations_read),
):
    uid = auth.uid
    logger.info(f"get_daily_summaries {uid} limit={limit} offset={offset}")
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    auth_context = build_mcp_default_memory_read_context(
        McpVerifiedAuth(
            uid=auth.uid,
            app_id=auth.app_id,
            key_id=auth.key_id,
            scopes=tuple(auth.scopes or ()),
        )
    )
    result = _call_tool_handler(
        "get_daily_summaries",
        uid,
        {
            "limit": limit,
            "offset": offset,
            "start_date": start_date,
            "end_date": end_date,
            "cursor": cursor,
            "timezone": timezone,
        },
        auth_context=auth_context,
    )
    _next_cursor_header(response, result.get("next_cursor"))
    return result["daily_summaries"]
