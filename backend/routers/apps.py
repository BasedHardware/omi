"""Marketplace app details, authoring, personas, reviews, moderation and MCP connections.

App definitions, tool names and URLs are external, untrusted content rendered
back to clients, so HTML escaping and URL validation happen at this boundary
rather than in the stored documents.
"""

from utils.generated_compute import generated_compute_allowed, require_generated_compute, generated_compute_configured
import json
import logging
import os
import time
import uuid
from html import escape
from datetime import datetime, timezone
from functools import partial

import httpx
import jwt
from typing import Annotated, List, Literal, Optional
from urllib.parse import urlparse
from redis.exceptions import RedisError
from pydantic import BaseModel as PydanticBaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from ulid import ULID
from fastapi import APIRouter, Body, Depends, Form, UploadFile, File, HTTPException, Header, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from models.app_access import requested_access
from database import redis_db as app_state
from config import play_billing as play_billing_config
from config.refactor_modes import default_off

from langchain_core.messages import SystemMessage, HumanMessage
from utils.admin_key import has_valid_admin_key
from utils.apps import fetch_app_chat_tools_from_manifest
from utils.executors import (
    critical_executor,
    db_executor,
    llm_executor,
    postprocess_executor,
    storage_executor,
    run_blocking,
    start_background_task,
    submit_with_context,
)
from utils.webhook_delivery import DeliveryBlocked, DeliveryCheckUnavailable
from utils.http_client import UnsafeWebhookURLError
from utils.multipart import APP_IMAGE_MAX_PART_SIZE, MultipartMaxPartSizeRoute, max_part_size
from utils.plugin_transport import (
    ZAPIER_CONNECTION,
    authorize_app_setup,
    opaque_connection_token,
    plugin_transport,
    strip_launch_credentials,
)
from utils.plugin_transport_wire import nonce_key, nonce_ttl, single_header
from utils.plugin_backup_audio import backup_audio_manifest
from utils.log_sanitizer import sanitize
from utils.mcp_client import (
    McpAuthenticationRequired,
    build_refreshed_oauth_payload,
    discover_oauth_metadata,
    register_oauth_client,
    build_authorization_url,
    exchange_oauth_code,
    refresh_oauth_token,
    discover_mcp_tools,
    fetch_brandfetch_logo,
    create_mcp_oauth_state,
    consume_mcp_oauth_state,
    generate_pkce_pair,
)

from database.apps import (
    apply_versioned_app_review,
    change_app_approval_status,
    commit_mcp_oauth_token_refresh,
    get_unapproved_public_apps_db,
    get_app_by_id_db,
    resolve_marketplace_app,
    add_app_to_db,
    add_persona_to_db,
    update_app_in_db,
    complete_mcp_oauth_authorization,
    update_app_visibility_in_db,
    get_personas_by_username_db,
    claim_username,
    get_persona_by_id_db,
    delete_persona_if_active_db,
    get_persona_by_twitter_handle_db,
    migrate_app_owner_id_db,
    get_user_persona_by_uid,
    get_omi_persona_apps_by_uid_db,
    set_app_popular_if_active_db,
)
from database.persona_sources import save_persona_edit
from models.persona_sources import (
    EditRefused,
    edit_sources,
    keep_kind,
    prompt_locked,
    sources_updates,
    text_key,
)
from database.webhook_health import clear_app_webhook_health
from database.auth import get_user_from_uid
from database.redis_claims import claim_key
from database.redis_db import (
    request_deadline_redis_client,
    enable_app,
    delete_app_cache_by_id,
)
from utils.apps import (
    get_specific_user_review,
    active_app_creator_records,
    app_for_viewer,
    get_persona_for_viewer,
    is_app_creator_deletion_blocked,
    get_available_app_by_id,
    invalidate_approved_apps_cache,
    invalidate_popular_apps_cache,
    get_available_app_by_id_with_reviews,
    set_app_review,
    add_tester,
    add_app_access_for_tester,
    remove_app_access_for_tester,
    upsert_app_payment_link,
    get_is_user_paid_app,
    generate_persona_prompt,
    generate_persona_desc,
    rebuild_persona,
    increment_username,
    validate_app_endpoints_for_reenable,
)

from database.memories import migrate_memories

from utils.llm.persona import generate_persona_intro_message
from utils.llm.app_generator import generate_description, generate_description_and_emoji
from utils.llm.app_generation_prompts import app_generation_prompts_from_llm_payload, app_generation_prompts_response
from utils.subscription import enforce_chat_quota
from utils.llm.usage_tracker import track_usage, Features
from utils.notifications import send_notification, send_app_review_reply_notification, send_new_app_review_notification
from utils.other import endpoints as auth
from utils.request_validation import (
    backfill_app_home_url_from_auth_steps,
    normalize_required_webhook_url,
    parse_form_json,
)
from models.app import (
    PrivateSources,
    App,
    ActionType,
    AppCreate,
    AppUpdate,
    ChatTool,
    has_mcp_integration,
    is_persona,
    redact_app_credentials,
    runs_as_persona,
    sent_app_fields,
    without_unused_persona_prompt,
)
from utils.other.storage import upload_app_logo, delete_app_logo, upload_app_thumbnail, get_app_thumbnail_url
from utils.social import (
    get_twitter_profile,
    verify_latest_tweet,
    upsert_persona_from_twitter_profile,
    add_twitter_to_persona,
)

logger = logging.getLogger(__name__)

router = APIRouter(route_class=MultipartMaxPartSizeRoute)

_PUBLICATION_REVIEW = {'approved': False, 'status': 'under-review'}
_CHAT_TOOL_LIST = TypeAdapter(List[ChatTool])


def _safe_app_from_dict(app: Optional[dict]) -> Optional[App]:
    if not isinstance(app, dict):
        return None
    try:
        return App(**app)
    except (ValidationError, TypeError):
        return None


def _chat_tools_changed(app: dict, updates: dict) -> bool:
    if 'chat_tools' not in updates:
        return False
    try:
        stored = _CHAT_TOOL_LIST.validate_python(app.get('chat_tools') or [])
    except ValidationError:
        return True
    proposed = _CHAT_TOOL_LIST.validate_python(updates['chat_tools'] or [])
    return json.dumps(_CHAT_TOOL_LIST.dump_python(stored, mode='json'), sort_keys=True) != json.dumps(
        _CHAT_TOOL_LIST.dump_python(proposed, mode='json'), sort_keys=True
    )


def _requires_review(app: dict, updates: dict) -> bool:
    return _chat_tools_changed(app, updates) or bool(requested_access({**app, **updates}) - requested_access(app))


def _prepare_owner_app_update(app: dict, updates: dict) -> None:
    if has_mcp_integration(app):
        # The MCP endpoints manage the registered connection. A catalog payload used
        # for a metadata edit cannot replace its stored integration or credentials.
        updates.pop('external_integration', None)
        private = updates.get('private')
        if private is None:
            updates.pop('private', None)
            private = app.get('private')
        if not private and (app.get('private') or _requires_review(app, updates)):
            updates.update(_PUBLICATION_REVIEW)
    elif has_mcp_integration(updates):
        updates.update(_PUBLICATION_REVIEW)
    else:
        _prepare_catalog_tool_review(app, updates)


def _requested_sources(data: dict) -> Optional[PrivateSources]:
    """The owner's answer sent while creating or publishing a persona. Clients that cannot ask omit it."""
    requested = data.pop('private_sources', None)
    if requested is not None and requested not in ('allowed', 'public_only'):
        raise HTTPException(status_code=422, detail='private_sources must be allowed or public_only')
    return requested


def _new_persona_sources(data: dict, requested: Optional[PrivateSources]) -> dict:
    """The stored answer for a persona created public. A private one is asked when it is published."""
    return {} if data.get('private') is True else sources_updates({}, requested)


def _save_owner_edit(*args, **kwargs) -> dict | None:
    try:
        return save_persona_edit(*args, **kwargs)
    except EditRefused as e:
        raise HTTPException(status_code=409, detail=str(e))


def _keep_app_kind(app: dict, updates: dict) -> None:
    """Keep the app a persona, or refuse to make it one before the edit uploads or claims anything."""
    try:
        keep_kind(app, updates)
    except EditRefused as e:
        raise HTTPException(status_code=409, detail=str(e))


def _limit_source_choice(uid: str, requested: Optional[PrivateSources]) -> None:
    """An answer can start a rebuild, so every route that takes one shares the same hourly limit."""
    if requested:
        auth.check_rate_limit_inline(uid, 'apps:persona_sources')


def _start_rebuild(persona: dict, was: dict) -> None:
    """Rebuild what this write left waiting. An unchanged answer leaves the rebuild already started to finish;
    the daily refresh retries one that failed."""
    if persona.get('persona_rebuild') and any(
        persona.get(field) != was.get(field) for field in ('private_sources', 'persona_rebuild')
    ):
        submit_with_context(postprocess_executor, rebuild_persona, persona)


def _prepare_catalog_tool_review(app: dict, updates: dict) -> None:
    """Compare the final tool definitions after resolving any manifest endpoints."""
    if not app.get('approved') or updates.get('private', app.get('private')) or 'approved' in updates:
        return
    if _requires_review(app, updates):
        updates.update(_PUBLICATION_REVIEW)


def _invalidate_catalog_update(app: dict, updates: dict) -> None:
    if (app.get('approved') and not app.get('private')) or app.get('has_draft'):
        invalidate_approved_apps_cache()
    if app.get('is_popular') and ('approved' in updates or 'is_popular' in updates or 'private' in updates):
        invalidate_popular_apps_cache()
    delete_app_cache_by_id(updates['id'])


def _unlist_private_popular(app: dict, updates: dict) -> None:
    """A popular app that becomes private leaves the popular list."""
    if updates.get('private') is True and app.get('is_popular'):
        updates['is_popular'] = False


async def _apply_discovered_tools(app_data: dict, update_dict: dict) -> None:
    """Write re-discovered tools; a changed list on a public app goes back to review."""
    if await run_blocking(db_executor, is_app_creator_deletion_blocked, app_data, fresh=True):
        raise HTTPException(status_code=404, detail='App not found')
    review = not app_data.get('private') and _requires_review(app_data, update_dict)
    if review:
        update_dict.update(_PUBLICATION_REVIEW)
    await run_blocking(db_executor, update_app_in_db, update_dict)
    await run_blocking(db_executor, delete_app_cache_by_id, update_dict['id'])
    if review:
        await run_blocking(db_executor, invalidate_approved_apps_cache)
        await run_blocking(db_executor, invalidate_popular_apps_cache)


class AppThumbnailUploadResponse(PydanticBaseModel):
    thumbnail_url: str
    thumbnail_id: str


class AppMutationResponse(PydanticBaseModel):
    status: str


class AppManifestRefreshResponse(AppMutationResponse):
    tools_count: int = 0


class AppCreateResponse(AppMutationResponse):
    app_id: str


class AppMigrationResponse(AppMutationResponse):
    message: str


