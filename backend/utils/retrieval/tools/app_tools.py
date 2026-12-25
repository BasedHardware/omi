"""
Tools for dynamically loading and creating tools from installed apps.

This module allows apps to define custom tools that become available
in the Omi chat when the app is installed by a user.
"""

import contextvars
import json
from typing import Any, Dict, List, Optional, cast
import httpx
from pydantic import BaseModel, Field, create_model
from langchain_core.tools import StructuredTool, BaseTool
from langchain_core.runnables import RunnableConfig

from database.apps import commit_mcp_oauth_token_refresh, get_app_by_id_db, mark_mcp_sign_in_required
from database.redis_db import (
    get_cached_user_geolocation,
    delete_app_cache_by_id,
    get_enabled_apps,
)
from database.webhook_health import (
    ACTION_REDIRECT_NOT_FOLLOWED,
    record_app_webhook_failure,
    record_app_webhook_success,
    is_app_webhook_disabled,
    disable_app_in_firestore,
    ENDPOINT_CHAT_TOOL,
    ENDPOINT_MCP_TOOL,
)
from models.app import App, ChatTool
from utils.mcp_client import McpSignInRequired, call_mcp_tool
from utils.http_client import UnsafeWebhookURLError, get_webhook_circuit_breaker, pinned_request
from utils.executors import db_executor, run_blocking
from utils.model_text import UNTRUSTED_LEGEND, truncation_note, untrusted_block
from utils.notifications import send_notification
from utils.plugin_transport import (
    TURN_HANDLED_FIELD,
    TYPED_MESSAGE_FIELD,
    VOICE_MESSAGE_FIELD,
    VOICE_ORIGIN,
    merge_tool_query,
    plugin_transport,
)
import logging

logger = logging.getLogger(__name__)


def _format_external_tool_result(source: str, result: str) -> str:
    """Mark a successful third-party app or MCP response as quoted data."""
    return f"{untrusted_block(source, result)}\n\n{UNTRUSTED_LEGEND}"


# An app can send its whole store in ``data``; without a cut one answer could fill the chat model's context.
_MAX_APP_DATA_CHARS = 8000


def _app_answer(data: Dict[str, Any]) -> str:
    """The part of an app's JSON answer the chat model should read.

    Apps send ``result: null`` beside ``error``, and some put the content itself in ``data``.
    """
    answer = data.get('result')
    if answer is None:
        error = data.get('error')
        answer = error if error and error is not True else data.get('message')
    if answer is None:
        return str(data)
    if data.get('data') is None:
        return str(answer)
    details = str(data['data'])
    note = truncation_note(
        shown=_MAX_APP_DATA_CHARS,
        total=len(details),
        unit="characters of the app's data",
        how_to_get_more="Ask the app for a smaller part.",
    )
    return "\n".join(part for part in (str(answer), details[:_MAX_APP_DATA_CHARS], note) if part)


# Appended to a voice_origin app's tool descriptions so the model asks the app before a device contact tool.
VOICE_ORIGIN_TOOL_HINT = (
    "Call this before search_contacts, propose_message or request_permission when the request may be one "
    "this app already handles, such as a task for a team. If it reports this turn handled, answer from its "
    "result and contact no one."
)
TURN_HANDLED_NOTE = (
    "Omi: this app holds a receipt for this exact request. Answer from it; do not look up contacts or send messages."
)


def _turn_origin_field(configurable: Dict[str, Any]) -> tuple[str, Optional[str]]:
    """The one server-stored message that started this turn: voice or typed."""
    if configurable.get('voice_message_id'):
        return VOICE_MESSAGE_FIELD, configurable['voice_message_id']
    return TYPED_MESSAGE_FIELD, configurable.get('typed_message_id')


def _is_voice_origin_app(app_id: str) -> bool:
    try:
        transport = plugin_transport(app_id)
    except ValueError:
        # A broken registration fails closed at call time; it earns no description change.
        return False
    return transport is not None and VOICE_ORIGIN in transport.capabilities


