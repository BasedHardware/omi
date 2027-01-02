from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Union, cast

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi import Request
from fastapi.responses import JSONResponse

import database.conversations as conversations_db
import utils.apps as apps_utils
from utils.app_account_access import require_account_open_to_apps
from utils.apps import verify_api_key
import database.redis_db as redis_db
from database._client import db as firestore_db
from database.conversation_markers import ConversationMarkersUnavailable
from utils.memory.memory_service import MemoryService, truncate_locked_memory_preview
from database.redis_db import get_enabled_apps
import database.action_items as action_items_db
from utils.action_item_visibility import TASK_SOURCE_FIELDS, visible_action_items
import models.integrations as integration_models
import models.conversation as conversation_models
from models.shared import EmptyResponse
from utils.product_metrics import record_product_event
from models.conversation import SearchRequest
from models.app import App
from models.geolocation import Geolocation
from utils.app_integrations import (
    trigger_external_integrations,
)
from utils.notification_dispatch import (
    APP_NOTIFICATION_LIMIT,
    NotificationDispatchStatus,
    NotificationIntent,
    NotificationPolicy,
    dispatch_notification,
)
from utils.conversations.location import get_google_maps_location
from utils.conversations.render import redact_conversation_for_integration
from utils.conversations import history_gate, media_disclosure, transcribing_hold
from utils.conversations.memories import process_external_integration_memory
from utils.conversations.process_conversation import process_conversation
from utils.conversations.search import ConversationSearchUnavailableError, search_conversations
from utils.other.endpoints import check_rate_limit_inline
from utils.executors import run_blocking, db_executor, postprocess_executor, critical_executor
import logging

logger = logging.getLogger(__name__)

# Firestore 'in' filters accept at most 30 values (see database/apps.py, database/chat.py); keep
# well under that so a caller-supplied statuses list can never blow the query up into a 500.
MAX_STATUSES_FILTER_VALUES = 20

# Reads one page may spend to replace cards it had to hide, and the least rows each of the later ones asks for.
MAX_PAGE_READS = 5
REFILL_ROWS = 50

router = APIRouter()


def _charge_read_quota(app_id: str, uid: str, policy_name: str) -> None:
    # Per-(app, user) quota only, fail-open on transient Redis outages so multi-user apps
    # are not throttled across users or turned into 503s during Redis blips.
    check_rate_limit_inline(f"app:{app_id}:uid:{uid}", policy_name)


def _charge_write_quota(app_id: str, uid: str, policy_name: str) -> None:
    check_rate_limit_inline(f"{app_id}:{uid}", policy_name, fail_closed=True)


@contextmanager
def _retry_if_unreadable() -> Iterator[None]:
    """An app must not take an unread deletion for the full text or for a shorter list."""
    try:
        yield
    except (ConversationMarkersUnavailable, ConversationSearchUnavailableError, media_disclosure.CardUnreadable) as exc:
        raise HTTPException(
            status_code=503, detail='Conversations temporarily unavailable', headers={'Retry-After': '2'}
        ) from exc


async def _resolve_geolocation(geolocation: Optional[Geolocation]) -> Optional[Geolocation]:
    """Enrich a raw geolocation with Google Places, keeping the original coordinates when the lookup
    misses (returns None) so a geocode miss does not drop the location. Only enriches a geolocation that
    has coordinates but no google_place_id yet."""
    if geolocation and not geolocation.google_place_id:
        enriched = await run_blocking(
            db_executor, get_google_maps_location, geolocation.latitude, geolocation.longitude
        )
        if enriched:
            return enriched.model_copy(
                update={
                    'latitude': geolocation.latitude,
                    'longitude': geolocation.longitude,
                    'captured_at': geolocation.captured_at,
                    'capture_source': geolocation.capture_source,
                    'accuracy': geolocation.accuracy,
                    'altitude': geolocation.altitude,
                }
            )
    return geolocation


