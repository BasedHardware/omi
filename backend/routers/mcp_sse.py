"""
Hosted MCP Server via Streamable HTTP Transport

Thin FastAPI surface for the hosted MCP server. The canonical endpoint is
``/v1/mcp``; ``/v1/mcp/`` is the same canonical route (no slash redirect) and
``/v1/mcp/sse`` remains a permanent alias for released clients.
Protocol dispatch, tools, auth, OAuth, and discovery documents live under
``utils/mcp_server/`` — this module only binds routes and re-exports the
public seams existing tests and integrations rely on.
"""

import logging
from datetime import datetime
from typing import List, Optional, cast
from urllib.parse import urlsplit

import firebase_admin.auth
from fastapi import APIRouter, Form, Header, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

import database.action_items as action_items_db
import database.chat as chat_db
import database.conversations as conversations_db
import database.daily_summaries as daily_summaries_db
import database.goals as goals_db
import database.mcp_api_key as mcp_api_key_db
import database.mcp_oauth as mcp_oauth_db
import database.screen_activity as screen_activity_db
import database.users as users_db
import database.vector_db as vector_db
import database.x_posts as x_posts_db
from database._client import db
from utils.mcp_analytics import schedule_mcp_tool_call  # noqa: F401 — compat re-export
from utils.mcp_server import metadata as _metadata
from utils.mcp_server import oauth as _oauth
from utils.mcp_server import transport as _transport
from utils.mcp_server.versions import PROTOCOL_VERSION_2026
from utils.mcp_server.auth import (  # noqa: F401 — compat re-exports
    MCP_AUTH_UNAVAILABLE_RETRY_AFTER_SECONDS,
    MCP_LEGACY_API_KEY_SCOPES,
    MCP_RESOURCE_URL,
    MCPAuthContext,
    authenticate_api_key,
    authenticate_api_key_auth_context,
    authenticate_mcp_request,
    invalid_mcp_auth_exception,
    mcp_auth_store_unavailable_exception,
)
from utils.mcp_server.errors import (  # noqa: F401 — compat re-exports
    ToolExecutionError,
    authorization_denied_error,
)
from utils.mcp_server.errors import _authorization_denied_error  # noqa: F401
from utils.executors import critical_executor, db_executor, run_blocking
from utils.other.endpoints import check_rate_limit_inline_fail_closed
from utils.mcp_server.metadata import (  # noqa: F401 — compat re-exports
    MCP_AUTHORIZATION_ENDPOINT,
    MCP_AUTHORIZATION_SERVER_URL,
    MCP_PROTECTED_RESOURCE_METADATA_URL,
    MCP_REGISTRATION_ENDPOINT,
    MCP_SCOPES_SUPPORTED,
    MCP_TOKEN_ENDPOINT,
    OPENAI_APPS_CHALLENGE_TOKEN,
    SCOPE_PERMISSION_TEXT,
)
from utils.mcp_server.oauth import (
    McpAuthorizeConsentResponse,
    McpSseInfoResponse,
    McpTokenResponse,
)
from utils.mcp_server.oauth import (  # noqa: F401 — compat re-exports
    _effective_resource,
    _get_token_request_data,
    _oauth_error,
    _redirect_with_code,
    _validate_authorize_request,
    templates,
)
from utils.mcp_server.auth import _enforce_mcp_cutover_access  # noqa: F401
from utils.mcp_server.auth import _mcp_memory_context_from_auth_data  # noqa: F401
from utils.mcp_server.registry import (  # noqa: F401 — compat re-exports
    ACTION_ITEMS_READ_SECURITY,
    ACTION_ITEMS_WRITE_SECURITY,
    CHAT_READ_SECURITY,
    CONVERSATIONS_READ_SECURITY,
    GOALS_READ_SECURITY,
    MCP_TOOLS,
    MEMORIES_READ_SECURITY,
    MEMORIES_WRITE_SECURITY,
    PEOPLE_READ_SECURITY,
    SCREEN_ACTIVITY_READ_SECURITY,
    TOOL_REQUIRED_SCOPE,
    execute_tool,
)
from utils.mcp_server.transport import (  # noqa: F401 — compat re-exports
    create_mcp_error,
    create_mcp_response,
    handle_mcp_message,
)
from utils.mcp_server.versions import SUPPORTED_PROTOCOL_VERSIONS  # noqa: F401

