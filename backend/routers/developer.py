"""Developer-platform API (/v1/dev/*): transcript ingestion into conversations,
plus memories, action items, facts, folders, apps and people for SDK clients.

This is a released-client surface: request/response shapes are consumed by the
shipped Python CLI SDK (sdks/python-cli) and external tooling, and the
from-segments intake carries capture evidence lineage, so compatibility rules
apply here that do not apply to app-facing routes.
"""

from utils.conversations.layer import read_product as read_product_conversation
from models.developer_transcript import SimpleTranscriptSegment
from routers import developer_segments
from routers.developer_segments_models import (
    CreateConversationFromTranscriptRequest,
    DevTranscriptSegment,
    CaptureEvidenceLineage,
    CaptureEvidenceLineageUnit,
)
import asyncio
import hashlib
import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from functools import partial
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from enum import Enum
from typing import Any, List, Literal, Optional

from fastapi import APIRouter, HTTPException, Depends, Query, Request, Response
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError, field_validator, model_serializer

import database.folders as folders_db
import database.conversations as conversations_db
from database.conversation_markers import ConversationMarkersUnavailable, has_markers
import database.action_items as action_items_db
from utils.action_item_visibility import MARKER_RESERVE_SECONDS, visible_action_items
import database.goals as goals_db
import database.users as users_db
import database.daily_summaries as daily_summaries_db
from database._client import db
from database.conversation_epoch import EpochWriter, bump_conversation_epoch
from database import conversation_tombstones, desktop_conflict
from database.firestore_read_metrics import FirestoreReadSite

from models.calendar_context import DevCalendarMeetingContext
from models.folder import Folder
from models.goal import GoalHistoryEntryResponse, GoalMetric
from models.daily_summary import DailySummariesResponse, DailySummaryResponse
from utils.daily_summary_validation import DailySummaryUnavailable, read_daily_summary_page, require_daily_summary
from utils.client_device import resolve_client_device_from_request
from utils.product_metrics import extract_app_build, extract_client_kind, record_product_event
from utils.goals_response import list_developer_goals, normalize_goal_history_entry, normalize_goal_response
from models.memories import MemoryCategory, Memory, MemoryDB
from utils.free_tier_processing_policy import client_summaries_at_cap_enabled
from models.client_processing import ClientProcessing
from config.action_item_reminder_triggers import action_item_write_affects_reminder
from utils.capture_evidence import MAX_ENVELOPE_BYTES
from utils.metrics import OMI_CAPTURE_EVIDENCE_ENVELOPES_TOTAL
from models.conversation import (
    Conversation as OmiConversation,
    CreateConversation,
    ExternalIntegrationCreateConversation,
)
from models.conversation_enums import (
    CategoryEnum,
    ConversationSource,
    ConversationStatus,
    ExternalIntegrationConversationSource,
)
from models.geolocation import Geolocation, GeolocationInput, validated_geolocation_or_none
from models.structured import Structured
from utils.conversations.render import populate_speaker_names, populate_folder_names
from models.transcript_segment import TranscriptSegment
from dependencies import (
    ApiKeyAuth,
    get_api_key_auth,
    check_conversation_transcript_read_limit,
    get_auth_with_conversation_detail_read,
    get_auth_with_conversations_read,
    get_uid_with_conversations_read,
    get_uid_with_conversations_read_ask,
    get_uid_with_conversations_from_segments_write,
    get_auth_for_conversation_delete,
    get_uid_with_conversations_write,
    get_developer_memory_default_memory_batch_write_context,
    get_developer_memory_default_memory_read_context,
    get_developer_memory_default_memory_write_auth_context,
    get_developer_memory_default_memory_write_context,
    get_developer_memory_default_memory_create_context,
    get_uid_with_action_items_read,
    get_uid_with_action_items_write,
    get_uid_with_goals_read,
    get_uid_with_goals_write,
)
from utils.apps import update_personas_async
from utils.log_sanitizer import sanitize
from utils.other.endpoints import with_rate_limit, get_current_user_uid
from utils.other.from_segments_503 import FromSegments503Route
from utils.other.raise_site import serialized_detail_bytes
from utils.llm.gateway_error_contract import (
    is_byok_account_state_http_exception,
    is_retryable_processing_http_exception,
    retryable_processing_response,
    retryable_provider_failure_http_exception,
)
from utils.other.list_budget import (
    CONVERSATION_SEARCH_READ_BUDGET_SECONDS,
    ListReadBudgetExhausted,
    REQUEST_STARTED_MONOTONIC_STATE_KEY,
    finish_list_budget,
    list_read_budget_for_request,
)
from utils.observability.external_lists import (
    observe_action_items_page,
    observe_action_items_rows,
    observe_action_items_shape,
)
from utils.observability.firestore_request_reads import ReadComponent, read_component
from utils import external_list_reads as external_lists
from utils import external_polling_cache as polling_cache
from utils.developer_item_reads import project_structured_defaults, read_conversation_item, redact_developer_summaries
from utils.batch_pipeline.realtime_webhooks import ON_DEVICE_SESSION_PREFIX, dispatch_uploaded_transcript
from utils.conversations import history_gate, media_disclosure, transcribing_hold
from utils.conversations.cloud_sync import setting_at_creation
from utils.conversations.deleted_upload import remove_deleted_upload_or_retry
from config.home import home_transcription_presentation_gate_enabled
from utils.mcp_server.handlers.conversations import conversation_cards_page_core
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.helpers import conversation_participants
from utils.notifications import send_action_item_data_message, sync_action_item_reminder
from utils.byok import has_byok_keys, has_own_llm_key
from utils.other.request_deadline import own_key_upload_active, own_key_upload_budget, require_request_budget
from utils.cloud_tasks import is_listen_finalization_dispatch_configured, is_listen_finalization_dispatch_enabled
from utils.conversations.process_conversation import process_conversation
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.projection_payload import (
    client_processing_mutation,
    omit_null_processing_state,
    sanitize_untrusted_provenance_field,
    strip_client_processing,
)
from utils.conversations.transcript_hash import (
    stored_transcript_segment,
    transcript_sha256_for_binding,
)
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations.location import resolve_geolocation
from utils.conversations.search import ConversationSearchUnavailableError, search_conversations
import database.vector_db as vector_db
from utils.conversations.factory import deserialize_conversations
from utils.llm.chat import qa_rag
from utils.conversations.meeting_receipt import (
    projected_meeting_treatment_eligible,
    record_finalized_meeting_receipt,
)
from utils.executors import (
    db_executor,
    from_segments_executor,
    postprocess_executor,
    run_blocking,
    start_background_task,
)
from utils.external_read_contract import ignore_unknown_query, pagination_headers, utc_window
from utils.request_validation import HistoryDays
from utils.llm.memories import identify_category_for_memory
from utils.memory.developer_memory_list import read_developer_memories
from utils.memory.canonical_memory_adapter import CanonicalVisibilityRetryError
from utils.memory.memory_service import MemoryService, fetch_memory_dict, visibility_retry_http_exception
from testing.parity_pack_v0.live_capture import capture_memory_write
from utils.memory.memory_system import MemorySystem
from utils.memory.product_authorization import (
    ProductAuthorizationContext,
    authorize_memory_external_default_memory_read,
    authorize_memory_external_default_memory_write,
)
import logging

logger = logging.getLogger(__name__)

router = APIRouter(route_class=FromSegments503Route)
FROM_SEGMENTS_CLAIM_STALE_AFTER = timedelta(minutes=15)
# Released clients treat a 200 as the finished conversation (the iOS on-device runner stores
# that snapshot), so the upload answers 200 only once the notes exist. It waits this long,
# then answers the retryable 503 while the durable job carries on.
FROM_SEGMENTS_RESPONSE_WAIT_SECONDS = 20.0
# An upload with no session id and no start time gets a new identity each time it is sent, so a
# retry would store it twice. Its one response waits for the notes.
FROM_SEGMENTS_UNREPEATABLE_WAIT_SECONDS = 300.0
FROM_SEGMENTS_POLL_SECONDS = 1.0

_FROM_SEGMENTS_CONVERSATION_NAMESPACE = uuid.UUID('fb2f1f36-3c84-47a4-9c62-b3f6fdb3fd13')


class DeveloperSuccessResponse(BaseModel):
    success: bool


DEVELOPER_MEMORY_ACCESS_NOT_READY = 'developer_memory_access_not_ready'


def _developer_memory_access_not_ready_detail(reason: Optional[str]) -> dict:
    return {
        'enabled': False,
        'code': DEVELOPER_MEMORY_ACCESS_NOT_READY,
        'message': (
            'Developer Memory API access is not enabled for this account. '
            'Your API key can be valid and correctly scoped; this endpoint also requires server-side memory '
            'readiness. Try again after access is enabled, or contact Omi support if it remains unavailable.'
        ),
        'reason': reason,
        'consumer': 'developer_api',
        'archive_default_visible': False,
        'archive_capability': False,
    }


def _developer_request_ip(request: Request) -> Optional[str]:
    client = getattr(request, 'client', None)
    if not client:
        return None
    return client.host


def _audit_developer_read(
    *,
    request: Optional[Request],
    auth: ApiKeyAuth,
    operation: str,
    status: int,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    include_transcript: Optional[bool] = None,
    returned_count: Optional[int] = None,
    resource_id: Optional[str] = None,
):
    if request is None or not hasattr(request, 'url') or not hasattr(request, 'headers'):
        return
    logger.info(
        "developer_api_read operation=%s path=%s status=%s uid=%s app_id=%s key_id=%s remote_ip=%s "
        "user_agent=%s limit=%s offset=%s include_transcript=%s returned_count=%s resource_id=%s",
        operation,
        request.url.path,
        status,
        auth.uid,
        auth.app_id or 'unknown_app',
        auth.key_id or 'unknown_key',
        _developer_request_ip(request),
        sanitize(request.headers.get('user-agent')),
        limit,
        offset,
        include_transcript,
        returned_count,
        sanitize(resource_id) if resource_id else None,
    )


# ******************************************************
# *********************** MEMORIES *********************
# ******************************************************


def _coerce_required_memory_id(value) -> str:
    if not value and value != 0:
        raise ValueError('id is required')
    return str(value)


def _coerce_optional_memory_datetime(value) -> Optional[datetime]:
    if value in [None, '']:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    return None


class DeveloperMemory(BaseModel):
    model_config = ConfigDict(title='DeveloperMemory')

    id: str
    content: str = ''
    category: MemoryCategory = MemoryCategory.interesting
    visibility: Optional[str] = 'private'
    tags: List[str] = Field(default_factory=list)
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    manually_added: bool = False
    reviewed: bool = False
    user_review: Optional[bool] = None
    edited: bool = False
    scoring: Optional[str] = None

    @field_validator('id', mode='before')
    def coerce_id(cls, value):
        return _coerce_required_memory_id(value)

    @field_validator('content', mode='before')
    def coerce_content(cls, value):
        if value is None:
            return ''
        return str(value)

    @field_validator('category', mode='before')
    def coerce_category(cls, value):
        if isinstance(value, MemoryCategory):
            return value
        try:
            return MemoryCategory(value)
        except (TypeError, ValueError):
            return MemoryCategory.interesting

    @field_validator('visibility', mode='before')
    def coerce_visibility(cls, value):
        return value if value in ['public', 'private'] else 'private'

    @field_validator('tags', mode='before')
    def coerce_tags(cls, value):
        if not isinstance(value, list):
            return []
        return [str(tag) for tag in value if tag is not None]

    @field_validator('created_at', 'updated_at', mode='before')
    def coerce_datetime(cls, value):
        return _coerce_optional_memory_datetime(value)

    @field_validator('manually_added', 'reviewed', 'edited', mode='before')
    def coerce_bool(cls, value):
        if isinstance(value, bool):
            return value
        if value in [None, '']:
            return False
        if isinstance(value, str):
            return value.lower() in ['true', '1', 'yes']
        return bool(value)

    @field_validator('user_review', mode='before')
    def coerce_optional_bool(cls, value):
        if value in [None, '']:
            return None
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.lower() in ['true', '1', 'yes']
        return bool(value)

    @field_validator('scoring', mode='before')
    def coerce_scoring(cls, value):
        if value is None:
            return None
        return str(value)


class DeveloperMemoryVectorItem(BaseModel):
    model_config = ConfigDict(extra='allow')

    id: str
    content: str = ''
    category: Optional[str] = None
    relevance_score: Optional[float] = None


class DeveloperMemoryVectorPolicy(BaseModel):
    consumer: str
    app_has_default_memory_grant: bool
    archive_capability: bool
    raw_provenance_capability: bool


class DeveloperMemoryVectorSearchResponse(BaseModel):
    items: List[DeveloperMemoryVectorItem] = Field(default_factory=list)
    returned_count: int
    archive_default_visible: bool
    effective_limit: int = 20
    search_coverage: str = "eligible_indexed_memories"
    message: Optional[str] = None
    policy: DeveloperMemoryVectorPolicy


# Backward-compatible name used by unit tests and older docs.
CleanerMemory = DeveloperMemory


class CreateMemoryRequest(BaseModel):
    model_config = ConfigDict(title='CreateMemoryRequest')

    content: str = Field(description="The content of the memory", min_length=1, max_length=500)
    category: Optional[MemoryCategory] = Field(
        default=None, description="Memory category: interesting, system, or manual (auto-categorized if not provided)"
    )
    visibility: str = Field(default='private', description="Visibility: public or private")
    tags: List[str] = Field(default=[], description="Tags associated with the memory")


class UpdateMemoryRequest(BaseModel):
    model_config = ConfigDict(title='UpdateMemoryRequest')

    content: Optional[str] = Field(default=None, description="New content for the memory", min_length=1, max_length=500)
    visibility: Optional[str] = Field(default=None, description="New visibility: public or private")
    tags: Optional[List[str]] = Field(default=None, description="New tags for the memory")
    category: Optional[MemoryCategory] = Field(default=None, description="New category for the memory")


class BatchMemoriesRequest(BaseModel):
    model_config = ConfigDict(title='BatchMemoriesRequest')

    memories: List[CreateMemoryRequest] = Field(description="List of memories to create", max_length=25)


class BatchMemoriesResponse(BaseModel):
    model_config = ConfigDict(title='BatchMemoriesResponse')

    memories: List[DeveloperMemory]
    created_count: int


@router.get(
    "/v1/dev/user/memories",
    tags=["Memories"],
    response_model=List[DeveloperMemory],
    operation_id="listMemories",
)
def get_memories(
    auth_context: ProductAuthorizationContext = Depends(get_developer_memory_default_memory_read_context),
    limit: int = 25,
    offset: int = 0,
    categories: Optional[str] = None,
    request: Request = None,  # type: ignore[assignment]
    response: Response = None,  # type: ignore[assignment]
):
    ignore_unknown_query(request, {"limit", "offset", "categories"}, response)
    uid = auth_context.uid
    # Clamp pagination so a negative value cannot reach Firestore (which raises -> HTTP 500) and an
    # oversized limit cannot stream the whole collection. Mirrors the GET /v3/memories hardening.
    offset, limit = external_lists.clamp_list_page(offset, limit, 1000)
    category_list = []
    if categories:
        try:
            category_list = [MemoryCategory(c.strip()) for c in categories.split(",") if c.strip()]
        except ValueError as e:
            logger.error(f"Invalid category in developer memories: {type(e).__name__}")
            raise HTTPException(status_code=400, detail="Invalid category. Please provide a valid category.")

    app_key_grant = authorize_memory_external_default_memory_read(auth_context, db_client=db)
    if not app_key_grant.allowed:
        raise HTTPException(
            status_code=app_key_grant.status_code,
            detail={
                "enabled": False,
                "reason": app_key_grant.reason,
                "consumer": "developer_api",
                "archive_default_visible": False,
                "archive_capability": False,
                "app_id": auth_context.app_id,
                "key_id": auth_context.key_id,
            },
        )

    service = MemoryService(db_client=db)
    allowed = {category.value for category in category_list} if category_list else None
    if offset + limit > 5000:
        raise HTTPException(status_code=413, detail="Memory pagination window exceeded")
    budget = list_read_budget_for_request(request, route='developer-memories', owner_uid=uid, context=auth_context)
    cached = external_lists.cached_external_list(request, response, auth_context, locals())
    if cached is not None:
        return cached
    read_limit = min(limit + 1, 5000 - offset)
    try:
        memories = read_developer_memories(
            service,
            uid,
            limit=read_limit,
            offset=offset,
            allowed=allowed,
            budget=budget,
            response_model=CleanerMemory,
            logger=logger,
        )
    except ConversationMarkersUnavailable as exc:
        raise HTTPException(503, detail='Memories temporarily unavailable', headers={'Retry-After': '1'}) from exc
    if offset + limit == 5000 and len(memories) == limit:
        # The compatibility reader cannot probe beyond this window. Signal
        # incomplete coverage without introducing a newly failing lookahead.
        budget.mark_exhausted('documents')
    finish_list_budget(response, budget)
    pagination_headers(
        response,
        limit=limit,
        has_more=len(memories) > limit or budget.truncated,
        next_offset=offset + min(len(memories), limit) if memories and offset + len(memories) < 5000 else None,
    )
    return memories[:limit]