@router.post(
    '/v2/integrations/{app_id}/user/conversations',
    response_model=integration_models.ConversationCreateResponse,
    tags=['integration', 'conversations'],
)
async def create_conversation_via_integration(
    request: Request,
    app_id: str,
    create_conversation: conversation_models.ExternalIntegrationCreateConversation,
    uid: str,
    authorization: Optional[str] = Header(None),
) -> integration_models.ConversationCreateResponse:
    # Verify API key from Authorization header
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header. Must be 'Bearer API_KEY'")

    api_key = authorization.replace('Bearer ', '')
    if not await run_blocking(critical_executor, verify_api_key, app_id, api_key):
        raise HTTPException(status_code=403, detail="Invalid integration API key")

    # Verify if the app exists
    app = await run_blocking(db_executor, apps_utils.get_app_for_execution, app_id, uid)
    if not app:
        raise HTTPException(status_code=404, detail="App not found")

    # Verify if the uid has enabled the app
    enabled_plugins = await run_blocking(db_executor, redis_db.get_enabled_apps, uid)
    if app_id not in enabled_plugins:
        raise HTTPException(status_code=403, detail="App is not enabled for this user")
    await run_blocking(db_executor, require_account_open_to_apps, uid)

    # Check if the app has the capability external_integration > action > create_conversation
    if not apps_utils.app_can_create_conversation(app):
        raise HTTPException(status_code=403, detail="App does not have the capability to create conversations")
    await run_blocking(critical_executor, _charge_write_quota, app_id, uid, "integration:conversations")

    # Time
    started_at = (
        create_conversation.started_at if create_conversation.started_at is not None else datetime.now(timezone.utc)
    )
    finished_at = (
        create_conversation.finished_at
        if create_conversation.finished_at is not None
        else started_at + timedelta(seconds=300)
    )  # 5 minutes
    create_conversation.started_at = started_at
    create_conversation.finished_at = finished_at

    # Geo: enrich raw coordinates with a Google Places lookup. Previously the enriched result was
    # computed and then unconditionally overwritten with the original value, discarding it on every call.
    create_conversation.geolocation = await _resolve_geolocation(create_conversation.geolocation)

    # Language
    language_code = create_conversation.language
    if not language_code:
        language_code = 'en'  # Default to English
        create_conversation.language = language_code

    # Set source to external_integration
    create_conversation.source = conversation_models.ConversationSource.external_integration

    # Set app_id
    create_conversation.app_id = app_id

    # Process
    conversation = await run_blocking(
        postprocess_executor, process_conversation, uid, language_code, create_conversation
    )

    # Always trigger integration
    await trigger_external_integrations(uid, conversation)

    return integration_models.ConversationCreateResponse(status="success", conversation_id=conversation.id)


@router.post(
    '/v2/integrations/{app_id}/user/memories',
    response_model=EmptyResponse,
    tags=['integration', 'memories'],
)
def create_memories_via_integration(
    request: Request,
    app_id: str,
    fact_data: integration_models.ExternalIntegrationCreateMemory,
    uid: str,
    authorization: Optional[str] = Header(None),
) -> Dict[str, Any]:
    # Verify API key from Authorization header
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header. Must be 'Bearer API_KEY'")

    api_key = authorization.replace('Bearer ', '')
    if not verify_api_key(app_id, api_key):
        raise HTTPException(status_code=403, detail="Invalid integrationAPI key")

    # Verify if the app exists
    app = apps_utils.get_app_for_execution(app_id, uid)
    if not app:
        raise HTTPException(status_code=404, detail="App not found")

    # Verify if the uid has enabled the app
    enabled_plugins = redis_db.get_enabled_apps(uid)
    if app_id not in enabled_plugins:
        raise HTTPException(status_code=403, detail="App is not enabled for this user")
    require_account_open_to_apps(uid)

    # Check if the app has the capability external_integration > action > create_memories / create_facts
    if not apps_utils.app_can_create_memories(app):
        raise HTTPException(status_code=403, detail="App does not have the capability to create memories")
    _charge_write_quota(app_id, uid, "integration:memories")

    # Validate that text is provided or explicit facts are provided
    if (not fact_data.text or len(fact_data.text.strip()) == 0) and (
        not fact_data.memories or len(fact_data.memories) == 0
    ):
        raise HTTPException(
            status_code=422, detail="Either text or explicit memories(facts) are required and cannot be empty"
        )

    # Process and save the memory using the utility function
    process_external_integration_memory(uid, fact_data, app_id)

    record_product_event(
        'memory_created',
        client_kind='unknown',
        source='integration',
        uid=uid,
    )
    # Empty response
    return {}