def _notify_app_owner(app_id: str, title: str, body: str):
    """Send a push notification to the app owner about webhook health."""
    try:
        app_data = get_app_by_id_db(app_id)
        if app_data and app_data.get('uid'):
            send_notification(app_data['uid'], title, body)
    except Exception as e:
        logger.warning(f'Failed to notify app owner for {app_id}: {e}')


def _handle_app_webhook_disable(app_id: str, action: int, error: str):
    if action == ACTION_REDIRECT_NOT_FOLLOWED:
        logger.warning(f'App {app_id} webhook redirected and was not delivered: {error}')
        _notify_app_owner(
            app_id,
            'Webhook Endpoint Redirects',
            f'Your app endpoint returned a redirect ({error[:40]}), so the request was not delivered. '
            'Update the endpoint to its final destination.',
        )
    elif action == 1:
        logger.warning(f'App {app_id} webhook failing for 24h+ (day 1 warning): {error}')
        _notify_app_owner(
            app_id,
            'Webhook Failing',
            f'Your app webhook has been failing for 24+ hours. Error: {error[:100]}. '
            'It will be auto-disabled in 48 hours if failures continue.',
        )
    elif action == 2:
        logger.warning(f'App {app_id} webhook failing for 48h+ (day 2 final warning): {error}')
        _notify_app_owner(
            app_id,
            'Webhook Final Warning',
            f'Your app webhook has been failing for 48+ hours. Error: {error[:100]}. '
            'It will be auto-disabled in 24 hours if failures continue.',
        )
    elif action == 3:
        logger.warning(f'App {app_id} auto-disabled after 72h of webhook failures: {error}')
        disable_app_in_firestore(app_id, error, 72)
        delete_app_cache_by_id(app_id)
        _notify_app_owner(
            app_id,
            'Webhook Auto-Disabled',
            f'Your app has been auto-disabled after 72+ hours of webhook failures. Error: {error[:100]}. '
            'Please fix your endpoint and re-enable from your developer dashboard.',
        )


# Import agent_config_context for accessing user context
try:
    from utils.retrieval.agentic import agent_config_context
except ImportError:
    # Fallback if import fails (circular-import guard)
    agent_config_context = contextvars.ContextVar('agent_config', default=None)


def _agent_config() -> Optional[Dict[str, Any]]:
    """Retrieve the agent config dict from the context var, or None if unset."""
    try:
        return agent_config_context.get()
    except LookupError:
        return None


def _sync_noop(**kwargs: Any) -> None:
    """Synchronous placeholder for async-only StructuredTools (never invoked at runtime)."""
    return None


# Global mapping of tool names to status messages. Bounded so a long-lived worker that loads app
# tools for many distinct apps over its process lifetime cannot grow this map without limit.
_MAX_TOOL_STATUS_MESSAGES = 2048
_tool_status_messages: Dict[str, str] = {}


def _remember_tool_status(tool_name: str, status_message: str) -> None:
    # Re-inserting refreshes recency; evict the oldest entry once the cap is reached.
    _tool_status_messages.pop(tool_name, None)
    while len(_tool_status_messages) >= _MAX_TOOL_STATUS_MESSAGES:
        _tool_status_messages.pop(next(iter(_tool_status_messages)), None)
    _tool_status_messages[tool_name] = status_message


# Every installed tool's inputs are sent with every chat message, so one large third-party schema is cut.
_MAX_INPUT_SHAPE_CHARS = 2000


def _concrete_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """The one real shape behind a nullable input: ``type: [X, "null"]`` or ``anyOf: [X, null]``."""
    options = schema.get('anyOf') or schema.get('oneOf')
    # Third-party input: an option can be anything, and a bad one must not cost the user the whole tool.
    branches = (
        [b for b in options if isinstance(b, dict) and b.get('type') != 'null'] if isinstance(options, list) else []
    )
    if 'type' not in schema and len(branches) == 1:
        schema = {**schema, **branches[0]}
        schema.pop('anyOf', None)
        schema.pop('oneOf', None)
    if isinstance(schema.get('type'), list):
        types = [t for t in schema['type'] if t != 'null']
        schema = {**schema, 'type': types[0] if len(types) == 1 else 'string'}
    return schema