@router.get(
    "/v1/dev/user/memories/vector/search",
    tags=["developer"],
    response_model=DeveloperMemoryVectorSearchResponse,
)
def search_memories_vector(
    auth_context: ProductAuthorizationContext = Depends(get_developer_memory_default_memory_read_context),
    query: str = Query(..., min_length=1),
    limit: int = Query(10, ge=1, le=100),
):
    """Search developer-readable default memory memory through hydrated vector candidates.

    By default, keyword search covers the 32 newest old-format memories and vector search skips old-format memories.

    This narrow developer API vector endpoint fails closed unless the authenticated
    Developer API app/key has a verified memories.read scope and a persisted app/key
    default-read grant. Vector hits are hydrated through the universal repository
    against authoritative
    `users/{uid}/memory_items` before returning results, so stale Short-term and
    Archive remain unavailable by default.
    """

    uid = auth_context.uid

    app_key_grant = authorize_memory_external_default_memory_read(auth_context, db_client=db)
    if not app_key_grant.allowed:
        raise HTTPException(
            status_code=app_key_grant.status_code,
            detail={
                'enabled': False,
                'reason': app_key_grant.reason,
                'consumer': 'developer_api',
                'archive_default_visible': False,
                'archive_capability': False,
                'app_id': auth_context.app_id,
                'key_id': auth_context.key_id,
            },
        )

    matches = MemoryService(db_client=db).search(uid, query, limit=min(limit, 20))
    items = [
        {
            'id': match.memory.id,
            'content': match.memory.content,
            'category': (
                match.memory.category.value if hasattr(match.memory.category, 'value') else match.memory.category
            ),
            'relevance_score': round(match.score, 4),
        }
        for match in matches
    ]
    return {
        'items': items,
        'effective_limit': min(limit, 20),
        'search_coverage': 'eligible_indexed_memories',
        'message': (
            'No eligible indexed matches; use the memory list to inspect unindexed content.' if not items else None
        ),
        'returned_count': len(items),
        'archive_default_visible': False,
        'policy': {
            'consumer': 'developer_api',
            'app_has_default_memory_grant': True,
            'archive_capability': False,
            'raw_provenance_capability': False,
        },
    }


@router.post("/v1/dev/user/memories", response_model=DeveloperMemory, tags=["Memories"], operation_id="createMemory")
def create_memory(
    request: CreateMemoryRequest,
    auth_context: ProductAuthorizationContext = Depends(get_developer_memory_default_memory_create_context),
):
    """
    Create a new memory for the authenticated user.

    - **content**: The content of the memory (1-500 characters)
    - **category**: Memory category (auto-categorized if not provided)
    - **visibility**: Visibility: public or private (default: private)
    - **tags**: List of tags associated with the memory

    A memory is identified by its text. Sending text the user already has (ignoring surrounding
    whitespace; case-sensitive) returns that memory unchanged, so retries are safe without extra
    headers. Use PATCH to change an existing memory's fields. After a delete, the same text creates
    a new memory.
    """
    if not request.content or len(request.content.strip()) == 0:
        raise HTTPException(status_code=422, detail="content cannot be empty")

    # Fail closed: a legacy/read-only Developer key (no persisted memories.write
    # grant) must not mutate canonical memories. The canonical branch skips the
    # legacy write guard inside create_external_memory(), so the grant check must
    # run first for both canonical and legacy paths.
    write_grant = authorize_memory_external_default_memory_write(auth_context, db_client=db)
    if not write_grant.allowed:
        raise HTTPException(
            status_code=write_grant.status_code,
            detail=write_grant.observability,
        )
    uid = auth_context.uid

    category = request.category if request.category else identify_category_for_memory(request.content.strip())

    memory = Memory(
        content=request.content.strip(),
        category=category,
        visibility=request.visibility,
        tags=request.tags,
    )
    memory_db = MemoryDB.from_memory(memory, uid, None, True)
    memory_db = MemoryService(db_client=db).create_external_memory(
        uid,
        memory_db,
        memory_system=MemorySystem.CANONICAL,
        consumer='developer_api',
        operation='create_memory',
        upsert_vector=False,
        require_canonical_promotion=True,
    )
    capture_memory_write(
        principal_id=uid,
        source="developer_memory_create",
        session_id=memory_db.id,
        memories=[memory_db],
    )
    if memory.visibility == 'public':
        postprocess_executor.submit(update_personas_async, uid)
    return DeveloperMemory(
        id=memory_db.id,
        content=memory_db.content,
        category=memory_db.category,
        visibility=memory_db.visibility,
        tags=memory_db.tags,
        created_at=memory_db.created_at,
        updated_at=memory_db.updated_at,
        manually_added=memory_db.manually_added,
    )


@router.post(
    "/v1/dev/user/memories/batch",
    response_model=BatchMemoriesResponse,
    tags=["Memories"],
    operation_id="createMemoriesBatch",
)
def create_memories_batch(
    request: BatchMemoriesRequest,
    auth_context: ProductAuthorizationContext = Depends(get_developer_memory_default_memory_batch_write_context),
):
    """
    Create multiple memories in a batch.

    - **memories**: List of memories to create (max 25)

    Items follow the single-create rule: text the user already has returns the existing memory at
    that position, so a retried batch creates nothing twice. `created_count` is the number of
    memories returned.
    """
    # Fail closed: a legacy/read-only Developer key (no persisted memories.write
    # grant) must not mutate canonical memories. Gated before any memory
    # construction so rejected requests build no side effects.
    write_grant = authorize_memory_external_default_memory_write(auth_context, db_client=db)
    if not write_grant.allowed:
        raise HTTPException(
            status_code=write_grant.status_code,
            detail=write_grant.observability,
        )
    uid = auth_context.uid

    if not request.memories:
        return BatchMemoriesResponse(memories=[], created_count=0)

    if len(request.memories) > 25:
        raise HTTPException(status_code=422, detail="Maximum 25 memories per batch request")

    memory_dbs = []
    has_public = False

    for mem_req in request.memories:
        if not mem_req.content or len(mem_req.content.strip()) == 0:
            raise HTTPException(status_code=422, detail="All memories must have non-empty content")
        category = mem_req.category if mem_req.category else identify_category_for_memory(mem_req.content.strip())
        memory = Memory(
            content=mem_req.content.strip(),
            category=category,
            visibility=mem_req.visibility,
            tags=mem_req.tags,
        )
        memory_db = MemoryDB.from_memory(memory, uid, None, True)
        memory_dbs.append(memory_db)
        if memory.visibility == 'public':
            has_public = True

    created_dbs = MemoryService(db_client=db).create_external_memory_batch(
        uid,
        memory_dbs,
        memory_system=MemorySystem.CANONICAL,
        consumer='developer_api',
        operation='batch_create_memories',
        upsert_vectors=False,
        require_canonical_promotion=True,
    )
    capture_memory_write(
        principal_id=uid,
        source="developer_memory_batch_create",
        session_id=str(uuid.uuid4()),
        memories=created_dbs,
    )
    if has_public:
        postprocess_executor.submit(update_personas_async, uid)

    created_memories = [
        DeveloperMemory(
            id=mem.id,
            content=mem.content,
            category=mem.category,
            visibility=mem.visibility,
            tags=mem.tags,
            created_at=mem.created_at,
            updated_at=mem.updated_at,
            manually_added=mem.manually_added,
        )
        for mem in created_dbs
    ]
    return BatchMemoriesResponse(memories=created_memories, created_count=len(created_memories))


@router.delete(
    "/v1/dev/user/memories/{memory_id}",
    tags=["Memories"],
    operation_id="deleteMemory",
    response_model=DeveloperSuccessResponse,
)
def delete_memory(
    memory_id: str,
    auth_context: ProductAuthorizationContext = Depends(get_developer_memory_default_memory_write_context),
):
    """
    Delete a memory by ID.

    - **memory_id**: The ID of the memory to delete
    """
    # Fail closed: a legacy/read-only Developer key (no persisted memories.write
    # grant) must not mutate canonical memories.
    write_grant = authorize_memory_external_default_memory_write(auth_context, db_client=db)
    if not write_grant.allowed:
        raise HTTPException(
            status_code=write_grant.status_code,
            detail=write_grant.observability,
        )
    uid = auth_context.uid

    MemoryService(db_client=db).delete_external_memory(
        uid,
        memory_id,
        memory_system=MemorySystem.CANONICAL,
        consumer='developer_api',
        operation='delete_memory',
        delete_vector=False,
    )
    return {"success": True}


@router.patch(
    "/v1/dev/user/memories/{memory_id}",
    response_model=DeveloperMemory,
    tags=["Memories"],
    operation_id="updateMemory",
)
def update_memory(
    memory_id: str,
    request: UpdateMemoryRequest,
    auth_context: ProductAuthorizationContext = Depends(get_developer_memory_default_memory_write_context),
):
    """
    Update a memory's content, visibility, tags, or category.

    - **memory_id**: The ID of the memory to update
    - **content**: New content for the memory (optional)
    - **visibility**: New visibility: public or private (optional)
    - **tags**: New tags for the memory (optional)
    - **category**: New category for the memory (optional)
    """
    # Fail closed: a legacy/read-only Developer key (no persisted memories.write
    # grant) must not mutate canonical memories.
    write_grant = authorize_memory_external_default_memory_write(auth_context, db_client=db)
    if not write_grant.allowed:
        raise HTTPException(
            status_code=write_grant.status_code,
            detail=write_grant.observability,
        )
    uid = auth_context.uid

    if request.content is None and request.visibility is None and request.tags is None and request.category is None:
        raise HTTPException(
            status_code=422, detail="At least one field (content, visibility, tags, or category) must be provided"
        )

    memory_service = MemoryService(db_client=db)
    if request.visibility is not None and request.visibility not in ['public', 'private']:
        raise HTTPException(status_code=422, detail="visibility must be 'public' or 'private'")
    if request.content is not None:
        if not request.content.strip():
            raise HTTPException(status_code=422, detail="content must not be empty")
        memory_service.update_content(uid, memory_id, request.content.strip())
    if request.visibility is not None:
        try:
            memory_service.update_visibility(uid, memory_id, request.visibility)
        except CanonicalVisibilityRetryError as exc:
            raise visibility_retry_http_exception(exc) from exc
    if request.tags is not None or request.category is not None:
        memory_service.update_product_fields(
            uid,
            memory_id,
            tags=request.tags,
            category=request.category.value if request.category is not None else None,
        )
    try:
        return fetch_memory_dict(uid, memory_id, db_client=db)
    except HTTPException:
        raise
    except (KeyError, ValueError):
        raise HTTPException(status_code=404, detail="Memory not found")


# ******************************************************
# ******************* ACTION ITEMS *********************
# ******************************************************


class ActionItemResponse(BaseModel):
    model_config = ConfigDict(title='DeveloperActionItem')

    id: str
    description: str
    completed: bool
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    due_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    conversation_id: Optional[str] = None


class CreateActionItemRequest(BaseModel):
    model_config = ConfigDict(title='CreateActionItemRequest')

    description: str = Field(description="The action item description", min_length=1, max_length=500)
    completed: bool = Field(default=False, description="Whether the action item is completed")
    due_at: Optional[datetime] = Field(
        default=None, description="When the action item is due (ISO format with timezone)"
    )


def _optional_patch_text(value: Optional[str], field_name: str) -> Optional[str]:
    """Shared guard for optional PATCH text fields: an omitted field (None) leaves the stored value
    unchanged, but a provided value must contain non-whitespace text and is stored stripped (#13933)."""
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        raise ValueError(f'{field_name} cannot be blank')
    return stripped


class UpdateActionItemRequest(BaseModel):
    model_config = ConfigDict(title='UpdateActionItemRequest')

    description: Optional[str] = Field(default=None, description="New description", min_length=1, max_length=500)
    completed: Optional[bool] = Field(default=None, description="New completion status")
    due_at: Optional[datetime] = Field(default=None, description="New due date (ISO format with timezone)")

    @field_validator('description')
    @classmethod
    def description_cannot_be_blank(cls, value: Optional[str]) -> Optional[str]:
        return _optional_patch_text(value, 'description')


class BatchActionItemsRequest(BaseModel):
    model_config = ConfigDict(title='BatchActionItemsRequest')

    action_items: List[CreateActionItemRequest] = Field(description="List of action items to create", max_length=50)


class BatchActionItemsResponse(BaseModel):
    model_config = ConfigDict(title='BatchActionItemsResponse')

    action_items: List[ActionItemResponse]
    created_count: int


@router.get(
    "/v1/dev/user/action-items",
    tags=["Action Items"],
    response_model=List[ActionItemResponse],
    operation_id="listActionItems",
)
def get_action_items(
    uid: str = Depends(get_uid_with_action_items_read),
    auth: ApiKeyAuth = Depends(get_api_key_auth),
    conversation_id: Optional[str] = None,
    completed: Optional[bool] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    limit: int = 100,
    offset: int = 0,
    request: Request = None,  # type: ignore[assignment]
    response: Response = None,  # type: ignore[assignment]
):
    """
    Get action items with optional filters. Locked action items are excluded.

    - **conversation_id**: Filter by conversation ID (None for standalone items)
    - **completed**: Filter by completion status
    - **start_date**: Filter by start date (inclusive)
    - **end_date**: Filter by end date (inclusive)
    - **limit**: Maximum number of items to return
    - **offset**: Number of items to skip
    """
    # Clamp pagination so a negative value cannot reach Firestore (which raises -> HTTP 500) and an
    # oversized limit cannot stream the whole collection. Mirrors the GET /v3/memories hardening.
    offset, limit = external_lists.clamp_list_page(offset, limit, 1000)
    observe_action_items_page(limit, offset)
    with read_component(ReadComponent.OTHER):
        budget = list_read_budget_for_request(request, route='developer-action-items', owner_uid=uid, context=auth)
        cached = external_lists.cached_external_list(request, response, auth, locals())
        observe_action_items_shape(
            conversation_id is not None, start_date is not None or end_date is not None, completed, cached is not None
        )
        if cached is not None:
            rows = json.loads(bytes(cached.body))
            # Older cached projections without a source field require an origin read.
            if all(isinstance(row, dict) and 'conversation_id' in row for row in rows):
                visible = visible_action_items(uid, rows, budget=budget)
                if not budget.truncated and len(visible) == len(rows):
                    return cached
                finish_list_budget(response, budget)
                return visible
        with budget.reserve_time(MARKER_RESERVE_SECONDS):
            action_items = action_items_db.get_action_items(
                uid=uid,
                conversation_id=conversation_id,
                completed=completed,
                start_date=start_date,
                end_date=end_date,
                limit=limit,
                offset=offset,
                budget=budget,
                probe_filtered_legacy=external_lists.lever_enabled(
                    'OMI_DEV_ACTION_ITEMS_FILTERED_LEGACY_PROBE_ENABLED'
                ),
            )
        action_items = visible_action_items(uid, action_items, budget=budget)

    valid_action_items = external_lists.validate_developer_action_items(action_items, ActionItemResponse, uid, logger)
    observe_action_items_rows('returned', len(valid_action_items))
    finish_list_budget(response, budget)
    return valid_action_items