@router.get(
    '/v2/integrations/{app_id}/memories',
    response_model=integration_models.MemoriesResponse,
    response_model_exclude_none=True,
    tags=['integration', 'memories'],
)
def get_memories_via_integration(
    request: Request,
    app_id: str,
    uid: str,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0, le=10000),
    authorization: Optional[str] = Header(None),
) -> Dict[str, Any]:
    """
    Get all memories (facts) for a user via integration API.
    Authentication is required via API key in the Authorization header.
    """
    # Verify API key from Authorization header
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header. Must be 'Bearer API_KEY'")

    api_key = authorization.replace('Bearer ', '')
    if not verify_api_key(app_id, api_key):
        raise HTTPException(status_code=403, detail="Invalid integrationAPI key")

    # Verify if the app exists
    app = apps_utils.get_app_for_execution(app_id, uid)
    if not app:
        raise HTTPException(status_code=404, detail="App not found")

    # Verify if the uid has enabled the app
    enabled_plugins = redis_db.get_enabled_apps(uid)
    if app_id not in enabled_plugins:
        raise HTTPException(status_code=403, detail="App is not enabled for this user")
    require_account_open_to_apps(uid)

    # Check if the app has the capability to read memories
    if not apps_utils.app_can_read_memories(app):
        raise HTTPException(status_code=403, detail="App does not have the capability to read memories")
    _charge_read_quota(app_id, uid, "integration:memories_read")

    memories = MemoryService(db_client=firestore_db).read(uid, limit=limit, offset=offset)
    memory_items: List[integration_models.MemoryItem] = []
    for memory in memories:
        try:
            # Keep the released integration privacy contract: a locked memory
            # may be listed, but only with its bounded preview.  MemoryService
            # is the authority for both physical origins, so apply the same
            # exposure rule after the universal read rather than trusting the
            # route's former legacy-only branch.
            exposed = truncate_locked_memory_preview(memory)
            memory_items.append(integration_models.MemoryItem(**exposed.model_dump(mode='json')))
        except Exception as e:  # noqa: BLE001 - intentional broad catch: skip any malformed record
            logger.error(f"Error parsing memory {getattr(memory, 'id', None)}: {str(e)}")
            continue

    return {"memories": memory_items}