router = APIRouter()
logger = logging.getLogger(__name__)


class McpClientRegistrationRequest(BaseModel):
    redirect_uris: List[str] = Field(min_length=1, max_length=mcp_oauth_db.DYNAMIC_CLIENT_REDIRECT_URI_LIMIT)
    client_name: Optional[str] = Field(default=None, max_length=100)
    token_endpoint_auth_method: str = "none"
    grant_types: List[str] = Field(default_factory=lambda: ["authorization_code"])
    response_types: List[str] = Field(default_factory=lambda: ["code"])


class McpClientRegistrationResponse(BaseModel):
    client_id: str
    client_id_issued_at: int
    redirect_uris: List[str]
    client_name: Optional[str]
    token_endpoint_auth_method: str
    grant_types: List[str]
    response_types: List[str]


def _path_kind(request: Request) -> str:
    # ``/v1/mcp/`` is canonical. Classifying it from the stripped path keeps
    # the 401 challenge on the canonical protected-resource metadata.
    return "canonical" if request.url.path.rstrip("/") == "/v1/mcp" else "legacy_sse"


@router.post("/v1/mcp", tags=["mcp"], response_class=Response)
@router.post("/v1/mcp/", tags=["mcp"], response_class=Response, include_in_schema=False)
@router.post("/v1/mcp/sse", tags=["mcp"], response_class=Response)
async def mcp_streamable_http(
    request: Request,
    authorization: Optional[str] = Header(None, alias="Authorization"),
    mcp_session_id: Optional[str] = Header(None, alias="Mcp-Session-Id"),
    accept: Optional[str] = Header(None, alias="Accept"),
):
    """
    Streamable HTTP Transport endpoint for MCP clients.

    Canonical path ``/v1/mcp`` and permanent alias ``/v1/mcp/sse`` share one
    stateless implementation in ``utils.mcp_server.transport``.
    """
    return await _transport.handle_post_request(request, authorization, path_kind=_path_kind(request))


@router.get("/v1/mcp", tags=["mcp"], response_class=Response)
@router.get("/v1/mcp/", tags=["mcp"], response_class=Response, include_in_schema=False)
@router.get("/v1/mcp/sse", tags=["mcp"], response_class=Response)
def mcp_sse_get(
    authorization: Optional[str] = Header(None, alias="Authorization"),
    mcp_session_id: Optional[str] = Header(None, alias="Mcp-Session-Id"),
):
    """
    GET on the Streamable HTTP endpoint: this server offers no server-initiated
    stream, so it answers 405 (``Allow: POST, HEAD, DELETE``) on both paths.
    """
    return _transport.no_stream_get_response()


@router.head("/v1/mcp", tags=["mcp"], response_class=Response)
@router.head("/v1/mcp/", tags=["mcp"], response_class=Response, include_in_schema=False)
@router.head("/v1/mcp/sse", tags=["mcp"], response_class=Response)
def mcp_sse_head(request: Request, authorization: Optional[str] = Header(None, alias="Authorization")):
    return _transport.handle_head(authorization, path_kind=_path_kind(request), request=request)