class McpAddServerResponse(PydanticBaseModel):
    app_id: str
    requires_oauth: bool
    auth_url: Optional[str] = None
    tools_count: Optional[int] = None
    tool_names: List[str] = Field(default_factory=list)


class McpRefreshToolsResponse(PydanticBaseModel):
    tools_count: int
    tool_names: List[str] = Field(default_factory=list)


class UnapprovedPublicAppResponse(PydanticBaseModel):
    model_config = ConfigDict(extra='allow')

    id: Optional[str] = None
    name: Optional[str] = None
    uid: Optional[str] = None
    private: Optional[bool] = None
    approved: Optional[bool] = None
    status: Optional[str] = None
    category: Optional[str] = None
    author: Optional[str] = None
    description: Optional[str] = None
    image: Optional[str] = None
    capabilities: List[str] = Field(default_factory=list)


class AppDescriptionGenerationResponse(PydanticBaseModel):
    description: str


class AppDescriptionEmojiGenerationResponse(PydanticBaseModel):
    description: str
    emoji: str


class AppPromptsGenerationResponse(PydanticBaseModel):
    prompts: List[str]


class AppDraftGenerationResponse(PydanticBaseModel):
    name: str
    description: str
    category: str
    capabilities: List[str]
    chat_prompt: Optional[str] = None
    memory_prompt: Optional[str] = None


class AppGenerationResponse(PydanticBaseModel):
    status: str
    app: AppDraftGenerationResponse


class AppIconGenerationResponse(PydanticBaseModel):
    status: str
    icon_base64: str
    mime_type: str


class PersonaMutationResponse(AppMutationResponse):
    app_id: str
    username: str


class TwitterProfileResponse(PydanticBaseModel):
    name: str
    profile: str
    rest_id: str
    avatar: str
    desc: str
    friends: int
    sub_count: int
    id: str
    status: str
    persona_id: Optional[str] = None
    persona_username: Optional[str] = None


class TwitterOwnershipVerificationResponse(PydanticBaseModel):
    tweet: str
    verified: bool
    persona_id: Optional[str] = None


class TwitterInitialMessageResponse(PydanticBaseModel):
    message: str


class PersonaRecordResponse(App):
    doc_id: Optional[str] = None


# ******************************************************
# ******************* REQUEST MODELS *******************
# ******************************************************


class ReviewAppRequest(PydanticBaseModel):
    score: float
    review: Optional[str] = None
    username: Optional[str] = None
    response: Optional[str] = None


class ReplyToReviewRequest(PydanticBaseModel):
    reviewer_uid: str
    response: str


class GenerateDescriptionRequest(PydanticBaseModel):
    name: str
    description: str


class GenerateDescriptionEmojiRequest(PydanticBaseModel):
    name: str
    prompt: str


class GenerateAppRequest(PydanticBaseModel):
    prompt: str = ''


class GenerateAppIconRequest(PydanticBaseModel):
    name: str = ''
    description: str = ''
    category: str = 'other'


class AddTesterRequest(PydanticBaseModel):
    model_config = ConfigDict(extra='allow')

    uid: str
    apps: List[str]


class TesterAccessRequest(PydanticBaseModel):
    uid: str
    app_id: str


def _logo_temp_path(app_id: str) -> str:
    """Server-chosen staging path for an app/persona logo.

    Never derived from the client's upload filename (path traversal). One file
    per app id, so repeated uploads overwrite instead of accumulating.
    """
    return f"_temp/apps/{os.path.basename(app_id)}.png"


def _write_file(path: str, data: bytes):
    """Write bytes to file — offloaded to storage_executor."""
    with open(path, 'wb') as f:
        f.write(data)


def _upload_logo(app_id: str, contents: bytes) -> str:
    """Stage the logo only for the upload; the staging file never outlives the call."""
    os.makedirs('_temp/apps', exist_ok=True)
    # Unique per call: concurrent uploads for one app must not unlink each other's staging file.
    file_path = f"{_logo_temp_path(app_id)[:-len('.png')]}-{uuid.uuid4().hex}.png"
    try:
        _write_file(file_path, contents)
        return upload_app_logo(file_path, app_id)
    finally:
        try:
            os.unlink(file_path)
        except FileNotFoundError:
            pass


def _delete_replaced_logo(old_url: Optional[str], new_url: str) -> None:
    """Drop the previous GCS logo once the record points at the new one; same URL means it was overwritten."""
    if not old_url or old_url == new_url or not old_url.startswith('https://storage.googleapis.com/'):
        return
    try:
        delete_app_logo(old_url)
    except Exception as e:
        logger.warning('delete_replaced_logo failed: %s', type(e).__name__)


def _set_instructions_url_flag(external_integration: dict) -> None:
    if path := (external_integration.get('setup_instructions_file_path') or '').strip():
        external_integration['setup_instructions_file_path'] = path
        external_integration['is_instructions_url'] = path.startswith('http')


def _process_chat_tools_manifest(external_integration: dict, app_dict: dict) -> dict:
    """Fetch and process chat tools manifest, updating and returning app_dict.

    Fetches the manifest from chat_tools_manifest_url, resolves relative endpoints
    to absolute URLs using app_home_url, and stores chat_messages config.

    Args:
        external_integration: The external_integration dict from app data
        app_dict: The app dict to update with chat_tools and chat_messages config

    Returns:
        The updated app_dict
    """
    manifest_url = external_integration.get('chat_tools_manifest_url')
    if not manifest_url:
        return app_dict

    manifest_result = fetch_app_chat_tools_from_manifest(manifest_url)
    if not manifest_result:
        return app_dict

    _apply_manifest_tools(external_integration, manifest_result, app_dict)
    app_dict.setdefault('external_integration', {}).update(_manifest_message_settings(manifest_result))
    return app_dict


def _apply_manifest_tools(external_integration: dict, manifest_result: dict, updates: dict) -> None:
    tools = manifest_result.get('tools')
    if not tools:
        return
    base_url = (external_integration.get('app_home_url') or '').rstrip('/')
    if base_url:
        for tool in tools:
            endpoint = tool.get('endpoint', '')
            if endpoint.startswith('/') and not endpoint.startswith('//'):
                tool['endpoint'] = f"{base_url}{endpoint}"
    updates['chat_tools'] = tools


def _manifest_message_settings(manifest_result: dict) -> dict:
    messages = manifest_result.get('chat_messages') or {}
    return {
        'chat_messages_enabled': messages.get('enabled', False),
        'chat_messages_target': messages.get('target', 'app'),
        'chat_messages_notify': messages.get('notify', False),
    }


# ******************************************************
# ********************* APPS CRUD **********************
# ******************************************************


def _keep_server_address(app: dict, integration: dict) -> None:
    """A list read without its author's sign-in has no addresses. Saving that copy must not stop deliveries."""
    stored = app.get('external_integration') or {}
    if stored.get('webhook_url') and integration.get('triggers_on') and integration.get('webhook_url') == '':
        integration['webhook_url'] = stored['webhook_url']
        integration['chat_tools_manifest_url'] = integration.get('chat_tools_manifest_url') or stored.get(
            'chat_tools_manifest_url'
        )


def _author_name(user: dict) -> str:
    """The author stored on a new app. App requires a string; display_name and email can both be null."""
    email = user.get('email')
    return user.get('display_name') or (email.split('@')[0] if email else None) or 'Anonymous'


@router.post('/v1/apps', tags=['v1'], response_model=AppCreateResponse)
@max_part_size(APP_IMAGE_MAX_PART_SIZE)
def create_app(app_data: str = Form(...), file: UploadFile = File(...), uid=Depends(auth.get_current_user_uid)):
    data = parse_form_json(dict, app_data, 'app_data')
    requested_sources = _requested_sources(data)
    data['approved'] = False
    data['status'] = 'under-review'
    data['name'] = (data.get('name') or '').strip()
    data['id'] = str(ULID())
    data['uid'] = uid
    if not data.get('author') and not data.get('email'):
        user = get_user_from_uid(uid) or {}
        data['author'] = _author_name(user)
        data['email'] = user.get('email')
    if not data.get('is_paid'):
        data['is_paid'] = False
    else:
        if data['is_paid'] is True:
            if data.get('price') is None:
                raise HTTPException(status_code=422, detail='App price is required')
            if data.get('price') < 0.0:
                raise HTTPException(status_code=422, detail='Price cannot be a negative value')
            if data.get('payment_plan') is None:
                raise HTTPException(status_code=422, detail='Payment plan is required')

    if external_integration := data.get('external_integration'):
        if external_integration.get('triggers_on') is None and len(external_integration.get('actions', [])) == 0:
            raise HTTPException(status_code=422, detail='Triggers on or actions is required')
        # Trigger on
        if external_integration.get('triggers_on'):
            normalize_required_webhook_url(external_integration)
            _set_instructions_url_flag(external_integration)

        # Actions
        if actions := external_integration.get('actions'):
            for action in actions:
                if not action.get('action'):
                    raise HTTPException(status_code=422, detail='Action field is required for each action')
                if action.get('action') not in [action_type.value for action_type in ActionType]:
                    raise HTTPException(
                        status_code=422,
                        detail=f'Unsupported action type. Supported types: {", ".join([action_type.value for action_type in ActionType])}',
                    )
    data['image'] = _upload_logo(data['id'], file.file.read())
    data['created_at'] = datetime.now(timezone.utc)
    # Backward compatibility: Set app_home_url from first auth step if not provided
    if isinstance(data.get('external_integration'), dict):
        backfill_app_home_url_from_auth_steps(data['external_integration'])

    try:
        app = AppCreate.model_validate(data)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=e.errors(include_input=False))

    # Build app dict
    app_dict = app.model_dump(exclude_unset=True)
    app_dict['private'] = app.private

    # Fetch chat tools from manifest URL (only way to add chat tools)
    if external_integration := data.get('external_integration'):
        app_dict = _process_chat_tools_manifest(external_integration, app_dict)

    if is_persona(app_dict):
        app_dict.update(_new_persona_sources(app_dict, requested_sources))
        app_dict['safe_description'] = text_key(app_dict['description'])
    if app.capabilities == {'persona'} and not app_dict.get('external_integration'):
        add_persona_to_db(app_dict)
    else:
        add_app_to_db(app_dict)

    # payment link
    upsert_app_payment_link(app.id, app.is_paid, app.price, app.payment_plan, app.uid)

    return {'status': 'ok', 'app_id': app.id}


async def _claim_username(username: str, uid: str) -> None:
    try:
        await run_blocking(db_executor, claim_username, username, uid)
    except ValueError as error:
        if str(error) != 'username_taken':
            raise
        raise HTTPException(status_code=409, detail='Username is already taken') from error