@router.get(
    '/v2/integrations/{app_id}/conversations',
    response_model=integration_models.ConversationsResponse,
    response_model_exclude_none=True,
    tags=['integration', 'conversations'],
)
def get_conversations_via_integration(
    request: Request,
    app_id: str,
    uid: str,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0, le=10000),
    include_discarded: bool = Query(False),
    statuses: List[str] = Query([]),
    start_date: Optional[Union[datetime, str]] = Query(
        None, description="Filter conversations after this date (ISO format)"
    ),
    end_date: Optional[Union[datetime, str]] = Query(
        None, description="Filter conversations before this date (ISO format)"
    ),
    max_transcript_segments: int = Query(
        100,
        ge=-1,
        le=1000,
        description="Maximum number of transcript segments to include per conversation. Legacy -1 is clamped to 1000.",
    ),
    authorization: Optional[str] = Header(None),
) -> Dict[str, Any]:
    """
    Get all conversations for a user via integration API.
    Authentication is required via API key in the Authorization header.

    Optional date range filtering:
    - start_date: Filter conversations after this date (ISO format)
    - end_date: Filter conversations before this date (ISO format)
    """
    # Verify API key from Authorization header
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header. Must be 'Bearer API_KEY'")

    api_key = authorization.replace('Bearer ', '')
    if not verify_api_key(app_id, api_key):
        raise HTTPException(status_code=403, detail="Invalid API key")

    # Verify if the app exists
    app = apps_utils.get_app_for_execution(app_id, uid)
    if not app:
        raise HTTPException(status_code=404, detail="App not found")

    # Verify if the uid has enabled the app
    enabled_plugins = redis_db.get_enabled_apps(uid)
    if app_id not in enabled_plugins:
        raise HTTPException(status_code=403, detail="App is not enabled for this user")
    require_account_open_to_apps(uid)

    # Check if the app has the capability to read conversations
    if not apps_utils.app_can_read_conversations(app):
        raise HTTPException(status_code=403, detail="App does not have the capability to read conversations")
    _charge_read_quota(app_id, uid, "integration:conversations_read")

    if len(statuses) > MAX_STATUSES_FILTER_VALUES:
        raise HTTPException(status_code=400, detail=f"statuses accepts at most {MAX_STATUSES_FILTER_VALUES} values")

    # Convert string dates to datetime objects if needed
    if isinstance(start_date, str) and start_date:
        try:
            if len(start_date) == 10:  # YYYY-MM-DD
                dt = datetime.strptime(start_date, '%Y-%m-%d')
                start_date = dt.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
            else:
                start_date = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Invalid start_date format. Use ISO format (YYYY-MM-DDTHH:MM:SS.sssZ) or YYYY-MM-DD",
            )

    if isinstance(end_date, str) and end_date:
        try:
            if len(end_date) == 10:  # YYYY-MM-DD
                dt = datetime.strptime(end_date, '%Y-%m-%d')
                end_date = dt.replace(hour=23, minute=59, second=59, microsecond=999999, tzinfo=timezone.utc)
            else:
                end_date = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Invalid end_date format. Use ISO format (YYYY-MM-DDTHH:MM:SS.sssZ) or YYYY-MM-DD",
            )
    found: Dict[str, Dict[str, Any]] = {}
    with _retry_if_unreadable():
        for attempt in range(MAX_PAGE_READS):
            page: Dict[str, Any] = {}
            rows = conversations_db.get_conversations(
                uid,
                limit=max(limit - len(found), REFILL_ROWS) if attempt else limit,
                offset=offset,
                include_discarded=include_discarded,
                presentation=True,
                statuses=statuses,
                start_date=cast(Optional[datetime], start_date),
                end_date=cast(Optional[datetime], end_date),
                cursor_page=page,
            )
            # A conversation stored between two reads moves the rows, so the next read can repeat one.
            for card in media_disclosure.visible_cards(uid, rows):
                found.setdefault(card['id'], card)
            # An app may stop at a short page, so fill the places of hidden cards.
            if len(found) >= limit or not page.get('has_more'):
                break
            offset += page['storage_rows']

    # Convert database conversations
    conversation_items: List[integration_models.ConversationItem] = []
    history = history_gate.HistoryGate(uid)
    for conv in [*found.values()][:limit]:
        try:
            conv = history.row(transcribing_hold.project(conv))
            redact_conversation_for_integration(conv)
            item = integration_models.ConversationItem.model_validate(conv)

            # Limit transcript segments (legacy -1 clamps to 1000)
            segment_cap = 1000 if max_transcript_segments == -1 else max_transcript_segments
            if item.transcript_segments and len(item.transcript_segments) > segment_cap:
                item.transcript_segments = item.transcript_segments[:segment_cap]

            # Convert to dict with exclude_none=True to remove null values
            conversation_items.append(item)
        except Exception as e:
            logger.error(f"Error parsing conversation {conv.get('id')}: {str(e)}")
            continue

    # Create response with exclude_none=True
    response = integration_models.ConversationsResponse(conversations=conversation_items)
    return response.model_dump(exclude_none=True)