@router.delete("/v1/mcp", tags=["mcp"], response_class=Response)
@router.delete("/v1/mcp/", tags=["mcp"], response_class=Response, include_in_schema=False)
@router.delete("/v1/mcp/sse", tags=["mcp"], response_class=Response)
def mcp_delete_session(
    request: Request,
    mcp_session_id: Optional[str] = Header(None, alias="Mcp-Session-Id"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
):
    """Delete/terminate an MCP session (stateless: always 204 when authed)."""
    return _transport.handle_delete(authorization, path_kind=_path_kind(request), request=request)


@router.get("/.well-known/oauth-protected-resource", tags=["mcp"])
@router.get("/.well-known/oauth-protected-resource/v1/mcp", tags=["mcp"])
@router.get("/.well-known/oauth-protected-resource/v1/mcp/sse", tags=["mcp"])
def oauth_protected_resource_metadata(request: Request):
    """Per-path RFC 9728 document: the unqualified root keeps describing the
    legacy ``/v1/mcp/sse`` resource until canonical OAuth clients roll out."""
    if request.url.path.rstrip("/").endswith("/v1/mcp"):
        resource = mcp_oauth_db.MCP_RESOURCE_URL
    else:
        resource = mcp_oauth_db.MCP_LEGACY_RESOURCE_URL
    return _metadata.protected_resource_document(resource)


@router.head("/.well-known/oauth-protected-resource", tags=["mcp"])
@router.head("/.well-known/oauth-protected-resource/v1/mcp", tags=["mcp"])
@router.head("/.well-known/oauth-protected-resource/v1/mcp/sse", tags=["mcp"])
def oauth_protected_resource_metadata_head():
    return Response(status_code=200)


@router.get("/.well-known/oauth-authorization-server", tags=["mcp"])
def oauth_authorization_server_metadata():
    return _metadata.authorization_server_document()


@router.head("/.well-known/oauth-authorization-server", tags=["mcp"])
def oauth_authorization_server_metadata_head():
    return Response(status_code=200)


@router.get("/.well-known/openai-apps-challenge", tags=["mcp"])
def openai_apps_challenge():
    return Response(content=OPENAI_APPS_CHALLENGE_TOKEN, media_type="text/plain")


@router.get("/authorize", response_class=HTMLResponse, tags=["mcp"])
async def mcp_authorize(
    request: Request,
    response_type: str,
    client_id: str,
    redirect_uri: str,
    resource: Optional[str] = None,
    state: Optional[str] = None,
    scope: Optional[str] = None,
    code_challenge: Optional[str] = None,
    code_challenge_method: Optional[str] = None,
):
    """OAuth authorize endpoint."""
    return await _oauth.mcp_authorize(
        request,
        response_type,
        client_id,
        redirect_uri,
        resource=resource,
        state=state,
        scope=scope,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
    )


@router.post("/authorize", tags=["mcp"], response_model=McpAuthorizeConsentResponse)
async def mcp_authorize_consent(
    response_type: str = Form(...),
    client_id: str = Form(...),
    redirect_uri: str = Form(...),
    resource: Optional[str] = Form(None),
    firebase_id_token: str = Form(...),
    state: Optional[str] = Form(None),
    scope: Optional[str] = Form(None),
    code_challenge: Optional[str] = Form(None),
    code_challenge_method: Optional[str] = Form(None),
):
    return await _oauth.mcp_authorize_consent(
        response_type,
        client_id,
        redirect_uri,
        resource,
        firebase_id_token,
        state,
        scope,
        code_challenge,
        code_challenge_method,
    )


@router.post("/token", tags=["mcp"], response_model=McpTokenResponse)
async def mcp_token(request: Request):
    """OAuth token endpoint."""
    return await _oauth.mcp_token(request)


def _registration_rate_limit_key(redirect_uris: object) -> str:
    """Limiter key for dynamic registration: the normalized host of the first
    redirect URI. Anything unparsable shares one ``invalid`` bucket so garbage
    input cannot mint unbounded distinct keys."""
    first = redirect_uris[0] if isinstance(redirect_uris, list) and redirect_uris else None
    host = ""
    if isinstance(first, str):
        try:
            host = (urlsplit(first).hostname or "").lower().encode("idna").decode("ascii")
        except (ValueError, UnicodeError):
            host = ""
    return f"host:{host[:253] or 'invalid'}"


@router.post("/api/oauth/register", tags=["mcp"], response_model=McpClientRegistrationResponse)
async def mcp_register_client(request: Request, registration: McpClientRegistrationRequest):
    """Register an exact-redirect public PKCE client per RFC 7591.

    Identical metadata re-registered while the earlier client is live returns
    the same ``client_id`` (see ``register_dynamic_public_client``).
    """
    # The connection peer is the load balancer, so it cannot key this budget.
    # Bucket by the normalized redirect host (as the CIMD limiter does) and
    # compose with a fleet-wide backstop.
    await run_blocking(
        critical_executor,
        check_rate_limit_inline_fail_closed,
        "global",
        "mcp:client_registration_global",
    )
    await run_blocking(
        critical_executor,
        check_rate_limit_inline_fail_closed,
        _registration_rate_limit_key(registration.redirect_uris),
        "mcp:client_registration",
    )
    if registration.token_endpoint_auth_method != "none":
        return JSONResponse(
            status_code=400,
            content={"error": "invalid_client_metadata", "error_description": "Only public PKCE clients are supported"},
        )
    grant_types = set(registration.grant_types)
    if "authorization_code" not in grant_types or not grant_types.issubset({"authorization_code", "refresh_token"}):
        return JSONResponse(
            status_code=400,
            content={
                "error": "invalid_client_metadata",
                "error_description": "grant_types must include authorization_code and may include refresh_token",
            },
        )
    if registration.response_types != ["code"]:
        return JSONResponse(
            status_code=400,
            content={"error": "invalid_client_metadata", "error_description": "response_types must be code"},
        )
    try:
        client = await run_blocking(
            db_executor,
            mcp_oauth_db.register_dynamic_public_client,
            registration.client_name,
            registration.redirect_uris,
            registration.grant_types,
        )
    except mcp_oauth_db.DynamicClientMetadataError as exc:
        return JSONResponse(
            status_code=400,
            content={"error": "invalid_client_metadata", "error_description": str(exc)},
        )
    except ValueError as exc:
        logger.warning(f"Dynamic client registration failed: {exc}", exc_info=True)
        return JSONResponse(
            status_code=400,
            content={"error": "invalid_redirect_uri", "error_description": "Invalid redirect URI configuration"},
        )
    except Exception as exc:
        logger.error(f"Unexpected error during client registration: {exc}", exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"error": "server_error", "error_description": "An error occurred during client registration"},
        )
    created_at = cast(datetime, client["created_at"])
    return JSONResponse(
        status_code=201,
        content={
            "client_id": client["id"],
            "client_id_issued_at": int(created_at.timestamp()),
            "redirect_uris": client["allowed_redirect_uris"],
            "client_name": client["name"],
            "token_endpoint_auth_method": "none",
            "grant_types": client.get("grant_types") or registration.grant_types,
            "response_types": ["code"],
        },
    )


@router.get("/v1/mcp/sse/info", tags=["mcp"], response_model=McpSseInfoResponse)
def mcp_sse_info(request: Request):
    """
    Get information about the hosted MCP server.
    """
    base_url = str(request.base_url).rstrip("/")
    return {
        # Instructional payload advertises the canonical endpoint; the /sse
        # path hosting this route stays a permanent alias for released clients.
        "endpoint": "/v1/mcp",
        "transport": "streamable-http",
        "protocol_version": PROTOCOL_VERSION_2026,
        "authentication": {
            "methods": ["oauth2", "api_key"],
            "api_key": {"header": "Authorization", "format": "Bearer <api_key>"},
            "oauth2": {
                "authorization_endpoint": MCP_AUTHORIZATION_ENDPOINT,
                "token_endpoint": MCP_TOKEN_ENDPOINT,
                "resource": MCP_RESOURCE_URL,
                "scopes": MCP_SCOPES_SUPPORTED,
            },
        },
        "instructions": {
            "step1": "Create an MCP API key in the Omi app (Settings > Developer > MCP)",
            "step2": f"Set Server URL to: {base_url}/v1/mcp",
            "step3": "Set Authorization header to your key",
        },
    }