@router.post('/v1/personas', tags=['v1'], response_model=PersonaMutationResponse)
@max_part_size(APP_IMAGE_MAX_PART_SIZE)
async def create_persona(
    persona_data: str = Form(...), file: UploadFile = File(...), uid=Depends(auth.get_current_user_uid)
):
    if generated_compute_configured():
        await run_blocking(db_executor, require_generated_compute, uid, 'persona_clone')
    data = parse_form_json(dict, persona_data, 'persona_data')
    requested_sources = _requested_sources(data)
    data['approved'] = False
    data['status'] = 'under-review'
    data['category'] = 'personality-emulation'
    data['name'] = (data.get('name') or '').strip()
    data['id'] = str(ULID())
    data['uid'] = uid
    data['capabilities'] = ['persona']
    user = await run_blocking(db_executor, get_user_from_uid, uid) or {}
    data['author'] = _author_name(user)
    data['email'] = user.get('email')

    if 'username' not in data or data['username'] == '' or data['username'] is None:
        data['username'] = data['name'].replace(' ', '').lower()
        data['username'] = await run_blocking(db_executor, increment_username, data['username'])
    await _claim_username(data['username'], uid)

    if 'connected_accounts' not in data or data['connected_accounts'] is None:
        data['connected_accounts'] = ['omi']
    sources = _new_persona_sources(data, requested_sources)
    data['persona_prompt'] = await generate_persona_prompt(uid, {**data, **sources})
    data['description'] = await run_blocking(
        llm_executor, generate_persona_desc, uid, data['name'], sources.get('private_sources')
    )
    if sources.get('private_sources') == 'public_only':
        sources['safe_description'] = text_key(data['description'])
    data['image'] = await run_blocking(storage_executor, _upload_logo, data['id'], await file.read())
    data['created_at'] = datetime.now(timezone.utc)

    try:
        app_create = AppCreate.model_validate(data)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=e.errors(include_input=False))

    await run_blocking(db_executor, add_persona_to_db, {**app_create.model_dump(exclude_unset=True), **sources})

    return {'status': 'ok', 'app_id': data['id'], 'username': data['username']}


@router.patch('/v1/personas/{persona_id}', tags=['v1'], response_model=PersonaMutationResponse)
@max_part_size(APP_IMAGE_MAX_PART_SIZE)
async def update_persona(
    persona_id: str,
    persona_data: str = Form(...),
    file: UploadFile = File(None),
    uid=Depends(auth.get_current_user_uid),
):
    asked_at = datetime.now(timezone.utc)
    data = parse_form_json(dict, persona_data, 'persona_data')
    # Released clients serialize an omitted field as null, not absent. For these two, null
    # must mean "not sent": `'omi' in data.get('connected_accounts', [])` raised TypeError on
    # null, and writing null over the stored handle both cleared it and made the response
    # model (username: str) fail with a 500 after the write.
    for field in ('username', 'connected_accounts'):
        if data.get(field) is None:
            data.pop(field, None)
    requested_sources = _requested_sources(data)
    await run_blocking(db_executor, _limit_source_choice, uid, requested_sources)

    persona = await run_blocking(db_executor, partial(get_available_app_by_id, persona_id, uid, fresh=True))
    if not persona:
        raise HTTPException(status_code=404, detail='Persona not found')
    if persona['uid'] != uid:
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')

    # AppUpdate needs the identity fields even when the caller omitted them.
    data['id'] = persona_id
    data['updated_at'] = datetime.now(timezone.utc)
    try:
        update_app = AppUpdate.model_validate(data)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=e.errors(include_input=False))
    # Every decision below reads the validated values, as they will be stored.
    update_dict = sent_app_fields(update_app.model_dump(exclude_unset=True))
    _keep_app_kind(persona, update_dict)

    # Partial update: released clients PATCH the whole persona, but a client that
    # sends only the fields it changed must not have the rest silently rewritten.
    # `username` claims the handle, and `name` drives an LLM description rewrite —
    # both are destructive to do on a field the caller never mentioned.
    # A changed name leaves the generated description out of date, unless the caller supplied its own.
    renames = bool(update_dict.get('name')) and update_dict['name'] != persona.get('name')
    # An app without the persona capability has no use for generated text.
    describe = runs_as_persona(persona) and renames and 'description' not in data
    connects_omi = (
        runs_as_persona(persona)
        and 'omi' in (update_dict.get('connected_accounts') or [])
        and 'omi' not in (persona.get('connected_accounts') or [])
    )
    if (describe or connects_omi) and generated_compute_configured():
        await run_blocking(db_executor, require_generated_compute, uid, 'persona_clone')

    # Image: upload first, and delete the old logo only after the record points at the new one.
    if file:
        update_dict['image'] = await run_blocking(storage_executor, _upload_logo, persona_id, await file.read())

    if update_dict.get('username') and update_dict['username'] != persona.get('username'):
        await _claim_username(update_dict['username'], uid)

    _prepare_owner_app_update(persona, update_dict)
    # What the owner allows may change while the models run: the write checks again.
    built_from = {**persona, **edit_sources(persona, update_dict, requested_sources)}
    choice = built_from.get('private_sources')
    generated: dict[str, str] = {}
    # The prompt first: it reads the conversations, and without them nothing is generated.
    if connects_omi:
        generated['persona_prompt'] = await generate_persona_prompt(uid, built_from)
    if describe:
        generated['description'] = await run_blocking(
            llm_executor, generate_persona_desc, uid, update_dict['name'], choice
        )

    saved = await run_blocking(
        db_executor,
        partial(
            _save_owner_edit,
            persona_id,
            uid,
            update_dict,
            requested=requested_sources,
            asked_at=asked_at,
            generated=generated,
            built_with=choice,
        ),
    )
    if saved is None:
        raise HTTPException(status_code=404, detail='Persona not found')
    _start_rebuild(saved, persona)
    if file:
        await run_blocking(storage_executor, _delete_replaced_logo, persona.get('image'), update_dict['image'])

    if persona['approved'] and (persona['private'] is None or persona['private'] is False):
        await run_blocking(db_executor, invalidate_approved_apps_cache)
        if persona.get('is_popular'):
            await run_blocking(db_executor, invalidate_popular_apps_cache)
    await run_blocking(db_executor, delete_app_cache_by_id, persona_id)
    username = update_dict.get('username', persona.get('username'))
    return {'status': 'ok', 'app_id': persona_id, 'username': username}


class PersonaSources(PydanticBaseModel):
    id: str
    name: str
    private: bool
    private_sources: Optional[PrivateSources] = None
    # Whether the owner chose this themselves. A public persona can still be asked about when not.
    answered: bool
    rebuilding: bool
    prompt_locked: bool = False
    prompt_locked_if_public: bool = False


class PersonaSourcesUpdate(PydanticBaseModel):
    private_sources: PrivateSources


def _persona_sources_view(persona: dict) -> PersonaSources:
    return PersonaSources(
        id=persona['id'],
        name=persona.get('name') or '',
        private=bool(persona.get('private')),
        private_sources=persona.get('private_sources'),
        answered=bool(persona.get('private_sources_answered_at')),
        rebuilding=bool(persona.get('persona_rebuild')),
        prompt_locked=prompt_locked(persona, persona.get('private_sources')),
        prompt_locked_if_public=prompt_locked(persona, persona.get('private_sources') or 'public_only'),
    )


@router.put('/v1/apps/{app_id}/persona-sources', tags=['v1'], response_model=PersonaSources)
def set_persona_sources(
    app_id: str,
    data: PersonaSourcesUpdate,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, 'apps:persona_sources')),
):
    """Store the owner's answer. It applies at once; any rebuild follows in the background."""
    asked_at = datetime.now(timezone.utc)
    persona = save_persona_edit(app_id, uid, {}, requested=data.private_sources, asked_at=asked_at)
    if persona is None:
        raise HTTPException(status_code=404, detail='Persona not found')
    delete_app_cache_by_id(app_id)
    if persona.get('approved') and not persona.get('private'):
        invalidate_approved_apps_cache()
    if persona.get('is_popular'):
        invalidate_popular_apps_cache()
    # This route is already limited, and answering again here is how an owner retries.
    _start_rebuild(persona, {})
    return _persona_sources_view(persona)


@router.post('/v1/user/persona', tags=['v1'], response_model=App)
async def get_or_create_user_persona(uid: str = Depends(auth.get_current_user_uid)):
    """Get or create a user persona.

    If the user already has a persona, return it.
    If not, create a new one with default values.
    """
    # Check if user already has a persona
    persona = await run_blocking(db_executor, get_user_persona_by_uid, uid)
    if persona:
        safe_persona = _safe_app_from_dict(persona)
        if safe_persona is not None:
            return safe_persona
        logger.warning('Existing persona for uid=%s is malformed; regenerating clean persona', uid)

    if generated_compute_configured():
        await run_blocking(db_executor, require_generated_compute, uid, 'persona_clone')
    # Create a new persona for the user
    user = await run_blocking(db_executor, get_user_from_uid, uid) or {}

    # Generate a unique ID for the persona
    persona_id = str(ULID())

    # Create persona data
    persona_data = {
        'id': persona_id,
        'name': user.get('display_name') or 'My Persona',
        'username': await run_blocking(
            db_executor, increment_username, (user.get('display_name') or 'MyPersona').replace(' ', '').lower()
        ),
        'description': f"This is {user.get('display_name') or 'my'} personal AI clone.",
        'image': '',  # Empty image as specified in the task
        'uid': uid,
        'author': _author_name(user),
        'email': user.get('email', ''),
        'approved': False,
        'status': 'under-review',
        'category': 'personality-emulation',
        'capabilities': ['persona'],
        'connected_accounts': ['omi'],
        'created_at': datetime.now(timezone.utc),
        'private': True,
    }

    # Generate persona prompt
    persona_data['persona_prompt'] = await generate_persona_prompt(uid, persona_data)

    try:
        persona_create = AppCreate.model_validate(persona_data)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=e.errors(include_input=False))

    # Save username
    await _claim_username(persona_data['username'], uid)

    # Add persona to database
    await run_blocking(db_executor, add_persona_to_db, persona_create.model_dump(exclude_unset=True))

    return persona_data