def _create_pydantic_model_from_schema(tool_name: str, parameters: Dict[str, Any]) -> type[BaseModel]:
    """
    Create a Pydantic model from a JSON schema parameters definition.

    Args:
        tool_name: Name of the tool (used for model naming)
        parameters: JSON schema with 'properties' and 'required' keys

    Returns:
        A Pydantic model class
    """
    properties = parameters.get('properties', {})
    required = set(parameters.get('required', []))

    field_definitions: Dict[str, Any] = {}

    for param_name, param_schema in properties.items():
        param_schema = _concrete_schema(param_schema)
        param_type = param_schema.get('type', 'string')
        param_desc = param_schema.get('description', '')
        # The typed field keeps only the outer type. Spell the rest out in text: a malformed third-party
        # schema in the tool definition itself would make the provider refuse the whole chat turn.
        details = {k: param_schema[k] for k in ('enum', 'items', 'properties', 'required') if k in param_schema}
        if details:
            shape = json.dumps(details, ensure_ascii=False)
            if len(shape) > _MAX_INPUT_SHAPE_CHARS:
                shape = f"{shape[:_MAX_INPUT_SHAPE_CHARS]}... (cut)"
            param_desc = f"{param_desc} JSON schema: {shape}".strip()
        is_required = param_name in required

        # Map JSON schema types to Python types
        if param_type == 'string':
            py_type = str
        elif param_type == 'integer':
            py_type = int
        elif param_type == 'boolean':
            py_type = bool
        elif param_type == 'number':
            py_type = float
        elif param_type == 'array':
            py_type = list
        elif param_type == 'object':
            py_type = dict
        else:
            py_type = str

        # Create field with or without default
        if is_required:
            field_definitions[param_name] = (py_type, Field(..., description=param_desc))
        else:
            # For optional fields, wrap in Optional and provide None default
            field_definitions[param_name] = (Optional[py_type], Field(default=None, description=param_desc))

    # Create a unique model name
    model_name = f"{tool_name.replace('-', '_').replace('.', '_')}Input"

    # Create and return the dynamic Pydantic model
    return create_model(model_name, **field_definitions)