@router.post(
    "/v1/dev/user/action-items",
    response_model=ActionItemResponse,
    tags=["Action Items"],
    operation_id="createActionItem",
)
def create_action_item(
    request: CreateActionItemRequest,
    uid: str = Depends(get_uid_with_action_items_write),
):
    """
    Create a new action item for the authenticated user.

    - **description**: The action item description (1-500 characters)
    - **completed**: Whether the action item is completed (default: False)
    - **due_at**: Optional due date in ISO 8601 format with timezone
    """
    if not request.description or len(request.description.strip()) == 0:
        raise HTTPException(status_code=422, detail="description cannot be empty")

    action_item_data = {
        'description': request.description.strip(),
        'completed': request.completed,
        'due_at': request.due_at,
        'conversation_id': None,
    }

    action_item_id = action_items_db.create_action_item(uid, action_item_data)
    action_item = action_items_db.get_action_item(uid, action_item_id)

    if not action_item:
        raise HTTPException(status_code=500, detail="Failed to create action item")

    # Send FCM data message if action item has a due date
    if action_item.get('due_at'):
        send_action_item_data_message(
            user_id=uid,
            action_item_id=action_item_id,
            description=action_item.get('description', ''),
            due_at=action_item['due_at'].isoformat(),
            completed=bool(action_item.get('completed')),
            status=action_item.get('status'),
            deleted=bool(action_item.get('deleted')),
        )

    return ActionItemResponse(**action_item)


@router.post(
    "/v1/dev/user/action-items/batch",
    response_model=BatchActionItemsResponse,
    tags=["Action Items"],
    operation_id="createActionItemsBatch",
)
def create_action_items_batch(
    request: BatchActionItemsRequest,
    uid: str = Depends(get_uid_with_action_items_write),
):
    """
    Create multiple action items in a batch.

    - **action_items**: List of action items to create (max 50)
    """
    if not request.action_items:
        return BatchActionItemsResponse(action_items=[], created_count=0)

    if len(request.action_items) > 50:
        raise HTTPException(status_code=422, detail="Maximum 50 action items per batch request")

    # Prepare action items data
    action_items_data = []
    for item in request.action_items:
        if not item.description or len(item.description.strip()) == 0:
            raise HTTPException(status_code=422, detail="All action items must have non-empty descriptions")

        action_item_data = {
            'description': item.description.strip(),
            'completed': item.completed,
            'due_at': item.due_at,
            'conversation_id': None,
        }
        action_items_data.append(action_item_data)

    # Create batch
    created_ids = action_items_db.create_action_items_batch(uid, action_items_data)

    # Fetch all created items in a single batch query
    created_items_list = action_items_db.get_action_items_by_ids(uid, created_ids)

    # Send FCM messages for items with due dates
    for item in created_items_list:
        if item.get('due_at'):
            send_action_item_data_message(
                user_id=uid,
                action_item_id=item['id'],
                description=item.get('description', ''),
                due_at=item['due_at'].isoformat(),
                completed=bool(item.get('completed')),
                status=item.get('status'),
                deleted=bool(item.get('deleted')),
            )

    # Convert to response objects
    created_items = [ActionItemResponse(**item) for item in created_items_list]

    return BatchActionItemsResponse(action_items=created_items, created_count=len(created_items))


@router.delete(
    "/v1/dev/user/action-items/{action_item_id}",
    tags=["Action Items"],
    operation_id="deleteActionItem",
    response_model=DeveloperSuccessResponse,
)
def delete_action_item(
    action_item_id: str,
    uid: str = Depends(get_uid_with_action_items_write),
):
    """
    Delete an action item by ID.

    - **action_item_id**: The ID of the action item to delete
    """
    action_item = action_items_db.get_action_item(uid, action_item_id)
    if not action_item:
        raise HTTPException(status_code=404, detail="Action item not found")
    if action_item.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this action item.")

    action_items_db.delete_action_item(uid, action_item_id)
    sync_action_item_reminder(user_id=uid, action_item_id=action_item_id, description='', completed=True, due_at=None)
    return {"success": True}


@router.patch(
    "/v1/dev/user/action-items/{action_item_id}",
    response_model=ActionItemResponse,
    tags=["Action Items"],
    operation_id="updateActionItem",
)
def update_action_item(
    action_item_id: str,
    request: UpdateActionItemRequest,
    uid: str = Depends(get_uid_with_action_items_write),
):
    """
    Update an action item.

    - **action_item_id**: The ID of the action item to update
    - **description**: New description (optional)
    - **completed**: New completion status (optional)
    - **due_at**: New due date (optional, set to null to remove)
    """
    # Check if action item exists
    action_item = action_items_db.get_action_item(uid, action_item_id)
    if not action_item:
        raise HTTPException(status_code=404, detail="Action item not found")
    if action_item.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this action item.")

    # Build update data from explicitly provided fields so due_at=null can clear the date.
    update_data = {}
    if request.description is not None:
        update_data['description'] = request.description.strip()
    if request.completed is not None:
        update_data['completed'] = request.completed
        # Set or clear completed_at based on completion status
        if request.completed:
            update_data['completed_at'] = datetime.now(timezone.utc)
        else:
            update_data['completed_at'] = None
    if 'due_at' in request.model_fields_set:
        update_data['due_at'] = request.due_at

    if not update_data:
        raise HTTPException(status_code=422, detail="At least one field must be provided")

    if not action_items_db.update_action_item(uid, action_item_id, update_data):
        raise HTTPException(status_code=500, detail="Failed to update action item")
    updated_item = action_items_db.get_action_item(uid, action_item_id)
    if not updated_item:
        raise HTTPException(status_code=500, detail="Updated action item could not be loaded")

    # Reconcile the client-scheduled reminder from the final state whenever the write touched a field
    # it is armed from, title included (#5085): cancel if completed or undated, else (re)schedule it.
    if action_item_write_affects_reminder(update_data):
        sync_action_item_reminder(
            user_id=uid,
            action_item_id=action_item_id,
            description=updated_item.get('description', ''),
            completed=bool(updated_item.get('completed')),
            due_at=updated_item.get('due_at'),
            status=updated_item.get('status'),
            deleted=bool(updated_item.get('deleted')),
        )

    return updated_item


# ******************************************************
# ******************* CONVERSATIONS ********************
# ******************************************************


class ActionItem(BaseModel):
    model_config = ConfigDict(title='DeveloperConversationActionItem')

    description: str
    completed: bool = False
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    due_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    conversation_id: Optional[str] = None


class Event(BaseModel):
    model_config = ConfigDict(title='DeveloperConversationEvent')

    title: str
    description: str = ''
    start: datetime
    duration: int = 30
    created: bool = False


class SimpleStructured(BaseModel):
    model_config = ConfigDict(title='DeveloperConversationStructured')

    title: str
    overview: str
    emoji: str = '🧠'
    category: CategoryEnum
    action_items: List[ActionItem] = []
    events: List[Event] = []


class Conversation(BaseModel):
    model_config = ConfigDict(title='DeveloperConversation')

    id: str
    created_at: datetime
    started_at: Optional[datetime]
    finished_at: Optional[datetime]
    structured: SimpleStructured
    language: Optional[str] = None
    source: Optional[str] = None
    transcript_segments: Optional[List[SimpleTranscriptSegment]] = None
    transcript_included: bool = False
    participants_included: bool = False
    participants: List[dict] = Field(default_factory=list)
    person_ids: List[str] = Field(default_factory=list)
    geolocation: Optional[Geolocation] = None
    folder_id: Optional[str] = None
    folder_name: Optional[str] = None


class CreateConversationRequest(BaseModel):
    model_config = ConfigDict(title='CreateConversationRequest')

    text: str = Field(description="The conversation text/transcript", min_length=1, max_length=100000)
    text_source: ExternalIntegrationConversationSource = Field(
        default=ExternalIntegrationConversationSource.other,
        description="Source type: audio_transcript, message, or other_text",
    )
    text_source_spec: Optional[str] = Field(
        default=None, description="Additional source specification (e.g., 'email', 'slack', 'whatsapp')"
    )
    started_at: Optional[datetime] = Field(default=None, description="When the conversation started (defaults to now)")
    finished_at: Optional[datetime] = Field(
        default=None, description="When the conversation finished (defaults to started_at + 5 minutes)"
    )
    language: Optional[str] = Field(default='en', description="Language code (ISO 639-1, e.g., 'en', 'es', 'fr')")
    geolocation: Optional[GeolocationInput] = Field(default=None, description="Geolocation where conversation occurred")

    @field_validator('started_at', 'finished_at')
    @classmethod
    def read_naive_timestamp_as_utc(cls, value: Optional[datetime]) -> Optional[datetime]:
        # Naive next to aware made the handler's finished_at < started_at comparison a TypeError (500).
        # Two naive values were always accepted here, so read them as UTC instead of the from-segments 422.
        return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


class ConversationResponse(BaseModel):
    model_config = ConfigDict(title='ConversationCreateResponse')

    id: str
    status: str
    discarded: bool
    meeting_treatment_eligible: bool = False
    processing_deferred: bool = False
    recovered_from_session_id: str | None = None

    @model_serializer(mode='wrap')
    def serialize_processing_deferred(self, handler):
        data = handler(self)
        if not self.processing_deferred:
            data.pop('processing_deferred', None)
        if self.recovered_from_session_id is None:
            data.pop('recovered_from_session_id', None)
        return data


class UpdateConversationRequest(BaseModel):
    model_config = ConfigDict(title='UpdateConversationRequest')

    title: Optional[str] = Field(
        default=None, description="New title for the conversation", min_length=1, max_length=500
    )
    discarded: Optional[bool] = Field(default=None, description="Whether the conversation is discarded")

    @field_validator('title')
    @classmethod
    def title_cannot_be_blank(cls, value: Optional[str]) -> Optional[str]:
        return _optional_patch_text(value, 'title')


class DeveloperFolder(BaseModel):
    model_config = ConfigDict(title='DeveloperFolder')

    id: str
    name: str
    description: Optional[str] = None
    color: str
    icon: str
    created_at: datetime
    updated_at: datetime
    order: int = 0
    is_default: bool = False
    is_system: bool = False
    conversation_count: int = 0