@router.patch('/v1/apps/{app_id}', tags=['v1'], response_model=AppMutationResponse)
@max_part_size(APP_IMAGE_MAX_PART_SIZE)
def update_app(
    app_id: str, app_data: str = Form(...), file: UploadFile = File(None), uid=Depends(auth.get_current_user_uid)
):
    asked_at = datetime.now(timezone.utc)
    data = parse_form_json(dict, app_data, 'app_data')
    requested_sources = _requested_sources(data)
    _limit_source_choice(uid, requested_sources)
    app = get_available_app_by_id(app_id, uid)
    if not app:
        raise HTTPException(status_code=404, detail='App not found')
    if app['uid'] != uid:
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')
    # Ownership was checked on the path id; a body `id` must not retarget the write to another app.
    data['id'] = app_id
    data['updated_at'] = datetime.now(timezone.utc)

    # Backfill app_home_url from auth steps; explicit null clears the integration, non-dicts fail validation.
    if isinstance(data.get('external_integration'), dict):
        strip_launch_credentials(app_id, data['external_integration'])
        backfill_app_home_url_from_auth_steps(data['external_integration'])
        _set_instructions_url_flag(data['external_integration'])
        _keep_server_address(app, data['external_integration'])

    for field in ('name', 'category', 'author', 'description', 'image', 'capabilities'):
        if field in data and data[field] is None:
            del data[field]

    try:
        update_app = AppUpdate.model_validate(data)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=e.errors(include_input=False))

    # Build update dict
    update_dict = update_app.firestore_patch()
    _keep_app_kind(app, update_dict)
    new_logo = _upload_logo(f'{app_id}-{uuid.uuid4().hex}', file.file.read()) if file else None
    if new_logo:
        update_dict['image'] = new_logo
    _prepare_owner_app_update(app, update_dict)

    # Fetch chat tools from manifest (only way to add/update chat tools)
    if 'external_integration' in update_dict and (external_integration := data.get('external_integration')):
        update_dict = _process_chat_tools_manifest(external_integration, update_dict)

    if update_dict.get('disabled') is False and app.get('disabled'):
        validate_app_endpoints_for_reenable(app, update_dict, app_id)
        clear_app_webhook_health(app_id)
        update_dict.setdefault('disabled_reason', '')
        update_dict.setdefault('disabled_error', '')
        update_dict.setdefault('disabled_at', '')
        update_dict.setdefault('disabled_failure_duration_hours', 0)

    _prepare_catalog_tool_review(app, update_dict)
    _unlist_private_popular(app, update_dict)
    if is_persona(app):
        saved = _save_owner_edit(app_id, uid, update_dict, requested=requested_sources, asked_at=asked_at)
        if saved is None:
            raise HTTPException(status_code=404, detail='App not found')
        _start_rebuild(saved, app)
        if app.get('is_popular'):
            invalidate_popular_apps_cache()
    else:
        update_app_in_db(update_dict)
    if new_logo and is_persona(app):
        _delete_replaced_logo(app.get('image'), new_logo)
    try:
        upsert_app_payment_link(
            app_id,
            data.get('is_paid', False),
            data.get('price'),
            data.get('payment_plan'),
            uid,
            previous_price=app.get("price", 0),
        )
    finally:
        _invalidate_catalog_update(app, update_dict)

    return {'status': 'ok'}


@router.post('/v1/apps/{app_id}/refresh-manifest', tags=['v1'], response_model=AppManifestRefreshResponse)
def refresh_app_manifest(app_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """
    Refresh chat tools manifest for an app.

    Forces a fresh fetch of the manifest from the external URL, bypassing cache.
    Only the app owner can refresh their app's manifest.
    """
    app = get_available_app_by_id(app_id, uid)
    if not app:
        raise HTTPException(status_code=404, detail='App not found')
    if app['uid'] != uid:
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')

    external_integration = app.get('external_integration')
    if not external_integration:
        raise HTTPException(status_code=400, detail='App does not have external integration')

    manifest_url = external_integration.get('chat_tools_manifest_url')
    if not manifest_url:
        raise HTTPException(status_code=400, detail='App does not have a chat tools manifest URL')

    manifest_result = fetch_app_chat_tools_from_manifest(manifest_url, force_refresh=True)
    if not manifest_result:
        raise HTTPException(status_code=502, detail='Failed to fetch manifest from external URL')

    update_dict = {'id': app_id, 'updated_at': datetime.now(timezone.utc)}
    _apply_manifest_tools(external_integration, manifest_result, update_dict)
    for key, value in _manifest_message_settings(manifest_result).items():
        update_dict[f'external_integration.{key}'] = value

    _prepare_catalog_tool_review(app, update_dict)
    update_app_in_db(update_dict)
    _invalidate_catalog_update(app, update_dict)

    return {'status': 'ok', 'tools_count': len(update_dict.get('chat_tools', []))}


@router.get('/v1/apps/{app_id}', tags=['v1'], response_model=App)
def get_app_details(
    app_id: str,
    uid: str = Depends(auth.get_current_user_uid),
    http_request: Request = None,  # pyright: ignore[reportArgumentType]  # FastAPI injects Request; direct callers omit it
    response: Response = None,  # pyright: ignore[reportArgumentType]  # injected by FastAPI
):
    app = app_for_viewer(get_available_app_by_id_with_reviews(app_id, uid), uid)
    if not app:
        raise HTTPException(status_code=404, detail='App not found')

    if response is not None and app.enabled:
        access = requested_access(app.model_dump(mode='json'))
        grant = app_state.get_app_grants(uid, [app_id]).get(app_id)
        if grant is None or access - grant:
            response.headers['X-App-Access-Review'] = json.dumps(sorted(access))

    # is user paid
    app.is_user_paid = get_is_user_paid_app(app.id, uid)

    # payment link. A Google Play build never gets one: its Stripe link would be an outside digital purchase.
    # The app change that shows such a paid app as unavailable ships in the companion app PR.
    if app.payment_link and http_request and play_billing_config.hide_payment_links(http_request.headers, uid):
        app.payment_link = None
    elif app.payment_link:
        app.payment_link = f'{app.payment_link}?client_reference_id=uid_{uid}'

    # Generate thumbnail URLs if thumbnails exist
    if app.thumbnails:
        app.thumbnail_urls = [get_app_thumbnail_url(thumbnail_id) for thumbnail_id in app.thumbnails]

    try:
        return authorize_app_setup(app, uid)
    except ValueError:
        raise HTTPException(
            status_code=503, detail='This app connection is not configured correctly. Please try later.'
        )


@router.get('/v1/apps/{app_id}/backup-audio/{conversation_id}', include_in_schema=False)
@router.head('/v1/apps/{app_id}/backup-audio/{conversation_id}', include_in_schema=False)
def get_plugin_backup_audio(app_id: str, conversation_id: str, request: Request):
    """Internal, conversation-scoped plugin read."""
    return backup_audio_manifest(
        app_id, conversation_id, _plugin_bearer(request), include_audio=request.method == 'GET'
    )


def _plugin_bearer(request: Request) -> str:
    try:
        return single_header(request, 'Authorization') or ''
    except ValueError:
        raise HTTPException(status_code=401, detail='Expected one plugin credential') from None


@router.post('/v1/apps/{app_id}/zapier-connection', include_in_schema=False)
def issue_zapier_connection(app_id: str, request: Request):
    """Exchange a one-use launch grant for a Zapier connection credential."""
    try:
        transport = plugin_transport(app_id)
    except ValueError:
        transport = None
    if transport is None:
        raise HTTPException(status_code=503, detail='Zapier transport is unavailable')
    if ZAPIER_CONNECTION not in transport.capabilities:
        raise HTTPException(status_code=403, detail='App cannot issue Zapier credentials')

    scheme, _, setup_token = _plugin_bearer(request).partition(' ')
    if scheme.lower() != 'bearer' or not setup_token:
        raise HTTPException(status_code=401, detail='Zapier setup credential is required')
    try:
        claims = transport.decode(setup_token, 'setup')
        uid = claims['sub']
        auth.enforce_account_deletion_http_access(uid)
        app_data = get_available_app_by_id(app_id, uid)
        integration = (app_data or {}).get('external_integration') or {}
        urls = [
            integration.get('app_home_url'),
            *(step.get('url') for step in integration.get('auth_steps') or [] if isinstance(step, dict)),
        ]
        if not transport.grant_matches(claims, urls):
            raise ValueError('Grant does not match the app setup URL')
    except (ValueError, jwt.PyJWTError):
        raise HTTPException(status_code=401, detail='Invalid or expired Zapier setup credential') from None

    ttl = nonce_ttl(claims)
    if ttl <= 0:
        raise HTTPException(status_code=401, detail='Zapier setup credential expired')
    try:
        consumed = claim_key(request_deadline_redis_client(), nonce_key(claims), ttl)
    except RedisError:
        raise HTTPException(status_code=503, detail='Zapier exchange is unavailable') from None
    if not consumed:
        raise HTTPException(status_code=401, detail='Zapier setup credential was already used')
    return JSONResponse({'token': opaque_connection_token(uid)}, headers={'Cache-Control': 'no-store'})


@router.post('/v1/apps/review', tags=['v1'], response_model=AppMutationResponse)
def review_app(app_id: str, data: ReviewAppRequest, uid: str = Depends(auth.get_current_user_uid)):
    app = get_available_app_by_id(app_id, uid, fresh=True)
    app = _safe_app_from_dict(app)
    if not app:
        raise HTTPException(status_code=404, detail='App not found')

    if app.uid == uid:
        raise HTTPException(status_code=403, detail='You are not authorized to review your own app')

    if app.private and app.uid != uid:
        raise HTTPException(status_code=403, detail='You are not authorized to review this app')

    old_review = get_specific_user_review(app_id, uid) or {}
    review_data = {
        'score': data.score,
        'review': data.review or '',
        'username': data.username or '',
        'response': old_review.get('response', ''),
        'rated_at': datetime.now(timezone.utc).isoformat(),
        'uid': uid,
    }
    if old_review.get('responded_at'):
        review_data['responded_at'] = old_review['responded_at']
    set_app_review(app_id, uid, review_data)

    # Send notification to app owner
    if review_body := data.review or '':
        send_new_app_review_notification(
            app_owner_uid=app.uid,
            reviewer_uid=uid,
            app_id=app_id,
            app_name=app.name,
            review_body=review_body,
        )

    return {'status': 'ok'}


@router.patch('/v1/apps/{app_id}/review', tags=['v1'], response_model=AppMutationResponse)
def update_app_review(app_id: str, data: ReviewAppRequest, uid: str = Depends(auth.get_current_user_uid)):
    app = get_available_app_by_id(app_id, uid, fresh=True)
    app = _safe_app_from_dict(app)
    if not app:
        raise HTTPException(status_code=404, detail='App not found')

    if app.uid == uid:
        raise HTTPException(status_code=403, detail='You are not authorized to review your own app')

    if app.private and app.uid != uid:
        raise HTTPException(status_code=403, detail='You are not authorized to review this app')
    old_review = get_specific_user_review(app_id, uid)
    if not old_review:
        raise HTTPException(status_code=404, detail='Review not found')
    review_data = {
        'score': data.score,
        'review': data.review or '',
        'updated_at': datetime.now(timezone.utc).isoformat(),
        'rated_at': old_review['rated_at'],
        'username': data.username if data.username is not None else old_review.get('username', ''),
        'response': old_review.get('response', ''),
        'uid': uid,
    }
    if old_review.get('responded_at'):
        review_data['responded_at'] = old_review['responded_at']
    set_app_review(app_id, uid, review_data)

    # Send notification to app owner
    if review_body := data.review or '':
        send_new_app_review_notification(
            app_owner_uid=app.uid,
            reviewer_uid=uid,
            app_id=app_id,
            app_name=app.name,
            review_body=review_body,
        )

    return {'status': 'ok'}


@router.patch('/v1/apps/{app_id}/review/reply', tags=['v1'], response_model=AppMutationResponse)
def reply_to_review(app_id: str, data: ReplyToReviewRequest, uid: str = Depends(auth.get_current_user_uid)):
    app = get_available_app_by_id(app_id, uid)
    app = _safe_app_from_dict(app)
    if not app:
        raise HTTPException(status_code=404, detail='App not found')

    if app.uid != uid:
        raise HTTPException(status_code=403, detail='You are not authorized to reply to this app review')

    if not data.reviewer_uid:
        raise HTTPException(status_code=422, detail='Reviewer UID is required')

    if not data.response.strip():
        raise HTTPException(status_code=422, detail='Response is required')

    review = get_specific_user_review(app_id, data.reviewer_uid)
    if not review:
        raise HTTPException(status_code=404, detail='Review not found')

    review['response'] = data.response
    review['responded_at'] = datetime.now(timezone.utc).isoformat()
    set_app_review(app_id, data.reviewer_uid, review)

    # Send notification to reviewer
    send_app_review_reply_notification(
        data.reviewer_uid,
        app.uid,
        data.response,
        app_id,
        app.name,
    )

    return {'status': 'ok'}


@router.patch('/v1/apps/{app_id}/change-visibility', tags=['v1'], response_model=AppMutationResponse)
def change_app_visibility(
    app_id: str,
    private: bool,
    uid: str = Depends(auth.get_current_user_uid),
    private_sources: Optional[PrivateSources] = None,
):
    asked_at = datetime.now(timezone.utc)
    app_data = get_available_app_by_id(app_id, uid)
    app = _safe_app_from_dict(app_data)
    if not app:
        raise HTTPException(status_code=404, detail='App not found')
    if app.uid != uid:
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')
    if app_data and is_persona(app_data) and not private:
        auth.check_rate_limit_inline(uid, 'apps:persona_sources')  # publishing can start a rebuild
        review = _PUBLICATION_REVIEW if has_mcp_integration(app_data) and app.private else None
        edit = {**(review or {}), 'private': False}
        persona = save_persona_edit(app_id, uid, edit, requested=private_sources, asked_at=asked_at)
        if persona is None:
            raise HTTPException(status_code=404, detail='App not found')
        _start_rebuild(persona, app_data)
    elif app_data and has_mcp_integration(app_data) and app.private and not private:
        # Older registrations marked private connections approved. Submit those
        # connections for review in the same write that changes their visibility.
        update_app_in_db({'id': app_id, 'private': False, **_PUBLICATION_REVIEW})
    elif private and app.is_popular is True:
        update_app_in_db({'id': app_id, 'private': True, 'is_popular': False})
    else:
        update_app_visibility_in_db(app_id, private)
    # Toggling visibility of an approved app changes whether it appears in the public marketplace
    # list, so invalidate that cache too (mirrors approve/reject/delete). Otherwise a newly public
    # app does not show, and a newly private one keeps showing, until the list cache TTL expires
    # (issue #3783).
    if app.approved or (app_data and app_data.get('has_draft')):
        invalidate_approved_apps_cache()
    if app.is_popular is True:
        invalidate_popular_apps_cache()
    delete_app_cache_by_id(app_id)
    return {'status': 'ok'}


_MAX_GENERATION_NAME_CHARS = 512
_MAX_GENERATION_TEXT_CHARS = 16_000


@router.post('/v1/app/generate-description', tags=['v1'], response_model=AppDescriptionGenerationResponse)
def generate_description_endpoint(
    data: GenerateDescriptionRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "apps:generate_description")),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
):
    # User-initiated LLM generation — same free-tier gate as chat (402 past cap).
    require_generated_compute(uid, 'app_integration')
    enforce_chat_quota(uid, platform=x_app_platform)
    if data.name == '':
        raise HTTPException(status_code=422, detail='App Name is required')
    if data.description == '':
        raise HTTPException(status_code=422, detail='App Description is required')
    if len(data.name) > _MAX_GENERATION_NAME_CHARS or len(data.description) > _MAX_GENERATION_TEXT_CHARS:
        raise HTTPException(status_code=422, detail='App name or description is too long')
    with track_usage(uid, Features.APP_GENERATOR):
        desc = generate_description(data.name, data.description)
    return {
        'description': desc,
    }