@router.post(
    '/v2/integrations/{app_id}/search/conversations',
    response_model=integration_models.SearchConversationsResponse,
    response_model_exclude_none=True,
    tags=['integration', 'conversations'],
)
def search_conversations_via_integration(
    request: Request,
    app_id: str,
    uid: str,
    search_request: SearchRequest,
    max_transcript_segments: int = Query(
        100,
        ge=-1,
        le=1000,
        description="Maximum number of transcript segments to include per conversation. Legacy -1 is clamped to 1000.",
    ),
    authorization: Optional[str] = Header(None),
) -> Dict[str, Any]:
    """
    Search conversations for a user via integration API.
    Authentication is required via API key in the Authorization header.
    """
    # Verify API key from Authorization header
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header. Must be 'Bearer API_KEY'")

    api_key = authorization.replace('Bearer ', '')
    if not verify_api_key(app_id, api_key):
        raise HTTPException(status_code=403, detail="Invalid API key")

    # Verify if the app exists
    app = apps_utils.get_app_for_execution(app_id, uid)
    if not app:
        raise HTTPException(status_code=404, detail="App not found")

    # Verify if the uid has enabled the app
    enabled_plugins = redis_db.get_enabled_apps(uid)
    if app_id not in enabled_plugins:
        raise HTTPException(status_code=403, detail="App is not enabled for this user")
    require_account_open_to_apps(uid)

    # Check if the app has the capability to read conversations
    if not apps_utils.app_can_read_conversations(app):
        raise HTTPException(status_code=403, detail="App does not have the capability to read conversations")
    _charge_read_quota(app_id, uid, "integration:search")

    # Convert ISO datetime strings to Unix timestamps if provided
    start_timestamp = None
    end_timestamp = None

    if search_request.start_date:
        try:
            start_date_str = search_request.start_date
            if len(start_date_str) == 10:  # YYYY-MM-DD
                dt = datetime.strptime(start_date_str, '%Y-%m-%d')
                start_dt = dt.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
            else:
                start_dt = datetime.fromisoformat(start_date_str.replace('Z', '+00:00'))
            start_timestamp = int(start_dt.timestamp())
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Invalid start_date format. Use ISO format (YYYY-MM-DDTHH:MM:SS.sssZ) or YYYY-MM-DD",
            )

    if search_request.end_date:
        try:
            end_date_str = search_request.end_date
            if len(end_date_str) == 10:  # YYYY-MM-DD
                dt = datetime.strptime(end_date_str, '%Y-%m-%d')
                end_dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999, tzinfo=timezone.utc)
            else:
                end_dt = datetime.fromisoformat(end_date_str.replace('Z', '+00:00'))
            end_timestamp = int(end_dt.timestamp())
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Invalid end_date format. Use ISO format (YYYY-MM-DDTHH:MM:SS.sssZ) or YYYY-MM-DD",
            )

    history = history_gate.HistoryGate(uid)
    start_timestamp = history.floor_timestamp(start_timestamp)

    # Search conversations
    with _retry_if_unreadable():
        search_results = search_conversations(
            query=search_request.query,
            page=cast(int, search_request.page),
            per_page=cast(int, search_request.per_page),
            uid=uid,
            include_discarded=cast(bool, search_request.include_discarded),
            start_date=cast(int, start_timestamp),
            end_date=cast(int, end_timestamp),
        )

    # Extract conversation IDs from search results
    conversation_ids = [conv.get('id') for conv in search_results['items']]

    # Get full conversation data using the IDs
    full_conversations = []
    if conversation_ids:
        # Hydration must honour the same include_discarded the search above ran with, or a
        # discarded match is dropped here after the search window already moved past it.
        with _retry_if_unreadable():
            full_conversations = conversations_db.get_conversations_by_id(
                uid,
                conversation_ids,
                include_discarded=cast(bool, search_request.include_discarded),
            )
            full_conversations = media_disclosure.visible_cards(uid, full_conversations, for_search=True)

    # Convert database conversations to integration model
    conversation_items: List[integration_models.ConversationItem] = []
    for conv in full_conversations:
        if history.hides(conv):
            continue
        try:
            redact_conversation_for_integration(conv)
            item = integration_models.ConversationItem.model_validate(conv)

            # Limit transcript segments (legacy -1 clamps to 1000)
            segment_cap = 1000 if max_transcript_segments == -1 else max_transcript_segments
            if item.transcript_segments and len(item.transcript_segments) > segment_cap:
                item.transcript_segments = item.transcript_segments[:segment_cap]

            conversation_items.append(item)
        except Exception as e:
            logger.error(f"Error parsing conversation {conv.get('id')}: {str(e)}")
            continue

    # Create response with pagination info
    response = integration_models.SearchConversationsResponse(
        conversations=conversation_items,
        total_pages=search_results['total_pages'],
        current_page=search_results['current_page'],
        per_page=search_results['per_page'],
    )

    return response.model_dump(exclude_none=True)