@router.get(
    "/v1/dev/user/daily-summaries",
    response_model=DailySummariesResponse,
    tags=["Daily Summaries"],
    operation_id="listDailySummaries",
)
def get_developer_daily_summaries(
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    start_date: Optional[str] = Query(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$'),
    end_date: Optional[str] = Query(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$'),
    auth: ApiKeyAuth = Depends(get_auth_with_conversations_read),
    request: Request = None,
):
    """List the authenticated user's stored daily recaps.

    Daily summaries are derived from conversations, so this read uses the same
    `conversations:read` scope and aggregate read budget as conversation lists.
    """
    status = 500
    returned_count = 0
    try:
        try:
            summaries = read_daily_summary_page(
                auth.uid, limit=limit, offset=offset, start_date=start_date, end_date=end_date, request=request
            )
        except DailySummaryUnavailable:
            status = 503
            raise HTTPException(status_code=503, detail='Daily recap data is temporarily unavailable') from None
        returned_count = len(summaries)
        status = 200
        return {'summaries': redact_developer_summaries(summaries, auth, authorize_memory_external_default_memory_read)}
    finally:
        _audit_developer_read(
            request=request,
            auth=auth,
            operation='list_daily_summaries',
            status=status,
            limit=limit,
            offset=offset,
            returned_count=returned_count,
        )


@router.get(
    "/v1/dev/user/daily-summaries/{summary_id}",
    response_model=DailySummaryResponse,
    tags=["Daily Summaries"],
    operation_id="getDailySummary",
)
def get_developer_daily_summary(
    summary_id: str,
    auth: ApiKeyAuth = Depends(get_auth_with_conversation_detail_read),
    request: Request = None,
):
    """Get one stored daily recap by ID."""
    status = 500
    returned_count = 0
    try:
        negative_key = polling_cache.negative_key(request, auth.uid, auth, summary_id)
        if negative_key and polling_cache.missing(external_lists._redis(), negative_key):
            status = 404
            raise HTTPException(
                404, detail='Daily summary not found', headers={'X-Omi-List-Cache': 'negative; max-age=10'}
            )
        summary = daily_summaries_db.get_daily_summary(auth.uid, summary_id)
        if summary is None and negative_key:
            polling_cache.remember_missing(external_lists._redis(), negative_key)
        if not summary:
            status = 404
            raise HTTPException(status_code=404, detail='Daily summary not found')
        try:
            validated = require_daily_summary(summary, uid=auth.uid, operation='developer_detail')
        except DailySummaryUnavailable:
            status = 503
            raise HTTPException(status_code=503, detail='Daily recap data is temporarily unavailable') from None
        status = 200
        returned_count = 1
        return redact_developer_summaries([validated], auth, authorize_memory_external_default_memory_read)[0]
    finally:
        _audit_developer_read(
            request=request,
            auth=auth,
            operation='get_daily_summary',
            status=status,
            returned_count=returned_count,
            resource_id=summary_id,
        )


@router.get("/v1/dev/user/folders", response_model=List[DeveloperFolder], tags=["Folders"], operation_id="listFolders")
def get_user_folders(uid: str = Depends(get_uid_with_conversations_read)):
    """
    Get all folders for the authenticated user.

    This endpoint is strictly read-only and returns an empty list if the user has no folders.
    Unlike the internal `/v1/folders` endpoint, it does NOT call `initialize_system_folders`,
    because doing so under a `conversations:read` scope would silently write to Firestore
    (violating the read-only contract) and opens a TOCTOU window where concurrent first
    requests can race past the outer empty-check and create duplicate system folders.

    System folders (Work, Personal, Social) are still initialized lazily through other paths:
    - The mobile app calls the internal `GET /v1/folders` whenever the conversations screen
      is rendered (`app/lib/pages/conversations/conversations_page.dart`), which triggers
      `initialize_system_folders` on first access.
    - The conversation post-processing pipeline calls `initialize_system_folders` whenever
      a new conversation is created (`backend/utils/conversations/process_conversation.py`).

    In practice, any user who can issue a Developer API key has already gone through one of
    those paths, so the empty-list case here only affects users who have never opened the
    conversations tab nor created a single conversation.
    """
    folders = folders_db.get_folders(uid)
    valid_folders = []
    for folder in folders:
        if not folder or not folder.id:
            logger.warning('Skipping malformed folder in Developer API folder list')
            continue
        try:
            DeveloperFolder.model_validate(folder.model_dump(exclude_unset=True))
            valid_folders.append(folder.model_dump(exclude_unset=True))
        except ValidationError as e:
            invalid_fields = [err['loc'][0] for err in e.errors() if err.get('loc')]
            logger.warning(
                f"Skipping invalid folder doc {folder.id} for uid {uid}: " f"missing/invalid fields {invalid_fields}"
            )
            continue
    return valid_folders


class DeveloperAskRequest(BaseModel):
    question: str = Field(
        min_length=1, max_length=1000, description="A natural-language question about the user's life/conversations"
    )
    limit: int = Field(
        default=5, ge=1, le=10, description="How many of the most relevant conversations to ground the answer on"
    )
    timezone: str = Field(default="UTC", description="IANA timezone used to resolve relative dates in the answer")

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 64:
            raise ValueError("timezone must be a valid IANA timezone")
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("timezone must be a valid IANA timezone") from exc
        return value


class DeveloperAskSource(BaseModel):
    id: str
    title: str
    created_at: Optional[datetime] = None


class DeveloperAskResponse(BaseModel):
    answer: str
    sources: List[DeveloperAskSource]


_ASK_NO_CONTEXT = "I couldn't find any of your conversations relevant to that question."


def _ask_context_from_conversations(conversations: List[Conversation]) -> str:
    blocks: List[str] = []
    for c in conversations:
        title = ((c.structured.title if c.structured else None) or "Untitled").strip()
        overview = ((c.structured.overview if c.structured else None) or "").strip()
        transcript = " ".join((getattr(s, "text", "") or "") for s in c.transcript_segments).strip()[:3000]
        date = c.created_at.date().isoformat() if c.created_at else ""
        blocks.append(f'Conversation "{title}" ({date})\nSummary: {overview}\nTranscript: {transcript}')
    return "\n\n---\n\n".join(blocks)


@router.post(
    "/v1/dev/user/ask",
    response_model=DeveloperAskResponse,
    tags=["Conversations"],
    operation_id="ask",
)
def ask_conversations(
    request: DeveloperAskRequest,
    uid: str = Depends(get_uid_with_conversations_read_ask),
    http_request: Request = None,  # type: ignore[assignment]
):
    """
    Answer a natural-language question grounded in the user's own conversations.

    Semantically searches the user's conversations for the question, then synthesizes a
    cited answer from the most relevant ones — the same retrieval + RAG the chat surface
    uses, exposed for headless / Developer-API callers (CLI, CI, scripts). Read-only:
    it never writes; discarded conversations are excluded from retrieval and locked
    conversations are re-checked on the authoritative record before any go to the LLM.
    """
    question = request.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="question must not be empty")

    started = getattr(getattr(http_request, 'state', None), REQUEST_STARTED_MONOTONIC_STATE_KEY, time.monotonic())
    budget = list_read_budget_for_request(
        http_request,
        route='developer-ask',
        seconds=CONVERSATION_SEARCH_READ_BUDGET_SECONDS,
    )
    history = history_gate.HistoryGate(uid)
    starts_at = history.floor_timestamp(None)
    # Exclude discarded conversations from retrieval (the search default includes
    # them), so a deleted/discarded conversation is never fed into the LLM.
    try:
        results = search_conversations(
            uid,
            question,
            per_page=request.limit,
            include_discarded=False,
            read_budget=budget,
            **({'start_date': starts_at} if starts_at is not None else {}),
        )
    except (ConversationSearchUnavailableError, ListReadBudgetExhausted) as exc:
        error = HTTPException(status_code=503, detail="Search temporarily unavailable")
        fields = {
            'event': 'developer_ask_search_503',
            'route': '/v1/dev/user/ask',
            'http_status': error.status_code,
            'raise_site': 'developer_ask_search_unavailable',
            'body_bytes': serialized_detail_bytes(error.detail),
            'elapsed_ms': round((time.monotonic() - started) * 1000, 2),
        }
        logger.warning('developer_ask_search_503 %s', json.dumps(fields, sort_keys=True), extra=fields)
        raise error from exc
    items = results.get("items", []) if isinstance(results, dict) else []
    conversation_ids = [item["id"] for item in items if item.get("id")][: request.limit]
    if not conversation_ids:
        return DeveloperAskResponse(answer=_ASK_NO_CONTEXT, sources=[])

    # Re-check is_locked on the authoritative Firestore records: the search index's
    # is_locked can lag, so a stale hit could otherwise leak a locked conversation
    # into the answer. Mirrors the post-hydration filter in /v1/conversations/search.
    try:
        cards = media_disclosure.visible_cards(
            uid, conversations_db.get_conversations_by_id(uid, conversation_ids), owner=True, budget=budget
        )
        # The index ranks titles and overviews. A cut card has neither, so nothing of it answers the question.
        raw_conversations = media_disclosure.uncut([c for c in history.rows(cards) if not c.get('is_locked')])
    except (ConversationMarkersUnavailable, ListReadBudgetExhausted) as exc:
        raise HTTPException(status_code=503, detail="Search temporarily unavailable") from exc
    conversations = deserialize_conversations(raw_conversations)
    if not conversations:
        return DeveloperAskResponse(answer=_ASK_NO_CONTEXT, sources=[])

    answer = qa_rag(uid, question, _ask_context_from_conversations(conversations), cited=True, tz=request.timezone)
    sources = [
        DeveloperAskSource(
            id=c.id,
            title=((c.structured.title if c.structured else None) or "Untitled").strip(),
            created_at=c.created_at,
        )
        for c in conversations
    ]
    return DeveloperAskResponse(answer=answer, sources=sources)


# Register named read routes before the conversation-id catch-all.
from routers.developer_read import router as developer_read_router

router.include_router(developer_read_router)


@router.get(
    "/v1/dev/user/conversations",
    response_model=List[Conversation],
    tags=["Conversations"],
    operation_id="listConversations",
)
def get_conversations(
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    categories: Optional[str] = None,
    limit: int = 25,
    offset: int = 0,
    include_transcript: bool = False,
    folder_id: Optional[str] = Query(default=None, min_length=1),
    starred: Optional[bool] = None,
    uid: ApiKeyAuth = Depends(get_auth_with_conversations_read),
    request: Request = None,
    response: Response = None,
    cursor: Optional[str] = None,
):
    """
    Get conversations with optional transcript inclusion.

    - **include_transcript**: If True, includes full transcript_segments in the response
    - **folder_id**: Filter by folder ID (must be a non-empty string if provided)
    - **starred**: Filter by starred status (true/false)
    """
    ignore_unknown_query(
        request,
        {
            "start_date",
            "end_date",
            "categories",
            "limit",
            "offset",
            "include_transcript",
            "folder_id",
            "starred",
            "cursor",
        },
        response,
    )
    start_date, end_date = utc_window(start_date, end_date)
    auth = uid
    uid = auth.uid
    status = 500
    returned_count = None
    try:
        if include_transcript:
            check_conversation_transcript_read_limit(auth, request=request)

        # Clamp pagination so a negative value cannot reach Firestore (which raises -> HTTP 500) and an
        # oversized limit cannot stream the whole collection. Mirrors the GET /v3/memories hardening.
        offset, limit = external_lists.clamp_list_page(offset, limit, 200)
        try:
            category_list = [CategoryEnum(c.strip()) for c in categories.split(",") if c.strip()] if categories else []
        except ValueError as e:
            status = 400
            logger.error(f"Invalid category in developer conversations: {type(e).__name__}")
            raise HTTPException(status_code=400, detail="Invalid category. Please provide a valid category.")

        budget = external_lists.developer_conversation_offset_budget(request, response, offset, auth)
        history = history_gate.HistoryGate(uid)
        cached = (
            external_lists.cached_external_list(request, response, auth, locals())
            # A page with hidden notes is never stored, so upgrading shows them on the next request.
            if not home_transcription_presentation_gate_enabled() and history.cutoff() is None
            else None
        )
        if cached is not None:
            rows = json.loads(bytes(cached.body))
            # A nonempty cached body lacks the source ids needed to verify pairing and recording state.
            if not rows and not has_markers(uid, budget=budget):
                status = 200
                returned_count = len(rows)
                return cached
        budget_kwargs = {'budget': budget} if budget is not None else {}

        next_cursor = None
        offset_advance = None
        if not include_transcript and folder_id is None and starred is None:
            try:
                conversations, next_cursor = conversation_cards_page_core(
                    uid,
                    limit=limit,
                    offset=offset,
                    cursor_token=cursor,
                    start_dt=start_date,
                    end_dt=end_date,
                    categories=[c.value for c in category_list],
                    cursor_kind="developer_conversations",
                    extra_field_paths=[
                        "structured",
                        "source",
                        "geolocation",
                        "folder_id",
                        *transcribing_hold.READ_FIELDS,
                    ],
                    **budget_kwargs,
                )
            except ToolExecutionError as exc:
                raise HTTPException(status_code=exc.http_status or 400, detail=exc.message) from exc
            has_more = next_cursor is not None
        else:
            if cursor:
                raise HTTPException(
                    status_code=400, detail="cursor requires include_transcript=false and no folder/starred filter"
                )
            # Defined after cached_external_list(..., locals()) so the cache key is unchanged.
            page: dict = {}
            conversations = conversations_db.get_conversations_without_photos(
                uid,
                limit + 1,
                offset,
                include_discarded=False,
                presentation=True,
                statuses=["completed"],
                start_date=start_date,
                end_date=end_date,
                categories=[c.value for c in category_list],
                folder_id=folder_id,
                starred=starred,
                list_route='developer-conversations',
                cursor_page=page,
                **budget_kwargs,
            )
            over = len(conversations) > limit
            # A long hidden run can end the read short while more rows remain (page['has_more']).
            has_more = over or page.get('has_more') is True
            # `offset` counts storage rows and hidden rows are storage rows, so advance by the rows the
            # read consumed, not by the rows shown. The lookahead row was consumed but is not returned.
            storage_rows = page.get('storage_rows')
            if isinstance(storage_rows, int) and not isinstance(storage_rows, bool):
                offset_advance = storage_rows - (1 if over else 0)
            verification_budget = budget or list_read_budget_for_request(
                request, route='developer-conversations', owner_uid=uid, context=auth
            )
            conversations = media_disclosure.visible_cards(
                uid, conversations[:limit], owner=True, budget=verification_budget
            )
            conversations = history.rows(conversations)
        if budget is not None:
            finish_list_budget(response, budget)
            has_more = has_more or budget.truncated
        advance = len(conversations) if offset_advance is None else offset_advance
        pagination_headers(
            response,
            limit=limit,
            has_more=has_more,
            next_offset=offset + advance if next_cursor is None and advance > 0 else None,
            next_cursor=next_cursor,
        )

        # Filter out locked conversations completely
        unlocked_conversations = [conv for conv in conversations if not conv.get('is_locked', False)]

        unlocked_conversations = [transcribing_hold.project(row) for row in unlocked_conversations]
        for conv in unlocked_conversations:
            conv.update(conversation_participants(conv, include_display=False))
            conv['transcript_included'] = include_transcript

        # Remove transcript_segments if not requested
        if not include_transcript:
            for conv in unlocked_conversations:
                conv.pop('transcript_segments', None)
        else:
            populate_speaker_names(uid, unlocked_conversations, preserve_api_values=True)

        populate_folder_names(uid, unlocked_conversations)

        # Validate each record individually so a single malformed/legacy doc doesn't fail the whole page
        # with a 500. Mirrors the hardening already applied to GET /v1/dev/user/memories.
        valid_conversations = []
        for conv in unlocked_conversations:
            if not isinstance(conv, dict) or not conv.get('id'):
                logger.warning('Skipping malformed conversation in Developer API conversation list')
                continue
            try:
                valid_conversations.append(Conversation.model_validate(project_structured_defaults(conv)))
            except ValidationError as e:
                invalid_fields = [err['loc'][0] for err in e.errors() if err.get('loc')]
                logger.warning(
                    f"Skipping invalid conversation doc {conv.get('id', 'unknown')} for uid {uid}: "
                    f"missing/invalid fields {invalid_fields}"
                )
                continue
        status = 200
        returned_count = len(valid_conversations)
        return valid_conversations
    except (ConversationMarkersUnavailable, ListReadBudgetExhausted) as exc:
        status = 503
        raise HTTPException(status, detail='Conversations temporarily unavailable') from exc
    except HTTPException as e:
        status = e.status_code
        returned_count = 0 if returned_count is None else returned_count
        raise
    finally:
        _audit_developer_read(
            request=request,
            auth=auth,
            operation='list_conversations',
            status=status,
            limit=limit,
            offset=offset,
            include_transcript=include_transcript,
            returned_count=returned_count,
        )


@router.post(
    "/v1/dev/user/conversations",
    response_model=ConversationResponse,
    tags=["Conversations"],
    operation_id="createConversation",
)
def create_conversation(
    request: CreateConversationRequest,
    uid: str = Depends(get_uid_with_conversations_write),
):
    """
    Create a new conversation from text for the authenticated user.

    This endpoint processes the provided text through the full conversation pipeline:
    - Generates structured data (title, overview, category, emoji)
    - Extracts action items (with deduplication)
    - Extracts memories (with quality filtering)
    - Determines if conversation should be discarded
    - Triggers app integrations
    - Triggers webhooks

    **Request Parameters:**
    - **text**: The conversation text/transcript (1-100,000 characters)
    - **text_source**: Source type - audio_transcript, message, or other_text (default: other_text)
    - **text_source_spec**: Additional source info (e.g., 'email', 'slack')
    - **started_at**: When conversation started (defaults to now)
    - **finished_at**: When conversation finished (defaults to started_at + 5 minutes)
    - **language**: Language code (default: 'en')
    - **geolocation**: Optional geolocation data

    **Response:**
    - Returns the created conversation ID and status
    - Use GET /v1/dev/user/conversations/{id} to retrieve full details
    """
    if not request.text or len(request.text.strip()) == 0:
        raise HTTPException(status_code=422, detail="text cannot be empty")

    if len(request.text) > 100000:
        raise HTTPException(status_code=422, detail="text cannot exceed 100,000 characters")

    # Set default timestamps
    started_at = request.started_at if request.started_at is not None else datetime.now(timezone.utc)
    finished_at = request.finished_at if request.finished_at is not None else started_at + timedelta(seconds=300)

    # Validate finished_at is after started_at
    if finished_at < started_at:
        raise HTTPException(status_code=422, detail="finished_at must be after started_at")

    # Process geolocation if provided (keeps the raw coordinates when the geocode lookup misses)
    geolocation = resolve_geolocation(validated_geolocation_or_none(request.geolocation))

    # Language defaults
    language_code = request.language or 'en'

    # Create conversation object
    create_conversation_obj = ExternalIntegrationCreateConversation(
        text=request.text.strip(),
        text_source=request.text_source,
        text_source_spec=request.text_source_spec,
        started_at=started_at,
        finished_at=finished_at,
        language=language_code,
        geolocation=geolocation,
        source=ConversationSource.external_integration,
        app_id=None,  # Not from a specific app, from developer API
    )

    # Process conversation
    conversation = process_conversation(uid, language_code, create_conversation_obj)

    return ConversationResponse(
        id=conversation.id,
        status=conversation.status.value if conversation.status else 'completed',
        discarded=conversation.discarded,
        processing_deferred=conversation.processing_deferred,
    )


@router.get(
    "/v1/dev/user/conversations/{conversation_id}",
    response_model=Conversation,
    tags=["Conversations"],
    operation_id="getConversation",
)
def get_conversation_endpoint(
    conversation_id: str,
    include_transcript: bool = False,
    uid: ApiKeyAuth = Depends(get_auth_with_conversation_detail_read),
    request: Request = None,
    response: Response = None,  # type: ignore[assignment]
):
    """
    Get a single conversation by ID.

    - **conversation_id**: The ID of the conversation to retrieve
    - **include_transcript**: If True, includes full transcript_segments in the response
    """
    ignore_unknown_query(request, {"include_transcript"}, response)
    return read_conversation_item(
        conversation_id,
        include_transcript,
        uid,
        request,
        conversations_db=conversations_db,
        cache_client=external_lists._redis,
        check_transcript=check_conversation_transcript_read_limit,
        populate_speaker_names=populate_speaker_names,
        populate_folder_names=populate_folder_names,
        audit=_audit_developer_read,
    )


def _from_segments_conversation_id(uid: str, client_session_id: str) -> str:
    return str(uuid.uuid5(_FROM_SEGMENTS_CONVERSATION_NAMESPACE, f'{uid}\0{client_session_id}'))


# Recording facts that identify a blank-id upload: the same values hash to one
# conversation across retries, different recordings hash apart. Routing fields a
# retry may legitimately resend differently (folder, calendar context, client
# projection, finalization reason) are deliberately absent so a retry lands on
# the first attempt's conversation instead of forking a duplicate.
_BLANK_SESSION_ID_IDENTITY_FIELDS = frozenset(
    {'source', 'started_at', 'finished_at', 'language', 'geolocation', 'transcript_segments'}
)


def _derived_client_session_id(uid: str, request: CreateConversationFromTranscriptRequest) -> str:
    """Stable retry identity for uploads whose client persisted a blank session id.

    These clients resend byte-identical requests (BasedHardware/omi#15500), so a
    digest of the recording's own facts is identical on every retry while a
    different recording — different segments or clock — digests apart.
    """
    payload = dict(request.model_dump(mode='json', by_alias=False, include=_BLANK_SESSION_ID_IDENTITY_FIELDS))
    payload['uid'] = uid
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return f'derived:{digest}'


def _is_stale_from_segments_claim(conversation: dict, client_session_id: str, now: datetime) -> bool:
    external_data = conversation.get('external_data') or {}
    if external_data.get('from_segments_client_session_id') != client_session_id:
        return False
    if conversation.get('status') != ConversationStatus.processing.value:
        return False
    claimed_at = conversation.get('processing_admitted_at')
    if not isinstance(claimed_at, datetime):
        claimed_at = external_data.get('from_segments_claimed_at')
    if not isinstance(claimed_at, datetime):
        return False
    if claimed_at.tzinfo is None:
        claimed_at = claimed_at.replace(tzinfo=timezone.utc)
    return now - claimed_at > FROM_SEGMENTS_CLAIM_STALE_AFTER


def _check_saved_upload(
    row: dict, request: CreateConversationFromTranscriptRequest, *, cloud_row: bool = False
) -> None:
    """A 200 allows released clients to replace their transcript with this row."""

    words = conversations_db.upload_transcript_words
    sent = words(request.transcript_segments)
    session = (row.get('external_data') or {}).get('from_segments_client_session_id')
    if (
        not sent
        or (row.get('id') if cloud_row else session) != request.client_session_id
        or any(row.get(field) for field in ('deleted', 'is_locked', 'sync_merged_into', 'recording'))
        or (row.get('discarded') and row.get('status') != ConversationStatus.completed)
        or words(row.get('transcript_segments') or []) != sent
    ):
        raise retryable_processing_response('from_segments_processing_in_flight')


def _completed_upload_receipt(uid, row, request, *, cloud_row=False) -> ConversationResponse | None:
    """Exact repeats can use the original. A prefix is also a possible user edit."""
    if row.get('status') != ConversationStatus.completed:
        return None
    sent = conversations_db.upload_transcript_words(request.transcript_segments)
    saved = conversations_db.upload_transcript_words(row.get('transcript_segments') or [])
    if sent == saved:
        return None
    session = request.client_session_id
    metadata = row.get('external_data') or {}
    original_id = row['id']
    if (
        not sent
        or not session
        or not isinstance(row.get('updated_at'), datetime)
        or (original_id if cloud_row else metadata.get('from_segments_client_session_id')) != session
        or not conversations_db.is_visible_conversation(row, hide_home=True)
        or row.get('is_locked')
        or row.get('sync_merged_into')
    ):
        raise retryable_processing_response('from_segments_processing_in_flight')
    # A later edit on the server supersedes a proven retry of the original upload.
    if metadata.get('from_segments_own_key_input') == conversations_db.upload_word_digest(original_id, sent) and (
        row.get('sync_content_revision') or 0
    ) > metadata.get('from_segments_own_key_revision', 0):
        return _conversation_response_from_data(row)
    parts = [stored_transcript_segment(segment) for segment in request.transcript_segments]
    target = desktop_conflict.copy_id(_from_segments_conversation_id(uid, session), sent)
    payload = {
        'id': target,
        'status': 'completed',
        'discarded': False,
        'source': request.source or ConversationSource.desktop,
        'language': row.get('language') or 'en',
        'structured': Structured().model_dump(),
        'transcript_segments': [part.model_dump() for part in parts if part is not None],
    }
    if len(payload['transcript_segments']) != len(parts) or not desktop_conflict.save(
        uid, original_id, session, row['updated_at'], saved, payload, sent
    ):
        raise retryable_processing_response('from_segments_processing_in_flight')
    return ConversationResponse(id=target, status='completed', discarded=False, recovered_from_session_id=session)


def _conversation_response_from_data(conversation: dict) -> ConversationResponse:
    status = conversation.get('status') or 'completed'
    if hasattr(status, 'value'):
        status = status.value
    return ConversationResponse(
        id=conversation['id'],
        status=status,
        discarded=bool(conversation.get('discarded', False)),
        processing_deferred=bool(conversation.get('processing_deferred', False)),
        meeting_treatment_eligible=projected_meeting_treatment_eligible(conversation),
    )


def _projection_provenance_for_log(raw: Any) -> tuple[str, str, str]:
    """Pull and sanitize provenance for logs. Never raises; never returns body text.

    Rejected-payload provenance is untrusted input. Control characters (including
    newlines), non-strings, and oversize values are bounded or replaced so the
    warning stays one line and cannot inject a forged log entry.
    """
    empty = (
        sanitize_untrusted_provenance_field(None),
        sanitize_untrusted_provenance_field(None),
        sanitize_untrusted_provenance_field(None),
    )
    try:
        if raw is None or isinstance(raw, (str, bytes, list, tuple, int, float, bool)):
            return empty
        if isinstance(raw, dict):
            provenance = raw.get('provenance')
        else:
            provenance = getattr(raw, 'provenance', None)
        if provenance is None or isinstance(provenance, (str, bytes, list, tuple, int, float, bool)):
            return empty
        if isinstance(provenance, dict):
            return (
                sanitize_untrusted_provenance_field(provenance.get('model_id')),
                sanitize_untrusted_provenance_field(provenance.get('runtime')),
                sanitize_untrusted_provenance_field(provenance.get('device_class')),
            )
        return (
            sanitize_untrusted_provenance_field(getattr(provenance, 'model_id', None)),
            sanitize_untrusted_provenance_field(getattr(provenance, 'runtime', None)),
            sanitize_untrusted_provenance_field(getattr(provenance, 'device_class', None)),
        )
    except Exception:
        return empty


def _log_client_projection_rejected(reason: str, raw: Any) -> None:
    """Content-free reject log. Provenance is sanitized; never transcript or body."""
    try:
        model_id, runtime, device_class = _projection_provenance_for_log(raw)
        logger.warning(
            'client_processing rejected reason=%s model_id=%s runtime=%s device_class=%s',
            reason,
            model_id,
            runtime,
            device_class,
        )
    except Exception:
        logger.warning('client_processing rejected reason=%s', reason)


def _parse_client_projection(raw: Any) -> Optional[ClientProcessing]:
    """Validate an untrusted projection payload. Invalid means drop, never 422."""
    if raw is None or not client_summaries_at_cap_enabled():
        return None
    try:
        return ClientProcessing.model_validate(raw)
    except (TypeError, ValidationError, ValueError):
        _log_client_projection_rejected('schema_invalid', raw)
        return None


def _bind_projection_to_segments(
    projection: ClientProcessing,
    segments: Any,
    raw: Any,
    *,
    stored: bool,
) -> Optional[ClientProcessing]:
    """Bind a projection to a transcript, or drop it.

    ``stored`` says whether these segments came off a persisted row. A stored
    row must bind through ``transcript_sha256_for_binding``, which refuses a
    legacy row whose identity was written before canonicalization: there, a
    matching digest would not imply matching rendered attribution. Request
    segments have already been canonicalized by ingest. Both paths share the
    fail-closed scope guard without changing the client-reproducible encoding.
    """
    expected = transcript_sha256_for_binding(segments or [])
    if expected is None:
        _log_client_projection_rejected('stored_transcript_not_canonical' if stored else 'unsafe_ingest_binding', raw)
        return None
    if expected != projection.transcript_sha256:
        _log_client_projection_rejected('hash_mismatch', raw)
        return None
    return projection


def _accepted_client_projection(
    request: CreateConversationFromTranscriptRequest,
    segments: List[TranscriptSegment],
) -> Optional[ClientProcessing]:
    """Bind a client projection to the stored transcript, or drop it.

    Schema failure and hash mismatch are not request errors: the conversation
    still lands, with the projection discarded and the coordinator retaining
    ordinary funded processing or raw budget deferral. The warning is content-free (reason plus provenance
    only — never transcript or body). Provenance itself may be missing.
    The digest is over ``segments`` — the canonical rows ingest persists —
    so a client hashing the same canonicalization as ``canonical_segment``
    matches what is stored and later rendered.
    """
    raw = getattr(request, 'client_processing', None)
    projection = _parse_client_projection(raw)
    if projection is None:
        return None
    return _bind_projection_to_segments(projection, segments, raw, stored=False)


def _bind_late_client_projection(
    uid: str,
    existing_conversation: dict,
    request: CreateConversationFromTranscriptRequest,
) -> dict:
    """Idempotency hit: bind a late projection to the stored transcript.

    Updates only ``client_processing``. Never touches ``structured``, never
    re-runs processing, never re-enters the coordinator. Invalid, mismatched,
    or missing projection: return the existing document unchanged.
    The write re-checks the digest against the transactional snapshot so a
    T2 segment update cannot resurrect a T1 projection.
    """
    raw = getattr(request, 'client_processing', None)
    if raw is None:
        return existing_conversation
    projection = _parse_client_projection(raw)
    if projection is None:
        return existing_conversation
    stored_segments = existing_conversation.get('transcript_segments') or []
    bound = _bind_projection_to_segments(projection, stored_segments, raw, stored=True)
    if bound is None:
        return existing_conversation
    payload = client_processing_mutation(bound)
    # Route-level hash is a fast drop. The write re-checks the stored
    # transcript inside the same transaction so a T2 segment update that
    # landed after this snapshot cannot resurrect a T1 projection.
    if not conversations_db.bind_client_processing(uid, existing_conversation['id'], payload):
        return existing_conversation
    updated = dict(existing_conversation)
    updated.update(payload)
    return updated


def _apply_late_from_segments_context(
    uid: str,
    existing_conversation: dict,
    request: CreateConversationFromTranscriptRequest,
) -> dict:
    """Idempotency hit: bind a folder or calendar context the retry carries.

    The first attempt's 200 can be lost to a timeout while the row still lands,
    and the client re-sends the same ``client_session_id`` with the folder and
    calendar context it built. Returning early from the idempotency branch used
    to throw both away, leaving the conversation in the AI-assigned folder with
    no meeting block on its summary.
    """
    conversation_id = existing_conversation.get('id')
    if not conversation_id:
        return existing_conversation

    updates: dict[str, Any] = {}

    previous_folder = existing_conversation.get('folder_id')
    folder_id = getattr(request, 'folder_id', None)
    if folder_id is not None and folder_id != previous_folder:
        # The first attempt rejects an unknown folder with 422; a folder deleted
        # between attempts must not come back as a dangling reference here.
        if folders_db.get_folder(uid, folder_id):
            updates['folder_id'] = folder_id
        else:
            logger.warning('from_segments_retry_folder_missing')

    calendar_context = request.calendar_meeting_context.to_context() if request.calendar_meeting_context else None
    external_data = dict(existing_conversation.get('external_data') or {})
    stored_calendar_context = None
    if calendar_context is not None and 'calendar_meeting_context' not in external_data:
        # Dotted path, so a concurrent writer's other external_data keys survive.
        stored_calendar_context = calendar_context.to_storage_dict()
        updates['external_data.calendar_meeting_context'] = stored_calendar_context

    if not updates:
        return existing_conversation
    # A live socket times its rollover from the calendar window (SCA-6366).
    calendar_row = conversation_id if stored_calendar_context is not None else None
    with bump_conversation_epoch(uid, calendar_row, writer=EpochWriter.CALENDAR_CONTEXT):
        applied = conversations_db.update_conversation(uid, conversation_id, updates)
    if not applied:
        return existing_conversation

    if 'folder_id' in updates:
        # A preset folder skips AI folder assignment, and with it the count
        # refresh that assignment does. Both folders can be affected.
        for affected_folder in {previous_folder, folder_id}:
            if not affected_folder:
                continue
            try:
                folders_db.update_folder_conversation_count(uid, affected_folder)
            except Exception:
                logger.warning('from_segments_late_folder_count_refresh_failed')

    updated = dict(existing_conversation)
    if 'folder_id' in updates:
        updated['folder_id'] = updates['folder_id']
    if stored_calendar_context is not None:
        updated['external_data'] = {**external_data, 'calendar_meeting_context': stored_calendar_context}
    return updated


@dataclass
class _FromSegmentsUpload:
    """A validated upload that still needs its notes. ``conversation`` is None when a job
    or a live worker already holds the stored row and the request only has to wait."""

    request: CreateConversationFromTranscriptRequest
    conversation_id: Optional[str]
    conversation: Optional[OmiConversation | CreateConversation] = None
    language_code: str = 'en'
    create_payload: Optional[dict] = None
    stale_claim: Optional[dict] = None
    client_projection: Optional[ClientProcessing] = None
    resumable: bool = False


PreparedFromSegments = ConversationResponse | _FromSegmentsUpload


def _create_conversation_from_segments(
    uid: str, request: CreateConversationFromTranscriptRequest, **kwargs
) -> ConversationResponse:
    prepared = _prepare_conversation_from_segments(uid, request, **kwargs)
    if isinstance(prepared, ConversationResponse):
        return prepared
    return _process_from_segments_inline(uid, prepared, client_kind='unknown', app_build='unknown')


def _prepare_conversation_from_segments(
    uid: str, request: CreateConversationFromTranscriptRequest, **kwargs
) -> PreparedFromSegments:
    if request.chunk_index is None:
        return _ingest_conversation_from_segments(uid, request, **kwargs)

    conversation_id = _from_segments_conversation_id(uid, request.client_session_id)
    if conversation_tombstones.is_deleted(uid, conversation_id) or conversation_tombstones.is_deleted(
        uid, request.client_session_id
    ):
        return ConversationResponse(id=conversation_id, status='deleted', discarded=True)
    # Chunked continuation uploads are retired and no released client sends them. This is
    # the refusal the server gave while the continuation mode was off, so a client never
    # treats a first chunk as the whole recording.
    raise HTTPException(status_code=409, detail='Continuation uploads are not enabled')


def _ingest_conversation_from_segments(
    uid: str,
    request: CreateConversationFromTranscriptRequest,
    *,
    client_device_id: Optional[str] = None,
    client_platform: Optional[str] = None,
    resumable: bool = False,
    durable: bool = False,
    upload_client_kind: str = 'unknown',
) -> PreparedFromSegments:
    """Shared impl: validate already-transcribed segments, build a CreateConversation, run the full
    processing pipeline (title, memories, action items, sync), and return the result. Used by both
    the developer-API-key endpoint and the Firebase-authed user endpoint (on-device transcription)."""
    if not request.transcript_segments or len(request.transcript_segments) == 0:
        raise HTTPException(status_code=422, detail="transcript_segments cannot be empty")

    if len(request.transcript_segments) > 500:
        raise HTTPException(status_code=422, detail="Maximum 500 transcript segments allowed")

    # A sent-blank client_session_id must not take the unkeyed create path: these
    # clients resend byte-identical requests, so a lost 200 followed by the retry
    # would fork a duplicate conversation (Luna review of #23886). Derive the
    # stable id the client failed to send; an id that was never sent keeps the
    # plain create path.
    if request.client_session_id is None and request.sent_blank_client_session_id:
        request = request.model_copy(update={'client_session_id': _derived_client_session_id(uid, request)})

    request, covered_response = developer_segments.admit_segments(uid, request, ConversationResponse)
    if covered_response is not None:
        return covered_response

    # Validate segments
    for idx, segment in enumerate(request.transcript_segments):
        if segment.end <= segment.start:
            raise HTTPException(status_code=422, detail=f"Segment {idx}: end time must be after start time")
        if segment.start < 0:
            raise HTTPException(status_code=422, detail=f"Segment {idx}: start time cannot be negative")
        if not segment.text or len(segment.text.strip()) == 0:
            raise HTTPException(status_code=422, detail=f"Segment {idx}: text cannot be empty")

    # Persist the canonical identity the digest binds. Hashing, storage, and
    # rendering must see one value: a padded person_id is stored stripped, not
    # hashed stripped and stored raw.
    transcript_segments = []
    for idx, seg in enumerate(request.transcript_segments):
        stored = stored_transcript_segment(seg)
        if stored is None:
            raise HTTPException(status_code=422, detail=f"Segment {idx}: text cannot be empty")
        transcript_segments.append(stored)

    # Calculate started_at and finished_at
    # started_at defaults to now
    started_at = request.started_at if request.started_at is not None else datetime.now(timezone.utc)

    # finished_at: if not provided, calculate from last segment's end time
    if request.finished_at is not None:
        finished_at = request.finished_at
    else:
        # Calculate total duration from segments
        last_segment = request.transcript_segments[-1]
        total_duration_seconds = last_segment.end
        finished_at = started_at + timedelta(seconds=total_duration_seconds)

    # Validate finished_at is after started_at
    if finished_at <= started_at:
        raise HTTPException(status_code=422, detail="finished_at must be after started_at")

    if request.folder_id is not None and not folders_db.get_folder(uid, request.folder_id):
        raise HTTPException(status_code=422, detail="folder_id does not match any of your folders")
    calendar_context = request.calendar_meeting_context.to_context() if request.calendar_meeting_context else None

    # Language defaults
    language_code = request.language or 'en'

    # Segment uploads are transcript-shaped; default to phone so process_conversation uses
    # the transcript path (CreateConversation has no text_source field).
    source = request.source or ConversationSource.phone

    conversation_id = None
    resumable_conversation = None
    stale_claim = None
    if request.client_session_id:
        conversation_id = _from_segments_conversation_id(uid, request.client_session_id)
        # One point read suppresses retries even when a prior delete failed during cleanup.
        # Residual race: a create already past this read can overlap a delete commit;
        # this guard deliberately does not transact across the two collections.
        # A live conversation deleted elsewhere is tombstoned under its raw
        # client session id (the ws doc id), not this derived uuid5 — check both.
        row_deleted = conversation_tombstones.is_deleted(uid, conversation_id)
        if row_deleted or conversation_tombstones.is_deleted(uid, request.client_session_id):
            logger.info('from_segments_tombstoned_reject')
            if not row_deleted:
                remove_deleted_upload_or_retry(uid, conversation_id)
            return ConversationResponse(id=conversation_id, status='deleted', discarded=True)
        existing_conversation = read_product_conversation(
            conversations_db.get_conversation,
            uid,
            conversation_id,
            read_site=FirestoreReadSite.DEVELOPER_FROM_SEGMENTS_IDEMPOTENCY,
        )
        if not existing_conversation and own_key_upload_active() and '/' not in request.client_session_id:
            # A released client can know the cloud document ID already. Only that
            # exact owner-scoped document establishes an alias, never the words.
            cloud = read_product_conversation(
                conversations_db.get_conversation,
                uid,
                request.client_session_id,
                read_site=FirestoreReadSite.DEVELOPER_FROM_SEGMENTS_IDEMPOTENCY,
            )
            if cloud:
                if recovered := _completed_upload_receipt(uid, cloud, request, cloud_row=True):
                    return recovered
                _check_saved_upload(cloud, request, cloud_row=True)
                if cloud.get('status') != ConversationStatus.completed or cloud.get('home_hidden'):
                    raise retryable_processing_response('from_segments_processing_in_flight')
                return _conversation_response_from_data(cloud)
        if existing_conversation:
            metadata = existing_conversation.get('external_data') or {}
            if resumable and (
                own_key_upload_active()
                or metadata.get('from_segments_own_key_attempt')
                or metadata.get('from_segments_transcript_only')
            ):
                if recovered := _completed_upload_receipt(uid, existing_conversation, request):
                    return recovered
                _check_saved_upload(existing_conversation, request)
                if existing_conversation.get('status') == ConversationStatus.in_progress and metadata.get(
                    'from_segments_own_key_attempt'
                ):
                    raise retryable_processing_response('from_segments_processing_in_flight')
            # A durable job owns its row however old the claim is; only an abandoned
            # in-request claim is taken over.
            if not existing_conversation.get('finalization_job_id') and _is_stale_from_segments_claim(
                existing_conversation, request.client_session_id, datetime.now(timezone.utc)
            ):
                stale_claim = {
                    'processing_admitted_at': existing_conversation.get('processing_admitted_at'),
                    'external_data': metadata,
                }
                if own_key_upload_active() and 'from_segments_own_key_attempt' not in metadata:
                    # A pre-cutover worker may already have dispatched without recording an attempt.
                    raise retryable_processing_response('from_segments_processing_in_flight')
                if metadata.get('from_segments_own_key_attempt'):
                    # The provider may have received this request even if the response
                    # or the settlement write was lost. Never buy the same attempt again.
                    reserved_words = conversations_db.upload_transcript_words(request.transcript_segments)
                    if not conversations_db.matches_upload_input(
                        existing_conversation, conversation_id, reserved_words
                    ):
                        raise retryable_processing_response('from_segments_processing_in_flight')
                    revision = existing_conversation.get('updated_at')
                    admitted = existing_conversation.get('processing_admitted_at')
                    if (
                        not isinstance(revision, datetime)
                        or not isinstance(admitted, datetime)
                        or not lifecycle_service.settle_own_key_upload_failure(
                            uid,
                            conversation_id,
                            None,
                            admitted_at=admitted,
                            expected_metadata=metadata,
                            words=reserved_words,
                            expected_updated_at=revision,
                        )
                    ):
                        raise retryable_processing_response('from_segments_processing_in_flight')
                    saved = {**existing_conversation, 'status': 'completed'}
                    _send_reserved_transcript(uid, saved, request, upload_client_kind)
                    return _conversation_response_from_data(saved)
            if (
                existing_conversation.get('status') == ConversationStatus.in_progress
                and metadata.get('from_segments_client_session_id') == request.client_session_id
            ) or (stale_claim is not None and resumable):
                # The persisted projection is display data. Strip it before
                # model validation so it cannot block or drive transcript reuse.
                resumable_conversation = OmiConversation.model_validate(
                    strip_client_processing(dict(existing_conversation))
                )
            elif stale_claim is None:
                if resumable and existing_conversation.get('status') == ConversationStatus.processing:
                    return _FromSegmentsUpload(request, conversation_id)
                return _replay_from_segments(uid, existing_conversation, request, verify=resumable)

    resolved_client_device_id = client_device_id or request.client_device_id
    resolved_client_platform = client_platform or request.client_platform

    # Validate against the submitted transcript for the existing content-free
    # rejection logs. The resume branch below discards the candidate because
    # it reuses the first attempt's persisted transcript.
    client_projection = _accepted_client_projection(request, transcript_segments)

    # Keep original desktop segment IDs before client compaction. Only a bounded,
    # validated metadata payload enters the existing conversation write.
    capture_evidence = None
    evidence_status = 'missing'
    if request.capture_evidence is not None:
        candidate = request.capture_evidence.model_dump()
        if (
            candidate['capture_root'] != request.client_session_id
            or not all(unit['end_ms'] > unit['start_ms'] for unit in candidate['units'])
            or (candidate['lineage'] == 'complete' and not candidate['units'])
        ):
            evidence_status = 'ineligible'
        elif len(json.dumps(candidate, separators=(',', ':')).encode()) > MAX_ENVELOPE_BYTES:
            evidence_status = 'overflow'
        else:
            capture_evidence = candidate
            evidence_status = 'lineage' if candidate['lineage'] == 'complete' else 'incomplete'
    if capture_evidence is None:
        capture_evidence = {
            'version': 1,
            'capability': 'unknown',
            'coverage': 'unknown',
            'origin': 'from_segments',
            'reason': evidence_status,
        }
    OMI_CAPTURE_EVIDENCE_ENVELOPES_TOTAL.labels(path='from_segments', status=evidence_status).inc()

    geolocation = None
    if resumable_conversation is None:
        geolocation = validated_geolocation_or_none(request.geolocation)
        if not durable:  # the finalization job resolves the stored location itself
            geolocation = resolve_geolocation(geolocation)
    create_payload = None
    if resumable_conversation is not None:
        create_conversation_obj = resumable_conversation
        # The stored projection stays display-only. A retry uses the stored
        # transcript and does not replace its projection with a new candidate.
        client_projection = None
        language_code = resumable_conversation.language or 'en'
    elif conversation_id:
        create_conversation_obj = OmiConversation(
            id=conversation_id,
            created_at=started_at,
            transcript_segments=transcript_segments,
            started_at=started_at,
            finished_at=finished_at,
            language=language_code,
            geolocation=geolocation,
            source=source,
            client_device_id=resolved_client_device_id,
            client_platform=resolved_client_platform,
            folder_id=request.folder_id,
            private_cloud_sync_enabled=setting_at_creation(uid),
            structured=Structured(),
            external_data={
                'from_segments_client_session_id': request.client_session_id,
                'from_segments_claimed_at': datetime.now(timezone.utc),
                'conversation_role': request.conversation_role,
                **({'capture_evidence': capture_evidence} if capture_evidence is not None else {}),
                **(
                    {'calendar_meeting_context': calendar_context.model_dump(mode='json')}
                    if calendar_context is not None
                    else {}
                ),
                **(
                    {'conversation_finalization_reason': request.conversation_finalization_reason}
                    if request.conversation_finalization_reason is not None
                    else {}
                ),
            },
            status=ConversationStatus.processing,
        )
        # A null modeled field must not become an explicit Firestore key
        # (persist is merge=True); the generic-payload helper drops it.
        create_payload = omit_null_processing_state(strip_client_processing(create_conversation_obj.model_dump()))
        if client_projection is not None:
            create_payload.update(client_processing_mutation(client_projection))
    else:
        create_conversation_obj = CreateConversation(
            transcript_segments=transcript_segments,
            started_at=started_at,
            finished_at=finished_at,
            language=language_code,
            geolocation=geolocation,
            source=source,
            client_device_id=resolved_client_device_id,
            client_platform=resolved_client_platform,
            folder_id=request.folder_id,
            calendar_meeting_context=calendar_context,
            private_cloud_sync_enabled=setting_at_creation(uid),
            external_data={
                'conversation_role': request.conversation_role,
                **({'capture_evidence': capture_evidence} if capture_evidence is not None else {}),
                **(
                    {'conversation_finalization_reason': request.conversation_finalization_reason}
                    if request.conversation_finalization_reason is not None
                    else {}
                ),
            },
        )

    return _FromSegmentsUpload(
        request,
        conversation_id,
        conversation=create_conversation_obj,
        language_code=language_code,
        create_payload=create_payload,
        stale_claim=stale_claim,
        client_projection=client_projection,
        resumable=resumable,
    )


def _replay_from_segments(
    uid: str, existing_conversation: dict, request: CreateConversationFromTranscriptRequest, *, verify: bool = True
) -> ConversationResponse:
    metadata = existing_conversation.get('external_data') or {}
    verify = verify and (
        own_key_upload_active()
        or metadata.get('from_segments_own_key_attempt')
        or metadata.get('from_segments_transcript_only')
    )
    if verify:
        if recovered := _completed_upload_receipt(uid, existing_conversation, request):
            return recovered
        _check_saved_upload(existing_conversation, request)
        if existing_conversation.get('status') != ConversationStatus.completed:
            raise retryable_processing_response('from_segments_processing_in_flight')
        if metadata.get('from_segments_transcript_only') or existing_conversation.get('discarded'):
            return _conversation_response_from_data(existing_conversation)
    existing_conversation = _bind_late_client_projection(uid, existing_conversation, request)
    if existing_conversation.get('status') == ConversationStatus.processing:
        # Clients can acknowledge uploads by HTTP status alone. Keep them retrying
        # until the admitted worker has persisted the completed conversation.
        raise retryable_processing_response('from_segments_processing_in_flight')
    existing_conversation = _apply_late_from_segments_context(uid, existing_conversation, request)
    if verify:
        _check_saved_upload(existing_conversation, request)
    receipt = record_finalized_meeting_receipt(uid, existing_conversation)
    if receipt is not None:
        existing_conversation['meeting_treatment_eligible'] = bool(receipt.get('meeting_treatment_eligible'))
    return _conversation_response_from_data(existing_conversation)


def _process_from_segments_inline(
    uid: str, upload: _FromSegmentsUpload, *, client_kind: str, app_build: str
) -> ConversationResponse:
    """Run the notes in this process, for uploads no durable job can take: the developer API
    (which answers with the finished conversation), request-scoped BYOK keys, and
    deployments without Cloud Tasks."""
    request, conversation_id = upload.request, upload.conversation_id
    create_conversation_obj, create_payload = upload.conversation, upload.create_payload
    stale_claim, client_projection = upload.stale_claim, upload.client_projection
    language_code, resumable_processing = upload.language_code, upload.resumable
    if create_conversation_obj is None:
        raise retryable_processing_response('from_segments_processing_in_flight')
    require_request_budget()
    personal = own_key_upload_active()
    admitted_at = datetime.now(timezone.utc)
    if personal:
        original_words = conversations_db.upload_transcript_words(create_conversation_obj.transcript_segments)
        attempt = {
            'from_segments_own_key_attempt': True,
            'from_segments_own_key_input': conversations_db.upload_word_digest(conversation_id, original_words),
            'from_segments_own_key_revision': create_conversation_obj.sync_content_revision or 0,
        }
        metadata = {**(create_conversation_obj.external_data or {}), **attempt}
    if conversation_id:
        if personal and create_payload is not None:
            create_payload['processing_admitted_at'] = admitted_at
            create_payload['external_data'].update(attempt)
        if create_payload is None:
            claim_updates: dict[str, Any] = {'external_data.from_segments_claimed_at': admitted_at}
            if personal:
                claim_updates['processing_admitted_at'] = admitted_at
                claim_updates.update({f'external_data.{name}': value for name, value in attempt.items()})
                metadata['from_segments_claimed_at'] = admitted_at
            if stale_claim is None:
                if personal:
                    admitted = lifecycle_service.transition(
                        uid,
                        conversation_id,
                        ConversationStatus.processing,
                        expected=ConversationStatus.in_progress,
                        expected_fields={
                            'external_data': create_conversation_obj.external_data,
                            'is_locked': False,
                            'deleted': False,
                            'deferred': False,
                        },
                        extra_updates=claim_updates,
                    )
                else:
                    admitted = lifecycle_service.admit_processing(uid, conversation_id, extra_updates=claim_updates)
            else:
                admitted = lifecycle_service.reclaim_stale_processing(
                    uid, conversation_id, expected_fields=stale_claim, extra_updates=claim_updates
                )
            if not admitted:
                if resumable_processing:
                    raise retryable_processing_response('from_segments_processing_in_flight')
                raise HTTPException(status_code=409, detail="Conversation creation already in progress")
            create_conversation_obj.status = ConversationStatus.processing
        else:
            if stale_claim is not None:
                conversations_db.delete_conversation(uid, conversation_id)
            if not lifecycle_service.create_processing_conversation(uid, create_payload, idempotent=True):
                existing_conversation = read_product_conversation(
                    conversations_db.get_conversation, uid, conversation_id
                )
                if existing_conversation:
                    return _replay_from_segments(uid, existing_conversation, request, verify=resumable_processing)
                raise HTTPException(status_code=409, detail="Conversation creation already in progress")

    if personal:
        create_conversation_obj.external_data = dict(metadata)

    # Process conversation. The idempotent (client_session_id) path creates a
    # processing row; the admission guard's lease heartbeat keeps it fresh so the
    # crash-orphan sweep can never terminalize active work. rollback_on_failure is
    # False because this route owns failure classification and claim cleanup.
    process_kwargs: dict = {}
    if client_projection is not None:
        process_kwargs['client_projection'] = client_projection
    # A client-uploaded, already-final transcript is not a capture-time event. Run it now,
    # like the sibling desktop finalize paths (/finalize, /v1/conversations pass
    # CLIENT_FINALIZE), instead of letting the freemium desktop deferral store a cheap
    # placeholder and skip enrichment entirely.
    process_kwargs['trigger'] = ProcessingTrigger.CLIENT_FINALIZE
    started = False
    try:
        if conversation_id:
            with lifecycle_service.processing_admission_guard(
                uid, conversation_id, rollback_on_failure=False, log_errors=not resumable_processing
            ):
                require_request_budget()
                started = True
                conversation = process_conversation(uid, language_code, create_conversation_obj, **process_kwargs)
                require_request_budget()
        else:
            conversation = process_conversation(uid, language_code, create_conversation_obj, **process_kwargs)
    except Exception as error:
        provider_error = None
        if conversation_id and isinstance(error, ConversationMarkersUnavailable):
            # Nobody deleted it: any client's retry resumes the kept row.
            provider_error = retryable_processing_response('deletion_marker_unreadable')
        elif resumable_processing and not isinstance(error, HTTPException):
            provider_error = retryable_provider_failure_http_exception(error, route='conversation_processing')
        if conversation_id:
            if (
                provider_error is not None
                or (resumable_processing and is_retryable_processing_http_exception(error))
                or (personal and (is_byok_account_state_http_exception(error) or isinstance(error, TimeoutError)))
            ):
                try:
                    if personal:
                        settled = lifecycle_service.settle_own_key_upload_failure(
                            uid,
                            conversation_id,
                            error,
                            admitted_at=admitted_at,
                            started=started,
                            expected_metadata=metadata,
                            words=original_words,
                            on_terminal=partial(
                                _send_reserved_transcript, uid, create_conversation_obj, request, client_kind
                            ),
                        )
                        if not settled and (
                            conversation_tombstones.is_deleted(uid, conversation_id)
                            or conversation_tombstones.is_deleted(uid, request.client_session_id)
                        ):
                            remove_deleted_upload_or_retry(uid, conversation_id)
                            return ConversationResponse(id=conversation_id, status='deleted', discarded=True)
                    else:
                        lifecycle_service.rollback_processing_admission(uid, conversation_id)
                except Exception:
                    logger.warning('from_segments_claim_rollback_failed')
            elif not personal:
                conversations_db.delete_conversation(uid, conversation_id)
            # After dispatch an unknown failure cannot prove that no call was
            # sent. Keep its reservation for the same stale recovery as a crash.
        if provider_error is not None:
            raise provider_error from error
        raise
    # Non-idempotent ingest: the coordinator's generic persist stripped the
    # field (paid / flag-off deferred). Stamp it now. The session-id path
    # already wrote at create_processing and must not write again after a
    # concurrent late-bind.
    if client_projection is not None and not request.client_session_id:
        conversations_db.bind_client_processing(uid, conversation.id, client_processing_mutation(client_projection))
    if request.client_session_id:
        if personal and conversation.id != conversation_id:
            raise retryable_processing_response('from_segments_processing_in_flight')
        # A delete committing while processing ran must win: re-check intent
        # before the final persist, otherwise the loser of the admission race
        # re-persists the row the user just deleted. Both identities are
        # checked (derived uuid5 and the raw session id, matching admission),
        # and a hit also purges the processing/processing-completed row this
        # call may have created or completed, so the retired identity is not
        # published by our own response path.
        suppress_id = None
        if conversation_tombstones.is_deleted(uid, conversation.id):
            suppress_id = conversation.id
        elif conversation_tombstones.is_deleted(uid, request.client_session_id):
            suppress_id = request.client_session_id
        if suppress_id is not None:
            logger.info('from_segments_tombstoned_suppress')
            remove_deleted_upload_or_retry(uid, conversation.id)
            return ConversationResponse(id=conversation.id, status='deleted', discarded=True)

        payload = omit_null_processing_state(strip_client_processing(conversation.model_dump()))
        if personal:
            _check_saved_upload(payload, request)
        if lifecycle_service.persist_processed_conversation(uid, payload) is False:
            raise retryable_processing_response('from_segments_processing_in_flight')

    if request.folder_id is not None:
        # A preset folder skips AI folder assignment, and with it the count refresh that assignment does.
        try:
            folders_db.update_folder_conversation_count(uid, request.folder_id)
        except Exception:
            logger.warning('from_segments_folder_count_refresh_failed')

    conversation.external_data = {
        **(conversation.external_data or {}),
        'conversation_role': request.conversation_role,
        **(
            {'conversation_finalization_reason': request.conversation_finalization_reason}
            if request.conversation_finalization_reason is not None
            else {}
        ),
    }
    receipt = record_finalized_meeting_receipt(uid, conversation)
    meeting_treatment_eligible = bool(receipt and receipt.get('meeting_treatment_eligible'))

    # Only new successful ingests reach here; idempotent replays return above.
    record_product_event(
        "conversation_created",
        client_kind=client_kind,
        app_build=app_build,
        uid=uid,
    )
    return ConversationResponse(
        id=conversation.id,
        status=conversation.status.value if conversation.status else 'completed',
        discarded=conversation.discarded,
        processing_deferred=conversation.processing_deferred,
        meeting_treatment_eligible=meeting_treatment_eligible,
    )


def _hand_off_from_segments(uid: str, upload: _FromSegmentsUpload, *, client_kind: str, app_build: str) -> None:
    """Store the transcript and admit the durable finalization job, both idempotently."""
    conversation_id = upload.conversation_id
    if upload.conversation is None:
        return
    if upload.create_payload is not None:
        payload = {**upload.create_payload, 'status': ConversationStatus.in_progress}
        if lifecycle_service.create_unadmitted_conversation(uid, payload) and upload.request.folder_id is not None:
            try:
                folders_db.update_folder_conversation_count(uid, upload.request.folder_id)
            except Exception:
                logger.warning('from_segments_folder_count_refresh_failed')
    elif upload.stale_claim is not None:
        lifecycle_service.rollback_processing_admission(uid, conversation_id)
    try:
        finalization = lifecycle_service.request_finalization(
            uid,
            conversation_id,
            has_byok_keys=False,
            trigger=ProcessingTrigger.CLIENT_FINALIZE,
            require_cloud_tasks=True,
            client_kind=client_kind,
            app_build=app_build,
        )
    except lifecycle_service.FinalizationDispatchUnavailable as error:
        raise retryable_processing_response('from_segments_dispatch_unavailable') from error
    if finalization.get('created'):
        record_product_event("conversation_created", client_kind=client_kind, app_build=app_build, uid=uid)


def _send_reserved_transcript(uid, conversation, request, client_kind):
    session = request.client_session_id
    if not session or not session.startswith(ON_DEVICE_SESSION_PREFIX):
        return
    if isinstance(conversation, dict):
        try:
            conversation = OmiConversation.model_validate(strip_client_processing(conversation))
        except ValueError:
            logger.warning('upload delivery skipped invalid saved conversation')
            return
    words = conversations_db.upload_transcript_words(conversation.transcript_segments)
    dispatch_uploaded_transcript(
        uid,
        conversation,
        session,
        client_kind,
        source_check=partial(conversations_db.upload_delivery_current, uid, conversation.id, session, words),
    )


def _send_uploaded_transcript(uid: str, upload: _FromSegmentsUpload, client_kind: str) -> None:
    """On-device Mac recordings never stream, so the realtime webhook and apps get the stored upload."""
    if upload.conversation is not None:
        dispatch_uploaded_transcript(uid, upload.conversation, upload.request.client_session_id, client_kind)


async def _await_from_segments(
    uid: str, request: CreateConversationFromTranscriptRequest, conversation_id: str, wait_seconds: float
) -> ConversationResponse:
    """Answer with the finished conversation, or the retryable 503 while it is still being written."""
    deadline = time.monotonic() + wait_seconds
    while True:
        conversation = await run_blocking(
            db_executor,
            partial(
                read_product_conversation,
                conversations_db.get_conversation,
                uid,
                conversation_id,
                read_site=FirestoreReadSite.DEVELOPER_FROM_SEGMENTS_IDEMPOTENCY,
            ),
        )
        writing = (ConversationStatus.in_progress, ConversationStatus.processing)
        finished = conversation is not None and conversation.get('status') not in writing
        expired = time.monotonic() >= deadline
        if conversation is None or conversation.get('deleted') or finished or expired:
            # A delete can be committed while the row is still there, under either identity.
            deleted = (conversation or {}).get('deleted') or await run_blocking(
                db_executor, conversation_tombstones.is_deleted, uid, conversation_id
            )
            if not deleted and await run_blocking(
                db_executor, conversation_tombstones.is_deleted, uid, request.client_session_id
            ):
                await run_blocking(db_executor, remove_deleted_upload_or_retry, uid, conversation_id)
                deleted = True
            if deleted:
                return ConversationResponse(id=conversation_id, status='deleted', discarded=True)
            if finished:
                return await run_blocking(db_executor, _replay_from_segments, uid, conversation, request)
        if expired:
            raise retryable_processing_response('from_segments_processing_in_flight')
        await asyncio.sleep(FROM_SEGMENTS_POLL_SECONDS)


@router.post("/v1/conversations/from-segments", response_model=ConversationResponse, tags=["conversations"])
async def create_conversation_from_segments_user(
    request: CreateConversationFromTranscriptRequest,
    http_request: Request,
    uid: str = Depends(with_rate_limit(get_current_user_uid, "conversations:from-segments")),
):
    """Create a conversation from already-transcribed segments (Firebase-authed).

    Used by clients that transcribe ON-DEVICE (e.g. the macOS desktop app with Parakeet). The
    transcript is stored and handed to the durable finalization job, which writes the notes like
    for a cloud-transcribed conversation. A 503 means stored or retryable: send it again.
    """
    device_ctx = resolve_client_device_from_request(http_request)
    client_kind = extract_client_kind(http_request)
    app_build = extract_app_build(http_request)
    request = developer_segments.repair_segments(request, client_kind)
    wait_seconds = FROM_SEGMENTS_RESPONSE_WAIT_SECONDS
    if not request.client_session_id:
        # Every upload gets a retry identity. One with no clock of its own cannot be
        # told apart from another with the same words, so it gets a fresh one.
        if request.started_at or request.sent_blank_client_session_id:
            session_id = _derived_client_session_id(uid, request)
        else:
            session_id = f'unkeyed:{uuid.uuid4()}'
            wait_seconds = FROM_SEGMENTS_UNREPEATABLE_WAIT_SECONDS
        request = request.model_copy(update={'client_session_id': session_id})
    # BYOK keys live only in this request, so a durable job cannot use them.
    durable = (
        not has_byok_keys()
        and is_listen_finalization_dispatch_configured()
        and is_listen_finalization_dispatch_enabled()
    )
    prepare = partial(
        _prepare_conversation_from_segments,
        uid,
        request,
        client_device_id=device_ctx.client_device_id,
        client_platform=device_ctx.platform,
        resumable=True,
        durable=durable,
        upload_client_kind=client_kind,
    )

    def process_and_send(upload: _FromSegmentsUpload) -> ConversationResponse:
        answer = _process_from_segments_inline(uid, upload, client_kind=client_kind, app_build=app_build)
        if answer.status != 'deleted' and not answer.recovered_from_session_id:
            if own_key_upload_active() and upload.conversation is not None:
                _send_reserved_transcript(uid, upload.conversation, upload.request, client_kind)
            else:
                _send_uploaded_transcript(uid, upload, client_kind)
        return answer

    if has_own_llm_key():
        # Include preparation and executor queueing in the same absolute budget.
        async def run_personal_upload():
            prepared = await run_blocking(db_executor, prepare)
            if isinstance(prepared, ConversationResponse):
                return prepared
            if prepared.conversation is None:
                return await _await_from_segments(uid, prepared.request, prepared.conversation_id, wait_seconds)
            return await run_blocking(from_segments_executor, process_and_send, prepared)

        with own_key_upload_budget(wait_seconds):
            try:
                return await asyncio.wait_for(run_personal_upload(), timeout=wait_seconds)
            except asyncio.TimeoutError as error:
                raise retryable_processing_response('from_segments_processing_in_flight') from error

    upload = await run_blocking(db_executor, prepare)
    if isinstance(upload, ConversationResponse):
        return upload
    if durable:
        await run_blocking(
            db_executor,
            partial(_hand_off_from_segments, uid, upload, client_kind=client_kind, app_build=app_build),
        )
        await run_blocking(db_executor, _send_uploaded_transcript, uid, upload, client_kind)
    elif upload.conversation is not None:
        worker = start_background_task(
            run_blocking(from_segments_executor, process_and_send, upload), name='from_segments_processing'
        )
        done, _ = await asyncio.wait({worker}, timeout=wait_seconds)
        if not done:
            raise retryable_processing_response('from_segments_processing_in_flight')
        return worker.result()
    return await _await_from_segments(uid, upload.request, upload.conversation_id, wait_seconds)


@router.post(
    "/v1/dev/user/conversations/from-segments",
    response_model=ConversationResponse,
    tags=["Conversations"],
    operation_id="createConversationFromSegments",
)
def create_conversation_from_segments(
    request: CreateConversationFromTranscriptRequest,
    http_request: Request,
    uid: str = Depends(get_uid_with_conversations_from_segments_write),
):
    """
    Create a new conversation from structured transcript segments.

    This endpoint is for advanced integrations that have speaker diarization and timing information.
    It processes the transcript segments through the full conversation pipeline.

    **Transcript Segments:**
    - **text**: The text spoken (required)
    - **speaker**: Speaker identifier like 'SPEAKER_00', 'SPEAKER_01' (default: 'SPEAKER_00')
    - **speaker_id**: Numeric speaker ID (auto-calculated from speaker if not provided)
    - **is_user**: Whether this segment is from the user (default: False)
    - **person_id**: ID of known person speaking (optional)
    - **start**: Start time in seconds, e.g., 0.0, 1.5, 60.2 (required)
    - **end**: End time in seconds, e.g., 1.5, 3.0, 65.8 (required)

    **Other Parameters:**
    - **source**: Source of conversation (default: external_integration). Options:
      - omi, friend, openglass, phone, desktop, apple_watch, bee, plaud, frame, etc.
    - **started_at**: When conversation started (defaults to now)
    - **finished_at**: When conversation finished (calculated from last segment if not provided)
    - **language**: Language code (default: 'en')
    - **geolocation**: Optional geolocation data
    - **folder_id**: Optional ID of one of your folders (from GET /v1/dev/user/folders); skips AI folder assignment
    - **calendar_meeting_context**: Optional calendar meeting (title, participants, start_time, duration_minutes,
      notes…) used as context for the summary

    **Example:**
    ```json
    {
      "transcript_segments": [
        {
          "text": "Hey, how are you doing?",
          "speaker": "SPEAKER_00",
          "is_user": true,
          "start": 0.0,
          "end": 2.5
        },
        {
          "text": "I'm doing great, thanks!",
          "speaker": "SPEAKER_01",
          "is_user": false,
          "start": 2.8,
          "end": 5.2
        }
      ],
      "source": "phone",
      "language": "en"
    }
    ```
    """
    device_ctx = resolve_client_device_from_request(http_request)
    return _create_conversation_from_segments(
        uid,
        request,
        client_device_id=device_ctx.client_device_id,
        client_platform=device_ctx.platform,
    )


@router.delete(
    "/v1/dev/user/conversations/{conversation_id}",
    tags=["Conversations"],
    operation_id="deleteConversation",
    response_model=DeveloperSuccessResponse,
)
def delete_conversation_endpoint(
    conversation_id: str,
    cascade: bool = False,
    uid: ApiKeyAuth = Depends(get_auth_for_conversation_delete),
):
    """
    Delete a conversation by ID.

    This also deletes any associated photos in the conversation's subcollection.

    - **conversation_id**: The ID of the conversation to delete
    - **cascade**: If True, also retract memories extracted from this conversation (defaults to False)
    """
    auth = uid if hasattr(uid, 'uid') else None
    uid = auth.uid if auth is not None else uid
    db_client = None
    if cascade:
        if auth is None:
            raise HTTPException(
                status_code=403,
                detail="Missing Developer API app/key identity for memory memory authorization",
            )
        import database._client as db_client_module

        db_client = getattr(db_client_module, 'db', None)
        auth_context = get_developer_memory_default_memory_write_auth_context(auth)
        write_grant = authorize_memory_external_default_memory_write(auth_context, db_client=db_client)
        if not write_grant.allowed:
            raise HTTPException(
                status_code=write_grant.status_code,
                detail=write_grant.observability,
            )

    conversation = conversations_db.get_conversation(uid, conversation_id)
    if conversation is None and conversation_tombstones.is_deleted(uid, conversation_id):
        # A prior attempt may have purged the lake transcript blob before failing
        # with 503; fall back to the raw parent row so retries can finish cleanup.
        try:
            conversation = conversations_db.get_conversation_raw_snapshot(uid, conversation_id)
        except Exception as error:
            raise HTTPException(
                status_code=503, detail='Conversation storage deletion is busy, please retry'
            ) from error
    if not conversation or conversation.get('deleted', False) or conversation.get('sync_merged_into'):
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.get('is_locked', False):
        raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")

    # Lazy: keep developer routes off the merge/memory import graph so stubbed
    # ``utils.memory.*`` tests can load this module without a complete retraction_scope.
    import os

    from database.account_deletion_operational_holds import StoragePrefixPurgeBlocked, StoragePrefixPurgeError
    from database.legal_holds import (
        DestructiveGateTakeover,
        DestructiveOperationInProgress,
        LegalHoldActive,
        LegalHoldAuthorityUnavailable,
        destructive_operation_gate,
    )
    from services.conversation_frame_evidence import delete_conversation_and_frame_evidence
    from utils.conversations.deletion_batch_purge import deferred_batch_purges
    from utils.log_sanitizer import sanitize
    from utils.other import object_lake
    from utils.other.account_gate_http import account_gate_busy_http_exception
    from utils.other.storage import delete_owner_prompt_embedding_cache, delete_privacy_conversation_audio
    from utils.screen_frames.store import delete_conversation_screen_frames

    try:
        with deferred_batch_purges(uid):
            if cascade:
                from utils.memory.canonical_memory_adapter import ConversationReplacementConflictError
                from utils.memory.memory_service import MemoryService
                from utils.memory.retraction_scope import retraction_can_be_skipped

                memory_service = MemoryService(db_client=db_client)
                with destructive_operation_gate(
                    uid,
                    kind='explicit_memory_deletion',
                    firestore_client=db_client,
                    wait_seconds=20.0,
                    peer_kinds=frozenset({'audio_conversation_deletion'}),
                ):
                    cascade_sources = conversation_tombstones.record_deletion(
                        uid, conversation_id, expected_exists=True
                    )
                    delete_owner_prompt_embedding_cache(uid, conversation_id)
                    if not retraction_can_be_skipped(
                        uid, conversation_id, memory_service=memory_service, db_client=db_client
                    ):
                        try:
                            memory_service.retract_conversation_memories(uid, conversation_id)
                        except ConversationReplacementConflictError as error:
                            logger.exception('event=conversation_delete outcome=retraction_conflict')
                            raise HTTPException(
                                status_code=503,
                                detail='Conversation memory retraction is busy, please retry',
                            ) from error

            with destructive_operation_gate(
                uid,
                kind='audio_conversation_deletion',
                delegate_audio_prefixes=True,
                wait_seconds=20.0,
                peer_kinds=frozenset({'explicit_memory_deletion'}),
            ):
                if not cascade:
                    conversation_tombstones.record_deletion(uid, conversation_id, expected_exists=True)
                    delete_owner_prompt_embedding_cache(uid, conversation_id)
                source_ids = list(conversation.get('sync_merged_from') or [])
                if os.getenv('BUCKET_CANONICAL_AUDIO'):
                    try:
                        raw = conversations_db.get_conversation_raw_snapshot(
                            uid, conversation_id, field_paths=['sync_merged_from']
                        )
                    except Exception as error:
                        raise HTTPException(
                            status_code=503, detail='Conversation storage deletion is busy, please retry'
                        ) from error
                    source_ids = list((raw or {}).get('sync_merged_from') or [])
                try:
                    delete_privacy_conversation_audio(uid, conversation_id, source_ids=source_ids)
                except StoragePrefixPurgeError as error:
                    logger.error(
                        'event=conversation_audio_purge uid=%s conversation_id=%s outcome=%s reason=%s',
                        uid,
                        conversation_id,
                        'blocked' if isinstance(error, StoragePrefixPurgeBlocked) else 'failed',
                        sanitize(error),
                    )
                    raise HTTPException(
                        status_code=503, detail='Conversation storage deletion is busy, please retry'
                    ) from error
                # Back under the original token. Delete frames before their parent disappears
                # because Firestore does not cascade and the GCS objects have no other cleanup.
                delete_conversation_screen_frames(uid, conversation_id)

            # Decide the last source only after audio succeeds. Keep the same gate until the
            # parent and its joined sources are gone, so two overlapping cascades serialize here.
            try:
                if cascade:
                    with destructive_operation_gate(
                        uid,
                        kind='explicit_memory_deletion',
                        firestore_client=db_client,
                        wait_seconds=20.0,
                        peer_kinds=frozenset({'audio_conversation_deletion'}),
                    ):
                        memory_service.retract_inactive_conversation_memories(uid, conversation_id, cascade_sources)
                        delete_conversation_and_frame_evidence(uid, conversation_id)
                else:
                    delete_conversation_and_frame_evidence(uid, conversation_id)
            except object_lake.LakeFetchError as error:
                raise HTTPException(
                    status_code=503, detail='Conversation storage deletion is busy, please retry'
                ) from error
    except conversation_tombstones.ConversationDeleteTargetChanged as error:
        raise HTTPException(
            status_code=409,
            detail='Conversation changed during deletion; refresh and retry',
        ) from error
    except (
        DestructiveGateTakeover,
        DestructiveOperationInProgress,
        LegalHoldActive,
        LegalHoldAuthorityUnavailable,
    ) as error:
        raise account_gate_busy_http_exception() from error
    vector_db.delete_vector(uid, conversation_id)
    vector_db.delete_transcript_chunk_vectors(uid, conversation_id)
    return {"success": True}


@router.patch(
    "/v1/dev/user/conversations/{conversation_id}",
    response_model=Conversation,
    tags=["Conversations"],
    operation_id="updateConversation",
)
def update_conversation_endpoint(
    conversation_id: str,
    request: UpdateConversationRequest,
    uid: str = Depends(get_uid_with_conversations_write),
):
    """
    Update a conversation's title or discard status.

    - **conversation_id**: The ID of the conversation to update
    - **title**: New title for the conversation (optional)
    - **discarded**: Whether the conversation is discarded (optional)
    """

    def visible_conversation():
        conversation = read_product_conversation(conversations_db.get_conversation, uid, conversation_id)
        try:
            cards = media_disclosure.visible_cards(uid, [conversation], owner=True) if conversation else []
        except ConversationMarkersUnavailable as exc:
            raise HTTPException(status_code=503, detail='Conversation temporarily unavailable') from exc
        if not cards:
            raise HTTPException(status_code=404, detail="Conversation not found")
        if cards[0].get('is_locked'):
            raise HTTPException(status_code=402, detail="A paid plan is required to access this conversation.")
        history_gate.require_readable(uid, cards[0])
        return cards[0]

    visible_conversation()
    if request.title is None and request.discarded is None:
        raise HTTPException(status_code=422, detail="At least one field (title or discarded) must be provided")

    if request.title is not None:
        conversations_db.update_conversation_title(uid, conversation_id, request.title.strip())

    if request.discarded is not None:
        if request.discarded:
            lifecycle_service.discard(uid, conversation_id)
        else:
            lifecycle_service.restore_discarded(uid, conversation_id)

    conversation = visible_conversation()
    populate_folder_names(uid, [conversation])
    return project_structured_defaults(conversation)


# ******************************************************
# *********************** GOALS ************************
# ******************************************************


class GoalType(str, Enum):
    boolean = "boolean"
    scale = "scale"
    numeric = "numeric"


class GoalResponse(BaseModel):
    model_config = ConfigDict(title='DeveloperGoal')

    id: str
    goal_id: str
    title: str
    desired_outcome: str
    why_it_matters: Optional[str] = None
    success_criteria: List[str] = Field(default_factory=list)
    horizon_at: Optional[datetime] = None
    status: str
    focus_rank: Optional[int] = None
    metric: Optional[GoalMetric] = None
    source: str
    goal_type: str
    target_value: float
    current_value: float
    min_value: float
    max_value: float
    unit: Optional[str] = None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class CreateGoalRequest(BaseModel):
    model_config = ConfigDict(title='CreateGoalRequest', allow_inf_nan=False)

    title: str = Field(description="The goal title/description", min_length=1, max_length=500)
    desired_outcome: Optional[str] = Field(default=None, max_length=2000)
    why_it_matters: Optional[str] = Field(default=None, max_length=2000)
    success_criteria: List[str] = Field(default_factory=list, max_length=20)
    horizon_at: Optional[datetime] = None
    goal_type: Optional[GoalType] = Field(default=None, description="Optional metric type")
    target_value: Optional[float] = Field(default=None, description="Optional target value")
    current_value: Optional[float] = Field(default=None, description="Optional current progress")
    min_value: Optional[float] = Field(default=None, description="Optional minimum scale value")
    max_value: Optional[float] = Field(default=None, description="Optional maximum scale value")
    unit: Optional[str] = Field(default=None, description="Unit label (e.g., 'users', 'points')")


class UpdateGoalRequest(BaseModel):
    model_config = ConfigDict(title='UpdateGoalRequest', allow_inf_nan=False)

    title: Optional[str] = Field(default=None, description="New title", min_length=1, max_length=500)
    desired_outcome: Optional[str] = Field(default=None, max_length=2000)
    why_it_matters: Optional[str] = Field(default=None, max_length=2000)
    success_criteria: Optional[List[str]] = Field(default=None, max_length=20)
    horizon_at: Optional[datetime] = None
    target_value: Optional[float] = Field(default=None, description="New target value")
    current_value: Optional[float] = Field(default=None, description="New progress value")
    min_value: Optional[float] = Field(default=None, description="New minimum value")
    max_value: Optional[float] = Field(default=None, description="New maximum value")
    unit: Optional[str] = Field(default=None, description="New unit label")

    @field_validator('title', 'desired_outcome')
    @classmethod
    def required_text_cannot_be_null_or_blank(cls, value: Optional[str]) -> str:
        if value is None or not value.strip():
            raise ValueError('required goal text cannot be null or blank')
        return value.strip()

    @field_validator('success_criteria')
    @classmethod
    def success_criteria_cannot_be_null(cls, value: Optional[List[str]]) -> List[str]:
        if value is None:
            raise ValueError('success_criteria cannot be null; use an empty list to clear it')
        return value

    @field_validator('target_value', 'current_value')
    @classmethod
    def required_metric_values_cannot_be_null(cls, value: Optional[float]) -> float:
        if value is None:
            raise ValueError('metric value cannot be null')
        return value


def _serialize_goal_datetimes(goal: dict) -> dict:
    """Convert datetime objects to ISO strings for JSON serialization."""
    goal = normalize_goal_response(goal)
    if 'created_at' in goal and hasattr(goal['created_at'], 'isoformat'):
        goal['created_at'] = goal['created_at'].isoformat()
    if 'updated_at' in goal and hasattr(goal['updated_at'], 'isoformat'):
        goal['updated_at'] = goal['updated_at'].isoformat()
    return goal


@router.get("/v1/dev/user/goals", tags=["Goals"], response_model=List[GoalResponse], operation_id="listGoals")
def get_goals(
    uid: str = Depends(get_uid_with_goals_read),
    limit: int = 10,
    include_inactive: bool = False,
):
    """
    Get user goals.

    - **limit**: Maximum number of goals to return
    - **include_inactive**: If True, includes inactive/completed goals
    """
    # Clamp pagination so a negative value cannot reach Firestore (which raises -> HTTP 500) and an
    # oversized limit cannot stream the whole collection. Mirrors the GET /v3/memories hardening.
    limit = max(1, min(limit, 1000))
    return list_developer_goals(
        uid,
        limit=limit,
        include_inactive=include_inactive,
        goals_db=goals_db,
        response_model=GoalResponse,
        logger=logger,
    )


@router.get("/v1/dev/user/goals/{goal_id}", tags=["Goals"], response_model=GoalResponse, operation_id="getGoal")
def get_goal(
    goal_id: str,
    uid: str = Depends(get_uid_with_goals_read),
    auth: ApiKeyAuth = Depends(get_api_key_auth),
    request: Request = None,
):
    """
    Get a single goal by ID.

    - **goal_id**: The ID of the goal to retrieve
    """
    negative_key = polling_cache.negative_key(request, uid, auth, goal_id)
    if negative_key and polling_cache.missing(external_lists._redis(), negative_key):
        raise HTTPException(404, detail='Goal not found', headers={'X-Omi-List-Cache': 'negative; max-age=10'})
    if negative_key:
        try:
            goal = goals_db.get_goal_by_id(uid, goal_id)
        except (AttributeError, TypeError, ValueError):
            goal = None  # List projection also hides corrupt rows; never cache them as absent.
        else:
            if goal is None:
                polling_cache.remember_missing(external_lists._redis(), negative_key)
    else:
        goals = goals_db.get_all_goals(uid, include_inactive=True)
        goal = next((g for g in goals if g.get('id') == goal_id), None)

    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")

    return _serialize_goal_datetimes(goal)


@router.post("/v1/dev/user/goals", tags=["Goals"], response_model=GoalResponse, operation_id="createGoal")
def create_goal(
    request: CreateGoalRequest,
    uid: str = Depends(get_uid_with_goals_write),
):
    """
    Create a durable goal. Metrics are optional and other goals are never changed implicitly.

    - **title**: The goal title/description (1-500 characters)
    - **goal_type**: Optional metric type: boolean, scale, or numeric
    - **target_value**: Optional target value
    - **current_value**: Optional current progress
    - **min_value**: Optional minimum scale value
    - **max_value**: Optional maximum scale value
    - **unit**: Optional unit label (e.g., 'users', 'points')

    Omit all metric fields to create a qualitative goal.
    """
    if not request.title or len(request.title.strip()) == 0:
        raise HTTPException(status_code=422, detail="title cannot be empty")

    goal_data = {
        'id': f"goal_{uuid.uuid4().hex[:12]}",
        'title': request.title.strip(),
        'desired_outcome': (request.desired_outcome or '').strip() or request.title.strip(),
        'why_it_matters': request.why_it_matters,
        'success_criteria': request.success_criteria,
        'horizon_at': request.horizon_at,
        'goal_type': request.goal_type.value if request.goal_type is not None else None,
        'target_value': request.target_value,
        'current_value': request.current_value,
        'min_value': request.min_value,
        'max_value': request.max_value,
        'unit': request.unit,
    }

    created_goal = goals_db.create_goal(uid, goal_data)
    return _serialize_goal_datetimes(created_goal)


@router.patch("/v1/dev/user/goals/{goal_id}", tags=["Goals"], response_model=GoalResponse, operation_id="updateGoal")
def update_goal(
    goal_id: str,
    request: UpdateGoalRequest,
    uid: str = Depends(get_uid_with_goals_write),
):
    """
    Update a goal.

    - **goal_id**: The ID of the goal to update
    - **title**: New title (optional)
    - **target_value**: New target value (optional)
    - **current_value**: New progress value (optional)
    - **min_value**: New minimum value (optional)
    - **max_value**: New maximum value (optional)
    - **unit**: New unit label (optional)
    """
    update_data = request.model_dump(exclude_unset=True)

    if not update_data:
        raise HTTPException(status_code=422, detail="At least one field must be provided")

    if 'title' in update_data and update_data['title']:
        update_data['title'] = update_data['title'].strip()

    updated_goal = goals_db.update_goal(uid, goal_id, update_data)

    if not updated_goal:
        raise HTTPException(status_code=404, detail="Goal not found")

    return _serialize_goal_datetimes(updated_goal)


@router.patch(
    "/v1/dev/user/goals/{goal_id}/progress",
    tags=["Goals"],
    response_model=GoalResponse,
    operation_id="updateGoalProgress",
)
def update_goal_progress(
    goal_id: str,
    current_value: float = Query(..., description="New progress value", allow_inf_nan=False),
    uid: str = Depends(get_uid_with_goals_write),
):
    """
    Update the progress value of a goal.

    - **goal_id**: The ID of the goal to update
    - **current_value**: New progress value (query parameter)
    """
    updated_goal = goals_db.update_goal_progress(uid, goal_id, current_value)

    if not updated_goal:
        raise HTTPException(status_code=404, detail="Goal not found")

    return _serialize_goal_datetimes(updated_goal)


@router.get(
    "/v1/dev/user/goals/{goal_id}/history",
    tags=["Goals"],
    operation_id="listGoalHistory",
    response_model=List[GoalHistoryEntryResponse],
)
def get_goal_history(
    goal_id: str,
    days: HistoryDays = 30,
    uid: str = Depends(get_uid_with_goals_read),
) -> List[dict]:
    """
    Get progress history for a goal.

    - **goal_id**: The ID of the goal
    - **days**: Number of days of history to return (max 365, default 30)
    """
    history = goals_db.get_goal_history(uid, goal_id, days)
    return [normalize_goal_history_entry(entry) for entry in history]


@router.delete(
    "/v1/dev/user/goals/{goal_id}",
    tags=["Goals"],
    operation_id="deleteGoal",
    response_model=DeveloperSuccessResponse,
)
def delete_goal(
    goal_id: str,
    uid: str = Depends(get_uid_with_goals_write),
):
    """
    Delete a goal by ID.

    - **goal_id**: The ID of the goal to delete
    """
    if not goals_db.delete_goal(uid, goal_id):
        raise HTTPException(status_code=404, detail="Goal not found")
    return {"success": True}