@router.post('/v1/app/generate-description-emoji', tags=['v1'], response_model=AppDescriptionEmojiGenerationResponse)
def generate_description_and_emoji_endpoint(
    data: GenerateDescriptionEmojiRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "apps:generate_description_emoji")),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
):
    """
    Generate an app description and representative emoji.
    Used by the quick template creator feature.
    """
    require_generated_compute(uid, 'app_integration')
    # User-initiated LLM generation — same free-tier gate as chat (402 past cap).
    enforce_chat_quota(uid, platform=x_app_platform)
    if not data.name:
        raise HTTPException(status_code=422, detail='App Name is required')
    if not data.prompt:
        raise HTTPException(status_code=422, detail='App Prompt is required')

    if len(data.name) > _MAX_GENERATION_NAME_CHARS or len(data.prompt) > _MAX_GENERATION_TEXT_CHARS:
        raise HTTPException(status_code=422, detail='App name or prompt is too long')
    with track_usage(uid, Features.APP_GENERATOR):
        result = generate_description_and_emoji(data.name, data.prompt)
    return result


# ******************************************************
# ****************** AI APP GENERATOR ******************
# ******************************************************


@router.get('/v1/app/generate-prompts', tags=['v1'], response_model=AppPromptsGenerationResponse)
async def generate_sample_prompts_endpoint(
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "apps:generate_prompts")),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
):
    """
    Generate sample app prompts for the AI app generator.
    Uses a fast model to generate creative suggestions.
    """
    if generated_compute_configured():
        await run_blocking(db_executor, require_generated_compute, uid, 'app_integration')
    from utils.llm.clients import get_llm
    import json

    # User-initiated LLM generation — same free-tier gate as chat (402 past cap).
    await run_blocking(db_executor, enforce_chat_quota, uid, platform=x_app_platform)

    system_prompt = """Generate 5 creative and diverse ideas for apps that are either:
1. Conversation summary based apps - analyze user's recorded conversations and extract/organize information
2. Chat assistant based apps - AI personas or assistants users can chat with

Generate exactly 3 conversation-based and 2 chat-based app ideas.

Examples:
- Conversation based: "Mind map generator from my conversations", "Jokes and funny moments extractor", "Meeting action items tracker"
- Chat based: "Elon Musk personality clone", "Strict accountability mentor", "Socratic philosophy tutor"

Return ONLY a JSON array of 5 strings, each being a short app description (max 50 characters).
Format: ["idea 1", "idea 2", "idea 3", "idea 4", "idea 5"]

First 3 should be conversation-based, last 2 should be chat-based.
Be creative, fun, and varied. No generic ideas."""

    try:
        with track_usage(uid, Features.APP_GENERATOR):
            response = await get_llm('app_integration').ainvoke(
                [
                    SystemMessage(content=system_prompt),
                    HumanMessage(content="Generate 5 creative app ideas now"),
                ]
            )

        content = response.content.strip()

        # Parse JSON from response
        if content.startswith("```"):
            lines = content.split("\n")
            content = "\n".join(lines[1:-1] if lines[-1] == "```" else lines[1:])

        prompts = json.loads(content)

        return app_generation_prompts_from_llm_payload(prompts)
    except Exception as e:
        logger.error(f"Error generating prompts: {e}")
        return app_generation_prompts_response()


@router.post('/v1/app/generate', tags=['v1'], response_model=AppGenerationResponse)
async def generate_app_endpoint(
    data: GenerateAppRequest,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "apps:generate")),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
):
    """
    Generate an app configuration from a natural language prompt.
    This is an experimental feature that uses AI to create app configurations.
    """
    if generated_compute_configured():
        await run_blocking(db_executor, require_generated_compute, uid, 'app_generator')
    from utils.llm.app_generator import generate_app_from_prompt

    # User-initiated LLM generation — same free-tier gate as chat (402 past cap).
    await run_blocking(db_executor, enforce_chat_quota, uid, platform=x_app_platform)

    prompt = data.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=422, detail='Prompt is required')

    if len(prompt) < 10:
        raise HTTPException(status_code=422, detail='Prompt is too short. Please provide more details.')

    if len(prompt) > 2000:
        raise HTTPException(status_code=422, detail='Prompt is too long. Please keep it under 2000 characters.')

    try:
        # Generate app configuration using LLM
        with track_usage(uid, Features.APP_GENERATOR):
            generated_app = await generate_app_from_prompt(prompt)

        return {
            'status': 'ok',
            'app': {
                'name': generated_app.name,
                'description': generated_app.description,
                'category': generated_app.category,
                'capabilities': generated_app.capabilities,
                'chat_prompt': generated_app.chat_prompt,
                'memory_prompt': generated_app.memory_prompt,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error generating app: {e}")
        raise HTTPException(status_code=500, detail='Failed to generate app')


@router.post('/v1/app/generate-icon', tags=['v1'], response_model=AppIconGenerationResponse)
async def generate_app_icon_endpoint(
    data: GenerateAppIconRequest,
    uid: str = Depends(auth.get_current_user_uid),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
):
    """
    Generate an app icon using AI (DALL-E).
    Returns the icon as a base64 encoded PNG image.
    """
    if generated_compute_configured():
        await run_blocking(db_executor, require_generated_compute, uid, 'app_generator', allow_byok=False)
    # User-initiated LLM generation — same free-tier gate as chat (402 past cap).
    await run_blocking(db_executor, enforce_chat_quota, uid, platform=x_app_platform)

    app_name = data.name.strip()
    app_description = data.description.strip()
    category = data.category.strip()

    if not app_name:
        raise HTTPException(status_code=422, detail='App name is required')

    if not app_description:
        raise HTTPException(status_code=422, detail='App description is required')

    # The provider retired the only image model in the gateway rate card.
    if not default_off('APP_ICON_GENERATION_ENABLED'):
        raise HTTPException(
            status_code=424,
            detail={'code': 'icon_generation_disabled', 'retryable': False},
        )

    from utils.llm.app_generator import generate_app_icon
    from utils.llm.gateway_client import ImageGatewayError
    import base64

    try:
        with track_usage(uid, Features.APP_GENERATOR):
            icon_bytes = await generate_app_icon(app_name, app_description, category)

        # Return as base64
        icon_base64 = base64.b64encode(icon_bytes).decode('utf-8')

        return {'status': 'ok', 'icon_base64': icon_base64, 'mime_type': 'image/png'}
    except HTTPException:
        raise
    except ImageGatewayError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail, headers=exc.headers) from exc
    except Exception as e:
        gateway_status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else None
        logger.error('Error generating icon: %s gateway_http_status=%s', type(e).__name__, gateway_status)
        raise HTTPException(status_code=500, detail='Failed to generate icon')


# ******************************************************
# ********************** SOCIAL ************************
# ******************************************************


@router.get('/v1/personas/twitter/profile', tags=['v1'], response_model=TwitterProfileResponse)
async def get_twitter_profile_data(handle: str, uid: str = Depends(auth.get_current_user_uid)):
    if handle.startswith('@'):
        handle = handle[1:]
    profile = await get_twitter_profile(handle)

    # Convert TwitterProfile to dict for response
    res = {
        "name": profile.name,
        "profile": profile.profile,
        "rest_id": profile.rest_id,
        "avatar": profile.avatar,
        "desc": profile.desc,
        "friends": profile.friends,
        "sub_count": profile.sub_count,
        "id": profile.id,
        "status": profile.status,
    }

    # By user persona first
    persona = await run_blocking(db_executor, get_user_persona_by_uid, uid)

    # Get matching persona if exists
    if not persona:
        candidate = await run_blocking(db_executor, get_persona_by_twitter_handle_db, handle)
        if candidate and not (candidate.get('private') and candidate.get('uid') != uid):
            if not await run_blocking(db_executor, is_app_creator_deletion_blocked, candidate):
                persona = candidate

    if persona:
        res['persona_id'] = persona['id']
        res['persona_username'] = persona['username']

    return res


@router.get('/v1/personas/twitter/verify-ownership', tags=['v1'], response_model=TwitterOwnershipVerificationResponse)
async def verify_twitter_ownership_tweet(
    username: str, handle: str, uid: str = Depends(auth.get_current_user_uid), persona_id: str | None = None
):
    # Get user info to check auth provider
    user = await run_blocking(db_executor, get_user_from_uid, uid)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Get provider info from Firebase
    user_info = auth.get_user(uid)
    provider_data = [p.provider_id for p in user_info.provider_data]

    uses_existing_persona = 'google.com' in provider_data or 'apple.com' in provider_data
    if uses_existing_persona and persona_id:
        if '/' in persona_id:
            raise HTTPException(status_code=404, detail='Persona not found')
        existing = await run_blocking(db_executor, get_persona_by_id_db, persona_id)
        if not existing or await run_blocking(db_executor, is_app_creator_deletion_blocked, existing):
            raise HTTPException(status_code=404, detail='Persona not found')
        if existing.get('uid') != uid:
            raise HTTPException(status_code=403, detail='You are not authorized to perform this action')

    # Verify handle
    if handle.startswith('@'):
        handle = handle[1:]
    if username.startswith('@'):
        username = username[1:]
    res = await verify_latest_tweet(username, handle)
    if res['verified']:
        if not uses_existing_persona:
            try:
                persona = await upsert_persona_from_twitter_profile(username, handle, uid)
            except ValueError as error:
                if str(error) != 'username_taken':
                    raise
                raise HTTPException(status_code=409, detail='Username is already taken') from error
            if persona is None:
                raise HTTPException(status_code=404, detail='Persona not found')
            res['persona_id'] = persona['id']
        elif persona_id:
            if not await add_twitter_to_persona(handle, persona_id, uid):
                raise HTTPException(status_code=404, detail='Persona not found')
            res['persona_id'] = persona_id

    return res


@router.get('/v1/personas/twitter/initial-message', tags=['v1'], response_model=TwitterInitialMessageResponse)
def get_twitter_initial_message(
    username: str,
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid, "apps:twitter_initial_message")),
):
    require_generated_compute(uid, 'persona_clone')
    persona = get_persona_for_viewer(username, uid)
    if persona:
        with track_usage(uid, Features.PERSONA):
            message = generate_persona_intro_message(persona['persona_prompt'], persona['name'])
        return {'message': message}
    return {'message': ''}