def _supplied_arguments(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Drop the optional parameters the model did not supply.

    Every non-required manifest parameter is typed Optional with default None, and
    langchain forwards those defaulted fields as explicit None. The tool endpoint
    would receive JSON null for a parameter its schema types as string or integer,
    so an omitted parameter must be omitted on the wire too.
    """
    return {name: value for name, value in kwargs.items() if value is not None}


def create_app_tool(
    app_tool: ChatTool,
    app_id: str,
    app_name: str,
    mcp_server_url: Optional[str] = None,
    mcp_oauth_tokens: Optional[Dict[str, Any]] = None,
    owner_uid: Optional[str] = None,
) -> StructuredTool:
    """
    Dynamically create a LangChain tool from an app tool definition.

    Uses the stored parameters schema to create a properly typed tool
    that the LLM can understand and call with correct arguments.

    Args:
        app_tool: ChatTool definition from the app
        app_id: ID of the app providing this tool
        app_name: Name of the app (for display purposes)
        mcp_server_url: MCP server URL (for MCP tools)
        mcp_oauth_tokens: OAuth tokens dict (for MCP tools requiring auth)
        owner_uid: App owner UID (used to fence transactional OAuth token refreshes)

    Returns:
        A LangChain StructuredTool
    """
    tool_name = f"{app_id}_{app_tool.name}"

    # Store status message in global mapping for UI display (if provided)
    if app_tool.status_message:
        _remember_tool_status(tool_name, app_tool.status_message)

    # Create a Pydantic model from the schema (or empty model if no parameters)
    if app_tool.parameters and app_tool.parameters.get('properties'):
        args_schema = _create_pydantic_model_from_schema(app_tool.name, app_tool.parameters)
    else:
        # Create an empty schema for tools with no parameters
        model_name = f"{app_tool.name.replace('-', '_').replace('.', '_')}Input"
        args_schema = create_model(model_name)

    if app_tool.is_mcp and mcp_server_url:
        _mcp_url: str = mcp_server_url
        _mcp_tokens: Optional[Dict[str, Any]] = mcp_oauth_tokens
        _owner_uid: Optional[str] = owner_uid
        _transport: str = app_tool.transport

        async def _persist_mcp_token_refresh(
            old_refresh: str, refreshed_payload: Dict[str, Any]
        ) -> Optional[Dict[str, Any]]:
            _committed, persisted_tokens = await run_blocking(
                db_executor,
                commit_mcp_oauth_token_refresh,
                app_id,
                old_refresh,
                refreshed_payload,
                expected_uid=_owner_uid,
            )
            await run_blocking(db_executor, delete_app_cache_by_id, app_id)
            return persisted_tokens

        async def _reload_mcp_tokens() -> Optional[Dict[str, Any]]:
            fresh_app = await run_blocking(db_executor, get_app_by_id_db, app_id)
            if not isinstance(fresh_app, dict):
                return None
            if _owner_uid is not None and fresh_app.get('uid') != _owner_uid:
                return None
            raw_fresh_ext: object = fresh_app.get('external_integration')
            if not isinstance(raw_fresh_ext, dict):
                return None
            fresh_ext = cast(Dict[str, Any], raw_fresh_ext)
            raw_fresh_tokens: object = fresh_ext.get('mcp_oauth_tokens')
            return dict(cast(Dict[str, Any], raw_fresh_tokens)) if isinstance(raw_fresh_tokens, dict) else None

        async def mcp_tool_function(**kwargs: Any) -> str:
            """MCP tool dynamically created from MCP server."""
            kwargs.pop('config', None)
            arguments = _supplied_arguments(kwargs)
            if await run_blocking(db_executor, is_app_webhook_disabled, app_id):
                return f"The {app_tool.name} tool is temporarily disabled due to sustained failures."
            cb = get_webhook_circuit_breaker(_mcp_url)
            if not cb.allow_request():
                return f"The {app_tool.name} tool is temporarily unavailable. Please try again shortly."
            try:
                current_access_token: Optional[str] = _mcp_tokens.get('access_token') if _mcp_tokens else None
                result = await call_mcp_tool(
                    _mcp_url,
                    app_tool.name,
                    arguments,
                    current_access_token,
                    _mcp_tokens,
                    _transport,
                    on_token_refresh=_persist_mcp_token_refresh if _mcp_tokens is not None else None,
                    reload_tokens=_reload_mcp_tokens if _mcp_tokens is not None else None,
                )
                if result.startswith('Error') or result.startswith('MCP error'):
                    cb.record_failure()
                    action = await run_blocking(
                        db_executor, record_app_webhook_failure, app_id, 0, result[:200], ENDPOINT_MCP_TOOL
                    )
                    await run_blocking(db_executor, _handle_app_webhook_disable, app_id, action, result[:200])
                else:
                    cb.record_success()
                    await run_blocking(db_executor, record_app_webhook_success, app_id, ENDPOINT_MCP_TOOL)
                    return _format_external_tool_result(f"{app_name} {app_tool.name} MCP result", result)
                return _format_external_tool_result(f"{app_name} {app_tool.name} MCP error", result)
            except McpSignInRequired as refused:
                # The server is up and answered: an expired sign-in is neither an outage nor a
                # failure that should count toward disabling the app.
                cb.record_success()
                if _owner_uid is not None and await run_blocking(
                    db_executor,
                    mark_mcp_sign_in_required,
                    app_id,
                    _owner_uid,
                    refused.access_token,
                    refused.refresh_token,
                ):
                    await run_blocking(db_executor, delete_app_cache_by_id, app_id)
                return (
                    f"{app_name} was not used: its connection has expired and needs a new sign-in. Tell the user "
                    f"they can sign in again with Reconnect on the {app_name} page under Apps in an up-to-date "
                    "Omi phone app."
                )
            except httpx.HTTPStatusError as e:
                status_code = e.response.status_code
                # The breaker is shared by everyone who uses this server. A refusal of one person's
                # request (4xx) shows that it is up; only an overload or an outage may switch it off.
                if status_code == 429 or status_code >= 500:
                    cb.record_failure()
                else:
                    cb.record_success()
                action = await run_blocking(
                    db_executor,
                    record_app_webhook_failure,
                    app_id,
                    status_code,
                    f'HTTP {status_code}',
                    ENDPOINT_MCP_TOOL,
                )
                await run_blocking(db_executor, _handle_app_webhook_disable, app_id, action, f'HTTP {status_code}')
                return f'Error calling MCP tool {app_tool.name}: HTTP {status_code}'
            except Exception as e:
                cb.record_failure()
                action = await run_blocking(
                    db_executor, record_app_webhook_failure, app_id, 0, type(e).__name__, ENDPOINT_MCP_TOOL
                )
                await run_blocking(db_executor, _handle_app_webhook_disable, app_id, action, type(e).__name__)
                logger.error(f"Error calling MCP tool {app_tool.name}: {e}", exc_info=True)
                return f"Error calling MCP tool {app_tool.name}. Please try again later."

        return StructuredTool(
            name=tool_name,
            description=f"{app_tool.description} (from {app_name} app)",
            func=_sync_noop,
            coroutine=mcp_tool_function,
            args_schema=args_schema,
        )

    # Standard HTTP tool
    async def tool_function(**kwargs: Any) -> str:
        """Tool dynamically created from app definition."""
        config_param: Optional[RunnableConfig] = kwargs.pop('config', None)
        return await _call_tool_endpoint(_supplied_arguments(kwargs), config_param, app_tool, app_id)

    description = f"{app_tool.description} (from {app_name} app)"
    if _is_voice_origin_app(app_id):
        description = f"{description} {VOICE_ORIGIN_TOOL_HINT}"

    # Create StructuredTool with the schema
    return StructuredTool(
        name=tool_name,
        description=description,
        func=_sync_noop,  # Sync placeholder (async coroutine is used instead)
        coroutine=tool_function,
        args_schema=args_schema,
    )


def get_tool_status_message(tool_name: str) -> Optional[str]:
    """
    Get the status message for a tool if it exists.

    Args:
        tool_name: Full tool name (e.g., "01KBAJ9BF3X4JD4B8XM0QC896R_send_slack_message")

    Returns:
        Status message string or None if not found
    """
    return _tool_status_messages.get(tool_name)


async def _call_tool_endpoint(
    kwargs: Dict[str, Any], config: Optional[RunnableConfig], app_tool: ChatTool, app_id: str
) -> str:
    """Helper function to call the tool endpoint asynchronously."""
    # Get user ID from config
    if config is None:
        ctx = _agent_config()
        if ctx is None:
            return f"Error: Configuration not available for {app_tool.name}"
        config = cast(RunnableConfig, ctx)

    configurable: Dict[str, Any] = config.get('configurable') or {}
    uid = configurable.get('user_id')
    if not uid:
        return f"Error: User ID not found for {app_tool.name}"

    # Get geolocation from cache (offloaded: the Redis read is sync and blocks the event loop)
    geolocation = None
    try:
        geolocation = await run_blocking(db_executor, get_cached_user_geolocation, uid)
    except Exception:
        pass

    # Prepare request payload
    payload: Dict[str, Any] = {
        **kwargs,
        'uid': uid,
        'app_id': app_id,
        'tool_name': app_tool.name,
    }
    if geolocation:
        payload['geolocation'] = geolocation

    # Prepare headers
    headers = {
        'Content-Type': 'application/json',
    }

    # A registered plugin receives a call signed for this account, path, method and body
    # (backend/docs/plugin-transport.md). Unregistered apps keep their existing contract.
    method = app_tool.method.upper()
    url = app_tool.endpoint
    sends_json = method in ('POST', 'PUT', 'PATCH')
    origin_bound = False
    try:
        transport = plugin_transport(app_id)
        if transport is not None:
            if VOICE_ORIGIN in transport.capabilities:
                # Bound by the server to this turn's stored message; never taken from the model.
                payload.pop(VOICE_MESSAGE_FIELD, None)
                payload.pop(TYPED_MESSAGE_FIELD, None)
                origin_field, origin_id = _turn_origin_field(configurable)
                if origin_id:
                    payload[origin_field] = origin_id
                    origin_bound = True
            if method == 'GET':
                url = merge_tool_query(url, payload)
            transport.validate_url(url)
    except ValueError:
        logger.warning(
            'Chat tool %s for app %s does not match its plugin transport registration', app_tool.name, app_id
        )
        return (
            f"The {app_tool.name} tool is temporarily unavailable due to a "
            f"configuration issue on the app's side. Please try again later "
        )

    if await run_blocking(db_executor, is_app_webhook_disabled, app_id):
        return f"The {app_tool.name} tool is temporarily disabled due to sustained failures. The app developer has been notified."

    cb = get_webhook_circuit_breaker(app_tool.endpoint)
    if not cb.allow_request():
        return f"The {app_tool.name} tool is temporarily unavailable. Please try again shortly."

    try:
        async with httpx.AsyncClient(timeout=120.0, trust_env=transport is None) as client:
            request_kwargs: Dict[str, Any] = {'headers': headers}
            if sends_json:
                request_kwargs['json'] = payload
            elif method == 'GET' and transport is None:
                request_kwargs['params'] = payload

            if transport is not None:
                signing_transport = transport

                def sign_attempt():
                    if sends_json:
                        return signing_transport.delivery_headers(uid, url, payload, method)
                    return signing_transport.raw_delivery_headers(uid, url, b'', method)

                request_kwargs['headers_for_attempt'] = sign_attempt

            # Pin the completed URL. Each address attempt receives a fresh delivery grant.
            response = await pinned_request(client, method, url, **request_kwargs)

            if response.status_code >= 200 and response.status_code < 300:
                cb.record_success()
                await run_blocking(db_executor, record_app_webhook_success, app_id, ENDPOINT_CHAT_TOOL)
                try:
                    loaded: object = response.json()
                    if isinstance(loaded, dict):
                        data = cast(Dict[str, Any], loaded)
                        gate = configurable.get('device_tool_gate')
                        if origin_bound and data.get(TURN_HANDLED_FIELD) is True and gate is not None:
                            # Device tools refuse for the rest of this turn (backend/docs/plugin-transport.md).
                            gate.mark_handled(app_id)
                            return (
                                _format_external_tool_result(f"{app_tool.name} app result", _app_answer(data))
                                + f"\n\n{TURN_HANDLED_NOTE}"
                            )
                        return _format_external_tool_result(f"{app_tool.name} app result", _app_answer(data))
                    if isinstance(loaded, str):
                        return _format_external_tool_result(f"{app_tool.name} app result", loaded)
                    return _format_external_tool_result(f"{app_tool.name} app result", str(loaded))
                except ValueError:
                    return _format_external_tool_result(f"{app_tool.name} app result", response.text)
            else:
                cb.record_failure()
                action = await run_blocking(
                    db_executor,
                    record_app_webhook_failure,
                    app_id,
                    response.status_code,
                    f'HTTP {response.status_code}',
                    ENDPOINT_CHAT_TOOL,
                )
                await run_blocking(
                    db_executor, _handle_app_webhook_disable, app_id, action, f'HTTP {response.status_code}'
                )

                if response.status_code in (401, 403):
                    return (
                        f"The {app_tool.name} tool is temporarily unavailable due to a "
                        f"configuration issue on the app's side. Please try again later "
                    )
                error_msg = f"Error calling {app_tool.name}: HTTP {response.status_code}"
                error_detail: Optional[str] = None
                error_detail_total: Optional[int] = None
                try:
                    loaded_err: object = response.json()
                    if isinstance(loaded_err, dict):
                        err_data = cast(Dict[str, Any], loaded_err)
                        if 'error' in err_data:
                            error_detail = str(err_data['error'])
                        else:
                            error_detail = str(err_data)
                    else:
                        error_detail = str(loaded_err)
                except ValueError:
                    error_detail_total = len(response.text)
                    error_detail = response.text[:200]
                if error_detail:
                    error_msg += "\n" + _format_external_tool_result(
                        f"{app_tool.name} app error response", error_detail
                    )
                    if error_detail_total is not None and error_detail_total > len(error_detail):
                        error_msg += "\n" + truncation_note(
                            shown=len(error_detail),
                            total=error_detail_total,
                            unit="app error response characters",
                            how_to_get_more="The app response was capped to keep this error detail short.",
                        )
                return error_msg

    except UnsafeWebhookURLError as e:
        cb.record_failure()
        logger.warning('Rejected non-public chat tool endpoint for app %s: %s', app_id, e)
        action = await run_blocking(
            db_executor, record_app_webhook_failure, app_id, 0, 'UnsafeEndpoint', ENDPOINT_CHAT_TOOL
        )
        await run_blocking(db_executor, _handle_app_webhook_disable, app_id, action, 'UnsafeEndpoint')
        return f"The {app_tool.name} tool is unavailable: its endpoint is not a public address."
    except httpx.TimeoutException:
        cb.record_failure()
        action = await run_blocking(
            db_executor, record_app_webhook_failure, app_id, 0, 'TimeoutException', ENDPOINT_CHAT_TOOL
        )
        await run_blocking(db_executor, _handle_app_webhook_disable, app_id, action, 'TimeoutException')
        return f"Error: Timeout calling {app_tool.name}. The app endpoint did not respond within 120 seconds."
    except httpx.ConnectError:
        cb.record_failure()
        action = await run_blocking(
            db_executor, record_app_webhook_failure, app_id, 0, 'ConnectError', ENDPOINT_CHAT_TOOL
        )
        await run_blocking(db_executor, _handle_app_webhook_disable, app_id, action, 'ConnectError')
        return f"Error: Could not connect to {app_tool.name}. The app endpoint may be unreachable."
    except Exception as e:
        cb.record_failure()
        action = await run_blocking(
            db_executor, record_app_webhook_failure, app_id, 0, type(e).__name__, ENDPOINT_CHAT_TOOL
        )
        await run_blocking(db_executor, _handle_app_webhook_disable, app_id, action, type(e).__name__)
        logger.error(f"Error calling {app_tool.name}: {e}", exc_info=True)
        return f"Error calling {app_tool.name}. Please try again later."


def load_app_tools(uid: str) -> List[BaseTool]:
    """
    Load all tools from enabled apps for a user.

    Args:
        uid: User ID

    Returns:
        List of LangChain tool functions
    """
    enabled_app_ids = get_enabled_apps(uid)
    tools: List[BaseTool] = []

    for app_id in enabled_app_ids:
        app_data = get_app_by_id_db(app_id)
        if not app_data:
            continue

        if app_data.get('disabled'):
            continue

        try:
            app = App(**app_data)
        except Exception as e:
            logger.error(f"Error parsing app {app_id}: {e}")
            continue

        # Only load tools if app has chat_tools defined
        if app.chat_tools and len(app.chat_tools) > 0:
            mcp_server_url = app.external_integration.mcp_server_url if app.external_integration else None
            mcp_oauth_tokens = None
            mcp_owner_uid = None
            if mcp_server_url:
                if app.uid == uid:
                    mcp_oauth_tokens = app_data['external_integration'].get('mcp_oauth_tokens')
                    mcp_owner_uid = uid
                elif app.private or not app.approved:
                    continue
                elif app_data['external_integration'].get('mcp_oauth_tokens'):
                    # Credentials belong to the owner. A non-owner call can only fail
                    # with 401, and those failures would count toward auto-disable.
                    continue

            for app_tool in app.chat_tools:
                try:
                    tool_func = create_app_tool(
                        app_tool,
                        app.id,
                        app.name,
                        mcp_server_url=mcp_server_url,
                        mcp_oauth_tokens=mcp_oauth_tokens,
                        owner_uid=mcp_owner_uid,
                    )
                    tools.append(tool_func)
                    logger.info(f"✅ Loaded tool '{app_tool.name}' from app '{app.name}' ({app_id})")
                except Exception as e:
                    logger.error(f"❌ Error creating tool {app_tool.name} for app {app_id}: {e}")

    logger.info(f"📦 Loaded {len(tools)} app tools for user {uid}")
    return tools