@router.post(
    '/v2/integrations/{app_id}/notification',
    response_model=integration_models.IntegrationNotificationResponse,
    tags=['integration', 'notifications'],
)
def send_notification_via_integration(
    request: Request, app_id: str, message: str, uid: str, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    # Verify API key from Authorization header
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header. Must be 'Bearer API_KEY'")

    api_key = authorization.replace('Bearer ', '')
    if not verify_api_key(app_id, api_key):
        raise HTTPException(status_code=403, detail="Invalid API key")

    # Verify if the app exists
    app_data = cast(Optional[Dict[str, Any]], apps_utils.get_available_app_by_id(app_id, uid, fresh=True))  # type: ignore[reportUnknownMemberType]  # utils.apps.get_available_app_by_id returns bare dict
    if not app_data:
        raise HTTPException(status_code=404, detail='App not found')

    app = App(**app_data)

    # Check if user has app installed
    user_enabled = set(get_enabled_apps(uid))
    if app_id not in user_enabled:
        raise HTTPException(status_code=403, detail='User does not have this app installed')
    require_account_open_to_apps(uid, 'User does not have this app installed')

    outcome = dispatch_notification(
        NotificationIntent.app_integration(
            user_id=uid,
            app_name=app.name,
            app_id=app.id,
            message=message,
            source='api.v2.integration',
            policy=NotificationPolicy.EXTERNAL_APP_HOURLY,
        )
    )
    if outcome.rate_limit is None:
        raise RuntimeError('external app notification dispatch did not return rate-limit metadata')
    headers = outcome.rate_limit.headers()

    if outcome.status == NotificationDispatchStatus.SUPPRESSED:
        return JSONResponse(
            status_code=429,
            headers=headers,
            content={'detail': f'Rate limit exceeded. Maximum {APP_NOTIFICATION_LIMIT} notifications per hour.'},
        )

    return JSONResponse(status_code=200, headers=headers, content={'status': 'Ok'})


@router.get(
    '/v2/integrations/{app_id}/tasks',
    response_model=integration_models.TasksResponse,
    response_model_exclude_none=True,
    tags=['integration', 'tasks'],
)
def get_tasks_via_integration(
    request: Request,
    app_id: str,
    uid: str,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0, le=10000),
    completed: Optional[bool] = Query(None, description="Filter by completion status"),
    conversation_id: Optional[str] = Query(None, description="Filter by conversation ID"),
    start_date: Optional[Union[datetime, str]] = Query(
        None, description="Filter by creation start date (ISO format or YYYY-MM-DD)"
    ),
    end_date: Optional[Union[datetime, str]] = Query(
        None, description="Filter by creation end date (ISO format or YYYY-MM-DD)"
    ),
    due_start_date: Optional[Union[datetime, str]] = Query(
        None, description="Filter by due start date (ISO format or YYYY-MM-DD)"
    ),
    due_end_date: Optional[Union[datetime, str]] = Query(
        None, description="Filter by due end date (ISO format or YYYY-MM-DD)"
    ),
    authorization: Optional[str] = Header(None),
) -> Dict[str, Any]:
    """
    Get all tasks (action items) for a user via integration API.
    Authentication is required via API key in the Authorization header.

    Optional filters:
    - **completed**: Filter by completion status (true/false/null for all)
    - **conversation_id**: Filter by conversation ID
    - **start_date**: Filter by creation start date (ISO format or YYYY-MM-DD)
    - **end_date**: Filter by creation end date (ISO format or YYYY-MM-DD)
    - **due_start_date**:  Filter by due start date (ISO format or YYYY-MM-DD)
    - **due_end_date**: Filter by due end date (ISO format or YYYY-MM-DD)
    """
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header. Must be 'Bearer API_KEY'")

    api_key = authorization.replace('Bearer ', '')
    if not verify_api_key(app_id, api_key):
        raise HTTPException(status_code=403, detail="Invalid API key")

    app = apps_utils.get_app_for_execution(app_id, uid)
    if not app:
        raise HTTPException(status_code=404, detail="App not found")

    enabled_plugins = redis_db.get_enabled_apps(uid)
    if app_id not in enabled_plugins:
        raise HTTPException(status_code=403, detail="App is not enabled for this user")
    require_account_open_to_apps(uid)

    if not apps_utils.app_can_read_tasks(app):
        raise HTTPException(status_code=403, detail="App does not have the capability to read tasks")
    _charge_read_quota(app_id, uid, "integration:tasks_read")

    if isinstance(start_date, str) and start_date:
        try:
            if len(start_date) == 10:  # YYYY-MM-DD
                dt = datetime.strptime(start_date, '%Y-%m-%d')
                start_date = dt.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
            else:
                start_date = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Invalid start_date format. Use ISO format (YYYY-MM-DDTHH:MM:SS.sssZ) or YYYY-MM-DD",
            )

    if isinstance(end_date, str) and end_date:
        try:
            if len(end_date) == 10:  # YYYY-MM-DD
                dt = datetime.strptime(end_date, '%Y-%m-%d')
                end_date = dt.replace(hour=23, minute=59, second=59, microsecond=999999, tzinfo=timezone.utc)
            else:
                end_date = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Invalid end_date format. Use ISO format (YYYY-MM-DDTHH:MM:SS.sssZ) or YYYY-MM-DD",
            )

    if isinstance(due_start_date, str) and due_start_date:
        try:
            if len(due_start_date) == 10:  # YYYY-MM-DD
                dt = datetime.strptime(due_start_date, '%Y-%m-%d')
                due_start_date = dt.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
            else:
                due_start_date = datetime.fromisoformat(due_start_date.replace('Z', '+00:00'))
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Invalid due_start_date format. Use ISO format (YYYY-MM-DDTHH:MM:SS.sssZ) or YYYY-MM-DD",
            )

    if isinstance(due_end_date, str) and due_end_date:
        try:
            if len(due_end_date) == 10:  # YYYY-MM-DD
                dt = datetime.strptime(due_end_date, '%Y-%m-%d')
                due_end_date = dt.replace(hour=23, minute=59, second=59, microsecond=999999, tzinfo=timezone.utc)
            else:
                due_end_date = datetime.fromisoformat(due_end_date.replace('Z', '+00:00'))
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Invalid due_end_date format. Use ISO format (YYYY-MM-DDTHH:MM:SS.sssZ) or YYYY-MM-DD",
            )
    tasks = action_items_db.get_action_items(
        uid=uid,
        conversation_id=conversation_id,
        completed=completed,
        start_date=cast(Optional[datetime], start_date),
        end_date=cast(Optional[datetime], end_date),
        due_start_date=cast(Optional[datetime], due_start_date),
        due_end_date=cast(Optional[datetime], due_end_date),
        limit=limit,
        offset=offset,
        extra_fields=TASK_SOURCE_FIELDS,
    )

    task_items: List[integration_models.TaskItem] = []
    for task in visible_action_items(uid, tasks):
        task_data = task.copy()
        if task_data.get('is_locked', False):
            description = task_data.get('description') or ''
            task_data['description'] = (description[:70] + '...') if len(description) > 70 else description
        try:
            task_items.append(integration_models.TaskItem(**task_data))
        except Exception as e:  # noqa: BLE001 - intentional broad catch: skip any malformed record
            # One malformed/legacy record must not 500 the whole page; skip it (mirrors the
            # conversation conversion guard in get_conversations_via_integration).
            logger.error(f"Error parsing task {task_data.get('id')}: {str(e)}")
            continue

    response = integration_models.TasksResponse(tasks=task_items)
    return response.model_dump(exclude_none=True)