@router.post('/v1/apps/migrate-owner', tags=['v1'], response_model=AppMigrationResponse)
async def migrate_app_owner(
    old_id,
    source_token: Optional[str] = Body(default=None, embed=True),
    uid: str = Depends(auth.get_current_user_uid),
):
    # The client captures this token while it still owns the anonymous Firebase
    # session, then calls this route after signing into the destination account.
    # A providerless UserRecord is not affirmative proof of anonymity (for example,
    # custom-token accounts can be providerless), so a bare ``old_id`` never grants
    # access.  The source token must be a currently valid Firebase credential for
    # that exact uid and attest to the anonymous sign-in provider.
    if old_id == uid:
        raise HTTPException(status_code=400, detail='Source identity must differ from the authenticated identity')
    if not source_token:
        raise HTTPException(status_code=403, detail='Source identity is not eligible for migration')

    try:
        source_claims = await run_blocking(
            critical_executor, auth.auth.verify_id_token, source_token, check_revoked=True
        )
        source_user = await run_blocking(critical_executor, auth.get_user, old_id)
    except Exception:
        # Invalid/revoked tokens, missing/deleted users, and Admin lookup failures
        # are deliberately indistinguishable to callers. Neither may mutate state.
        raise HTTPException(status_code=403, detail='Source identity is not eligible for migration')

    source_uid = source_claims.get('uid')
    firebase_claims = source_claims.get('firebase')
    source_provider = firebase_claims.get('sign_in_provider') if isinstance(firebase_claims, dict) else None
    if source_uid != old_id or source_provider != 'anonymous' or source_user.disabled or source_user.provider_data:
        raise HTTPException(status_code=403, detail='Source identity is not eligible for migration')

    try:
        await run_blocking(db_executor, auth.enforce_account_deletion_http_access, old_id)
    except HTTPException:
        raise HTTPException(status_code=403, detail='Source identity is not eligible for migration')

    await run_blocking(db_executor, migrate_app_owner_id_db, uid, old_id)

    # Tracked background tasks (not bare asyncio.create_task): keeps a live reference
    # and logs a failed migration instead of silently dropping it.
    start_background_task(run_blocking(db_executor, migrate_memories, old_id, uid), name=f"migrate_memories:{uid}")
    start_background_task(update_omi_persona_connected_accounts(uid), name=f"migrate_persona_accounts:{uid}")

    return {"status": "ok", "message": "Migration started"}


async def update_omi_persona_connected_accounts(uid: str):
    if generated_compute_configured() and not await run_blocking(
        db_executor, generated_compute_allowed, uid, 'persona_clone'
    ):
        return
    try:
        personas = await run_blocking(db_executor, get_omi_persona_apps_by_uid_db, uid)

        for persona in personas:
            connected_accounts = persona.get('connected_accounts') or []
            if 'omi' in connected_accounts or not runs_as_persona(persona):
                continue
            try:
                # Connecting Omi to a persona that is already public adds new content to it, so without an
                # answer it gets public content only.
                accounts = {'connected_accounts': [*connected_accounts, 'omi']}
                built_from = {**persona, **accounts, **edit_sources(persona, accounts)}
                choice = built_from.get('private_sources')
                generated = {
                    'persona_prompt': await generate_persona_prompt(uid, built_from),
                    'description': await run_blocking(
                        llm_executor, generate_persona_desc, uid, persona['name'], choice
                    ),
                }
                saved = await run_blocking(
                    db_executor,
                    partial(
                        save_persona_edit,
                        persona['id'],
                        uid,
                        {'updated_at': datetime.now(timezone.utc)},
                        generated=generated,
                        built_with=choice,
                        connect='omi',
                    ),
                )
                if saved is not None:
                    _start_rebuild(saved, persona)
                await run_blocking(db_executor, delete_app_cache_by_id, persona['id'])
            except Exception as e:
                # One bad persona must not stop the rest of the migration.
                logger.error(f"Error updating persona connected accounts for {persona.get('id')}: {type(e).__name__}")
    except Exception as e:
        logger.error(f"Error updating persona connected accounts: {e}")


# ******************************************************
# ******************* MCP SERVERS **********************
# ******************************************************


_MCP_UNAVAILABLE = 'MCP server is temporarily unavailable. Please try again shortly.'


class McpServerRequest(PydanticBaseModel):
    name: str
    mcp_server_url: str
    description: Optional[str] = None


def _serialize_chat_tools_for_firestore(tools) -> list:
    """Serialize ChatTool objects for Firestore, converting parameters dict to JSON string.

    Firestore has nesting depth limits that MCP tool schemas can exceed,
    so we store the parameters field as a JSON string.
    """
    result = []
    for t in tools:
        d = t.model_dump()
        if d.get('parameters') is not None:
            d['parameters'] = json.dumps(d['parameters'])
        result.append(d)
    return result


@router.post('/v1/apps/mcp', tags=['v1'], response_model=McpAddServerResponse)
async def add_mcp_server(data: McpServerRequest, uid: str = Depends(auth.get_current_user_uid)):
    """Add a remote MCP server as a private app with chat tools.

    1. Extracts domain from URL and fetches logo via Brandfetch / logo.dev
    2. Checks for OAuth metadata at /.well-known/oauth-authorization-server
    3. If OAuth required: registers client, returns auth URL for the user
    4. If no OAuth: discovers tools directly, creates app immediately
    """
    server_url = data.mcp_server_url.strip().rstrip('/')
    app_name = data.name.strip()
    app_description = data.description.strip() if data.description else f"MCP server tools from {app_name}"

    if not app_name:
        raise HTTPException(status_code=422, detail='App name is required')
    if not server_url:
        raise HTTPException(status_code=422, detail='MCP server URL is required')

    # Extract domain for logo
    parsed = urlparse(server_url)
    domain = parsed.netloc
    logo_url = await fetch_brandfetch_logo(domain) or ''

    app_id = str(ULID())
    user = await run_blocking(db_executor, get_user_from_uid, uid) or {}

    # Check for OAuth metadata
    try:
        oauth_meta = await discover_oauth_metadata(server_url, uid=uid)
    except (DeliveryBlocked, DeliveryCheckUnavailable):
        raise HTTPException(status_code=503, detail=_MCP_UNAVAILABLE) from None

    if oauth_meta and oauth_meta.get('authorization_endpoint'):
        # OAuth required — register client and return auth URL
        base_url = os.getenv('BASE_API_URL', '').rstrip('/')
        if not base_url:
            raise HTTPException(status_code=500, detail='BASE_API_URL not configured')

        redirect_uri = f"{base_url}/v1/apps/mcp/callback"

        client_info = {}
        if oauth_meta.get('registration_endpoint'):
            try:
                client_info = await register_oauth_client(
                    oauth_meta['registration_endpoint'],
                    redirect_uri,
                    scopes=oauth_meta.get('scopes_supported'),
                    uid=uid,
                )
            except (DeliveryBlocked, DeliveryCheckUnavailable):
                raise HTTPException(status_code=503, detail=_MCP_UNAVAILABLE) from None
            except HTTPException:
                raise
            except Exception as e:
                logger.error(f"OAuth client registration failed: {e}")
                raise HTTPException(status_code=502, detail='OAuth client registration failed')
        else:
            raise HTTPException(
                status_code=422,
                detail='MCP server requires OAuth but does not support dynamic client registration',
            )

        # Single-use server-side state: the callback trusts only a state this server issued,
        # so a caller cannot forge one that binds the connection to another account.
        try:
            state = await run_blocking(db_executor, create_mcp_oauth_state, app_id, uid)
        except Exception as e:
            logger.error(f'[MCP OAuth] Failed to store state in Redis: {e}')
            raise HTTPException(status_code=500, detail='Failed to initialize OAuth flow')

        # Generate PKCE pair (required by MCP OAuth 2.1 spec)
        code_verifier, code_challenge = generate_pkce_pair()

        auth_url = build_authorization_url(
            oauth_meta['authorization_endpoint'],
            client_info['client_id'],
            redirect_uri,
            state,
            scopes=oauth_meta.get('scopes_supported'),
            code_challenge=code_challenge,
        )
        logger.info(f"[MCP OAuth] client_id={client_info['client_id']}, redirect_uri={redirect_uri}")

        # Create app in pending state (no tools yet)
        app_dict = {
            'id': app_id,
            'name': app_name,
            'description': app_description,
            'image': logo_url,
            'uid': uid,
            'author': _author_name(user),
            'email': user.get('email', ''),
            'private': True,
            'approved': False,
            'status': 'pending_mcp_auth',
            'category': 'utilities-and-tools',
            'capabilities': ['chat'],
            'created_at': datetime.now(timezone.utc),
            'external_integration': {
                'mcp_server_url': server_url,
                'mcp_oauth_tokens': {
                    'client_id': client_info['client_id'],
                    'client_secret': client_info.get('client_secret'),
                    'token_endpoint': oauth_meta['token_endpoint'],
                    'redirect_uri': redirect_uri,
                    'code_verifier': code_verifier,
                },
            },
            'chat_tools': [],
        }
        await run_blocking(db_executor, add_app_to_db, app_dict)

        return {
            'app_id': app_id,
            'requires_oauth': True,
            'auth_url': auth_url,
        }

    else:
        # No OAuth — discover tools directly
        try:
            tools = await discover_mcp_tools(server_url, uid=uid)
        except (DeliveryBlocked, DeliveryCheckUnavailable):
            raise HTTPException(status_code=503, detail=_MCP_UNAVAILABLE) from None
        except McpAuthenticationRequired as e:
            raise HTTPException(status_code=422, detail='MCP server requires authentication') from e
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Failed to discover MCP tools: {e}")
            raise HTTPException(status_code=502, detail='Failed to discover MCP tools')

        if not tools:
            raise HTTPException(status_code=422, detail='No tools found on the MCP server')

        # Use the resolved URL from discovery (may differ from user input if /http or /sse was needed)
        resolved_url = tools[0].endpoint if tools else server_url

        app_dict = {
            'id': app_id,
            'name': app_name,
            'description': app_description,
            'image': logo_url,
            'uid': uid,
            'author': _author_name(user),
            'email': user.get('email', ''),
            'private': True,
            'approved': False,
            'status': 'approved',
            'category': 'utilities-and-tools',
            'capabilities': ['chat'],
            'created_at': datetime.now(timezone.utc),
            'external_integration': {
                'mcp_server_url': resolved_url,
            },
            'chat_tools': _serialize_chat_tools_for_firestore(tools),
        }
        await run_blocking(db_executor, add_app_to_db, app_dict)

        return {
            'app_id': app_id,
            'requires_oauth': False,
            'tools_count': len(tools),
            'tool_names': [t.name for t in tools],
        }


@router.get(
    '/v1/apps/mcp/callback', tags=['v1'], response_class=HTMLResponse
)  # response_model omitted: OAuth callback returns HTML
async def mcp_oauth_callback(code: str, state: str):
    """OAuth callback for MCP server authorization.

    Exchanges the authorization code for tokens, discovers tools, updates the app.
    Returns an HTML success/failure page.
    """
    subject = await run_blocking(db_executor, consume_mcp_oauth_state, state)
    if not subject:
        return HTMLResponse('<html><body><h1>Invalid or expired state parameter</h1></body></html>', status_code=400)
    app_id, uid = subject

    app_data = await run_blocking(db_executor, get_app_by_id_db, app_id)
    if not app_data or await run_blocking(db_executor, is_app_creator_deletion_blocked, app_data):
        return HTMLResponse('<html><body><h1>App not found</h1></body></html>', status_code=404)
    if app_data.get('uid') != uid:
        return HTMLResponse('<html><body><h1>OAuth state does not match app owner</h1></body></html>', status_code=403)

    ext = app_data.get('external_integration', {})
    oauth_tokens = ext.get('mcp_oauth_tokens', {})
    server_url = ext.get('mcp_server_url') or oauth_tokens.get('registered_server_url', '')

    if not oauth_tokens or not oauth_tokens.get('token_endpoint'):
        return HTMLResponse('<html><body><h1>OAuth configuration missing</h1></body></html>', status_code=400)

    # Exchange code for tokens (include PKCE code_verifier)
    try:
        token_data = await exchange_oauth_code(
            oauth_tokens['token_endpoint'],
            code,
            oauth_tokens.get('redirect_uri', ''),
            oauth_tokens['client_id'],
            oauth_tokens.get('client_secret'),
            code_verifier=oauth_tokens.get('code_verifier'),
            uid=uid,
        )
    except (DeliveryBlocked, DeliveryCheckUnavailable):
        return HTMLResponse(f'<html><body><h1>{_MCP_UNAVAILABLE}</h1></body></html>', status_code=503)
    except Exception as e:
        logger.error(f"Token exchange failed: {e}")
        return HTMLResponse(
            '<html><body><h1>Token exchange failed</h1><p>Failed to exchange authorization code for access token.</p></body></html>',
            status_code=502,
        )

    # Update stored tokens
    oauth_tokens['access_token'] = token_data['access_token']
    oauth_tokens['refresh_token'] = token_data.get('refresh_token')
    if token_data.get('expires_in'):
        oauth_tokens['expires_at'] = time.time() + token_data['expires_in']

    # Discover tools with the new access token
    try:
        tools = await discover_mcp_tools(server_url, token_data['access_token'], uid=uid)
    except (DeliveryBlocked, DeliveryCheckUnavailable):
        return HTMLResponse(f'<html><body><h1>{_MCP_UNAVAILABLE}</h1></body></html>', status_code=503)
    except Exception as e:
        logger.error(f"Tool discovery failed: {e}")
        return HTMLResponse(
            '<html><body><h1>Tool discovery failed</h1><p>Failed to discover tools on the MCP server.</p></body></html>',
            status_code=502,
        )

    # Use the resolved URL from the first tool (discover_mcp_tools stores the working URL)
    resolved_url = tools[0].endpoint if tools else server_url

    # A newer retry can rotate PKCE while exchange/discovery is in flight.
    # Compare and commit atomically; a stale callback must not approve or enable.
    committed = await run_blocking(
        db_executor,
        complete_mcp_oauth_authorization,
        app_id,
        uid,
        oauth_tokens,
        resolved_url,
        _serialize_chat_tools_for_firestore(tools),
    )
    if not committed:
        return HTMLResponse(
            '<html><body><h1>Authorization superseded</h1><p>Return to the app and finish the latest connection attempt.</p></body></html>',
            status_code=409,
        )
    await run_blocking(db_executor, delete_app_cache_by_id, app_id)
    # The commit may have sent a public app back to review; drop catalog copies.
    await run_blocking(db_executor, invalidate_approved_apps_cache)
    await run_blocking(db_executor, invalidate_popular_apps_cache)

    # Auto-enable the app for the user
    await run_blocking(db_executor, enable_app, uid, app_id, access=requested_access(app_data))

    tool_count = len(tools)
    tool_names = ', '.join(escape(t.name) for t in tools)

    return HTMLResponse(f"""
    <html>
    <head><meta name="viewport" content="width=device-width,initial-scale=1">
    <style>
        body {{ font-family: -apple-system, system-ui, sans-serif; background: #111; color: #fff;
               display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; }}
        .card {{ background: #1a1a1a; border-radius: 16px; padding: 40px; text-align: center; max-width: 400px; }}
        h1 {{ color: #4ade80; margin-bottom: 8px; }}
        p {{ color: #aaa; }}
        .count {{ font-size: 2em; font-weight: bold; color: #fff; }}
    </style></head>
    <body><div class="card">
        <h1>Connected!</h1>
        <p class="count">{tool_count} tools</p>
        <p>{tool_names}</p>
        <p style="margin-top:24px;color:#666;">You can close this window and return to the app.</p>
    </div></body></html>
    """)


@router.post('/v1/apps/{app_id}/mcp/refresh', tags=['v1'], response_model=McpRefreshToolsResponse)
async def refresh_mcp_tools(app_id: str, uid: str = Depends(auth.get_current_user_uid)):
    """Re-discover tools from an MCP server and update the app."""
    app_data = await run_blocking(db_executor, get_app_by_id_db, app_id)
    if not app_data or await run_blocking(db_executor, is_app_creator_deletion_blocked, app_data):
        raise HTTPException(status_code=404, detail='App not found')
    if app_data.get('uid') != uid:
        raise HTTPException(status_code=403, detail='Not authorized')

    ext = app_data.get('external_integration') or {}
    server_url = ext.get('mcp_server_url') or (ext.get('mcp_oauth_tokens') or {}).get('registered_server_url')
    if not server_url and app_data.get('has_draft') and not app_data.get('approved'):
        view = await run_blocking(db_executor, resolve_marketplace_app, app_data, True)
        server_url = ((view or {}).get('external_integration') or {}).get('mcp_server_url')
    if not server_url:
        raise HTTPException(status_code=422, detail='App is not an MCP server app')

    raw_oauth_tokens = ext.get('mcp_oauth_tokens')
    oauth_tokens = raw_oauth_tokens if isinstance(raw_oauth_tokens, dict) else None
    access_token = oauth_tokens.get('access_token') if oauth_tokens else None

    try:
        tools = await discover_mcp_tools(server_url, access_token, uid=uid)
    except (DeliveryBlocked, DeliveryCheckUnavailable):
        raise HTTPException(status_code=503, detail=_MCP_UNAVAILABLE) from None
    except PermissionError:
        # Try token refresh
        if (
            oauth_tokens
            and isinstance(oauth_tokens.get('refresh_token'), str)
            and oauth_tokens['refresh_token'].strip()
            and oauth_tokens.get('token_endpoint')
            and oauth_tokens.get('client_id')
        ):
            old_refresh_token = oauth_tokens['refresh_token']
            effective_access_token: Optional[str] = None
            try:
                new_tokens = await refresh_oauth_token(
                    oauth_tokens['token_endpoint'],
                    old_refresh_token,
                    oauth_tokens['client_id'],
                    oauth_tokens.get('client_secret'),
                    uid=uid,
                )
            except (DeliveryBlocked, DeliveryCheckUnavailable):
                raise HTTPException(status_code=503, detail=_MCP_UNAVAILABLE) from None
            except (httpx.HTTPError, UnsafeWebhookURLError, ValueError, KeyError) as refresh_err:
                status_part = (
                    f' status={refresh_err.response.status_code}'
                    if isinstance(refresh_err, httpx.HTTPStatusError)
                    else ''
                )
                logger.warning(
                    '[MCP OAuth] Token refresh failed during tool refresh for app %s: %s%s',
                    app_id,
                    type(refresh_err).__name__,
                    status_part,
                )
                fresh_app = await run_blocking(db_executor, get_app_by_id_db, app_id)
                fresh_ext = fresh_app.get('external_integration') if isinstance(fresh_app, dict) else None
                raw_fresh_tokens = (
                    fresh_ext.get('mcp_oauth_tokens')
                    if isinstance(fresh_app, dict) and fresh_app.get('uid') == uid and isinstance(fresh_ext, dict)
                    else None
                )
                fresh_tokens = raw_fresh_tokens if isinstance(raw_fresh_tokens, dict) else {}
                fresh_access = fresh_tokens.get('access_token')
                fresh_refresh = fresh_tokens.get('refresh_token')
                if (
                    isinstance(fresh_access, str)
                    and fresh_access
                    and (
                        fresh_access != access_token
                        or (isinstance(fresh_refresh, str) and fresh_refresh and fresh_refresh != old_refresh_token)
                    )
                ):
                    effective_access_token = fresh_access
                else:
                    raise HTTPException(status_code=401, detail='MCP server requires re-authorization')
            else:
                refresh_payload = build_refreshed_oauth_payload(new_tokens)
                committed, persisted_tokens = await run_blocking(
                    db_executor,
                    commit_mcp_oauth_token_refresh,
                    app_id,
                    old_refresh_token,
                    refresh_payload,
                    expected_uid=uid,
                )
                await run_blocking(db_executor, delete_app_cache_by_id, app_id)
                if committed:
                    effective_access_token = (
                        persisted_tokens.get('access_token')
                        if isinstance(persisted_tokens, dict) and persisted_tokens.get('access_token')
                        else refresh_payload['access_token']
                    )
                elif persisted_tokens is None:
                    raise HTTPException(status_code=409, detail='Authorization superseded')
                elif isinstance(persisted_tokens.get('access_token'), str) and persisted_tokens['access_token']:
                    effective_access_token = persisted_tokens['access_token']
                else:
                    raise HTTPException(status_code=401, detail='MCP server requires re-authorization')

            try:
                tools = await discover_mcp_tools(server_url, effective_access_token, uid=uid)
            except (DeliveryBlocked, DeliveryCheckUnavailable):
                raise HTTPException(status_code=503, detail=_MCP_UNAVAILABLE) from None
            except PermissionError:
                raise HTTPException(status_code=401, detail='MCP server requires re-authorization')
            except HTTPException:
                raise
            except Exception as e:
                logger.error(f'Failed to discover tools after token refresh: {sanitize(str(e))}')
                raise HTTPException(status_code=502, detail='Failed to discover tools')
        else:
            raise HTTPException(status_code=401, detail='MCP server requires re-authorization')
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f'Failed to discover tools: {sanitize(str(e))}')
        raise HTTPException(status_code=502, detail='Failed to discover tools')

    update_dict = {
        'id': app_id,
        'chat_tools': _serialize_chat_tools_for_firestore(tools),
    }
    await _apply_discovered_tools(app_data, update_dict)

    return {'tools_count': len(tools), 'tool_names': [t.name for t in tools]}


# Team endpoints.


@router.post('/v1/apps/tester', tags=['v1'], response_model=AppMutationResponse)
def add_new_tester(data: AddTesterRequest, secret_key: str = Header(...)):
    if not has_valid_admin_key(secret_key):
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')
    if not data.uid:
        raise HTTPException(status_code=422, detail='uid is required')
    if not data.apps:
        raise HTTPException(status_code=422, detail='apps is required')
    payload = data.model_dump()
    payload['added_at'] = datetime.now(timezone.utc).isoformat()
    add_tester(payload)
    return {'status': 'ok'}


@router.post('/v1/apps/tester/access', tags=['v1'], response_model=AppMutationResponse)
def add_app_access_tester(data: TesterAccessRequest, secret_key: str = Header(...)):
    if not has_valid_admin_key(secret_key):
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')
    if not data.uid:
        raise HTTPException(status_code=422, detail='uid is required')
    if not data.app_id:
        raise HTTPException(status_code=422, detail='app_id is required')
    add_app_access_for_tester(data.app_id, data.uid)
    return {'status': 'ok'}


@router.delete('/v1/apps/tester/access', tags=['v1'], response_model=AppMutationResponse)
def remove_app_access_tester(data: TesterAccessRequest, secret_key: str = Header(...)):
    if not has_valid_admin_key(secret_key):
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')
    if not data.uid:
        raise HTTPException(status_code=422, detail='uid is required')
    if not data.app_id:
        raise HTTPException(status_code=422, detail='app_id is required')
    remove_app_access_for_tester(data.app_id, data.uid)
    return {'status': 'ok'}


@router.get('/v1/apps/public/unapproved', tags=['v1'], response_model=List[UnapprovedPublicAppResponse])
def get_unapproved_public_apps(
    response: Response,
    secret_key: str = Header(...),
    review_versions: Annotated[bool, Query(include_in_schema=False)] = False,
):
    if not has_valid_admin_key(secret_key):
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')
    rows = active_app_creator_records(get_unapproved_public_apps_db(review_versions=review_versions))
    if not review_versions:
        return [redact_app_credentials(app) for app in rows]
    response.headers['X-Omi-App-Review-Versioning'] = '1'
    results = []
    for app in rows:
        redacted = redact_app_credentials(app)
        redacted['review_has_credentials'] = app.get(
            'review_has_credentials', False
        ) or redacted != without_unused_persona_prompt(app)
        results.append(redacted)
    return results


@router.patch('/v1/apps/{app_id}/popular', tags=['v1'], response_model=AppMutationResponse)
def set_app_popular(app_id: str, value: bool = Query(...), secret_key: str = Header(...)):
    if not has_valid_admin_key(secret_key):
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')
    if not set_app_popular_if_active_db(app_id, value):
        raise HTTPException(status_code=404, detail='App not found')
    delete_app_cache_by_id(app_id)
    invalidate_popular_apps_cache()
    return {'status': 'ok'}


_REVIEW_REJECTION_REASONS = {
    'prompt': 'Please replace the placeholder with a complete prompt.',
    'duplicate': 'This submission duplicates another app in the review queue.',
    'endpoint': 'Please fix the unavailable endpoint or invalid tools manifest.',
}


def _moderate_app(app_id: str, uid: str, approved: bool, review_version: Optional[str]) -> Optional[tuple[str, str]]:
    """Apply one moderation decision; return the stored owner and app name to notify, if any."""
    if review_version is None:
        app = change_app_approval_status(app_id, approved)
        if app is None:
            raise HTTPException(status_code=404, detail='App not found')
        owner, name = app.get('uid'), app.get('name') or 'your app'
    else:
        # The versioned write only matches a submission whose stored owner is ``uid``.
        owner = uid
        name = apply_versioned_app_review(app_id, uid, approved, review_version)
        if name is None:
            raise HTTPException(status_code=409, detail='App submission changed')
    invalidate_approved_apps_cache()
    invalidate_popular_apps_cache()
    delete_app_cache_by_id(app_id)
    if not isinstance(owner, str) or not owner:
        return None
    return owner, name


@router.put('/v1/apps/{app_id}/approve', include_in_schema=False, response_model=AppMutationResponse)
@router.post('/v1/apps/{app_id}/approve', tags=['v1'], response_model=AppMutationResponse)
def approve_app(
    app_id: str,
    uid: str,
    request: Request,
    secret_key: str = Header(...),
    review_version: Annotated[Optional[str], Query(include_in_schema=False)] = None,
):
    if not has_valid_admin_key(secret_key):
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')
    if request.method == 'PUT' and review_version is None:
        raise HTTPException(status_code=422, detail='review_version is required')
    target = _moderate_app(app_id, uid, True, review_version)
    if target is not None:
        owner, name = target
        send_notification(
            owner,
            'App Approved 🎉',
            f'Your app {name} has been approved and is now available for everyone to use 🥳',
        )
    return {'status': 'ok'}


@router.put('/v1/apps/{app_id}/reject', include_in_schema=False, response_model=AppMutationResponse)
@router.post('/v1/apps/{app_id}/reject', tags=['v1'], response_model=AppMutationResponse)
def reject_app(
    app_id: str,
    uid: str,
    request: Request,
    secret_key: str = Header(...),
    review_version: Annotated[Optional[str], Query(include_in_schema=False)] = None,
    reason: Annotated[Optional[Literal['prompt', 'duplicate', 'endpoint']], Query(include_in_schema=False)] = None,
):
    if not has_valid_admin_key(secret_key):
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')
    if request.method == 'PUT' and review_version is None:
        raise HTTPException(status_code=422, detail='review_version is required')
    target = _moderate_app(app_id, uid, False, review_version)
    if target is not None:
        owner, name = target
        message = 'Please make the necessary changes and resubmit for approval.'
        if reason:
            message = f'{_REVIEW_REJECTION_REASONS[reason]} You’re welcome to resubmit for approval.'
        send_notification(owner, 'App Rejected 😔', f'Your app {name} has been rejected. {message}')
    return {'status': 'ok'}


@router.post('/v1/app/thumbnails', tags=['v1'], response_model=AppThumbnailUploadResponse)
@max_part_size(APP_IMAGE_MAX_PART_SIZE)
async def upload_app_thumbnail_endpoint(file: UploadFile = File(...), uid: str = Depends(auth.get_current_user_uid)):
    """Upload a thumbnail image for an app.

    Args:
        file: The thumbnail image file
        app_id: ID of the app to add thumbnail for
        uid: User ID from auth

    Returns:
        Dict with thumbnail URL
    """
    # Save uploaded file temporarily
    thumbnail_id = str(ULID())
    os.makedirs('_temp/thumbnails', exist_ok=True)
    temp_path = f'_temp/thumbnails/{thumbnail_id}.jpg'

    try:
        contents = await file.read()
        await run_blocking(storage_executor, _write_file, temp_path, contents)

        # Upload to cloud storage
        url = await run_blocking(storage_executor, upload_app_thumbnail, temp_path, thumbnail_id)

        return {'thumbnail_url': url, 'thumbnail_id': thumbnail_id}

    finally:
        # Cleanup temp file
        if os.path.exists(temp_path):
            os.remove(temp_path)


@router.delete('/v1/personas/{persona_id}', tags=['v1'], response_model=AppMutationResponse)
def delete_persona(persona_id: str, secret_key: str = Header(...)):
    if not has_valid_admin_key(secret_key):
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')
    if not delete_persona_if_active_db(persona_id):
        raise HTTPException(status_code=404, detail='Persona not found')
    return {'status': 'ok'}


@router.get('/v1/personas/{persona_id}', tags=['v1'], response_model=List[PersonaRecordResponse])
def get_personas(persona_id: str, secret_key: str = Header(...)):
    if not has_valid_admin_key(secret_key):
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')
    personas = active_app_creator_records(get_personas_by_username_db(persona_id) or [])
    if not personas:
        raise HTTPException(status_code=404, detail='Persona not found')
    return [redact_app_credentials(persona) for persona in personas]
