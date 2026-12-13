"""
MCP (Model Context Protocol) client for connecting to remote MCP servers.

Handles:
- OAuth metadata discovery and authorization flow
- MCP tool discovery via JSON-RPC (initialize + tools/list)
- MCP tool execution via JSON-RPC (tools/call)
- Brandfetch logo fetching
"""

import asyncio
import contextlib
import base64
import hashlib
import json
import re
import secrets
import time
from typing import Any, Optional, cast
from urllib.parse import urlencode, urljoin, urlparse, urlsplit

import httpx

from database import redis_db
from models.app import ChatTool
from utils.http_client import PINNED_FALLBACK_ERRORS, UnsafeWebhookURLError, pinned_request, safe_request_targets_async
from utils.log_sanitizer import sanitize
import logging

logger = logging.getLogger(__name__)

MCP_CLIENT_NAME = "Omi"
MCP_CLIENT_VERSION = "1.0.0"
MCP_PROTOCOL_VERSION = "2025-03-26"
_MCP_POST_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


class McpAuthenticationRequired(PermissionError):
    """The MCP server refused to serve the request without authorization."""


# ---------------------------------------------------------------------------
# Outbound guard
# ---------------------------------------------------------------------------

_MAX_METADATA_REDIRECTS = 3


@contextlib.asynccontextmanager
async def _pinned_stream(client: httpx.AsyncClient, url: str, headers: dict[str, str]):
    """Open a GET stream to a user-supplied URL through the public-address guard,
    trying each checked address in order (see `pinned_request`)."""
    last_error: Optional[Exception] = None
    for pinned_url, pin in await safe_request_targets_async(url):
        cm = client.stream(
            "GET",
            pinned_url,
            headers={**headers, **pin["headers"]},
            extensions=pin["extensions"],
            follow_redirects=False,
        )
        try:
            stream = await cm.__aenter__()
        except PINNED_FALLBACK_ERRORS as e:
            last_error = e
            continue
        try:
            yield stream
        finally:
            await cm.__aexit__(None, None, None)
        return
    assert last_error is not None  # safe_request_targets never returns an empty list
    raise last_error


# ---------------------------------------------------------------------------
# OAuth helpers
# ---------------------------------------------------------------------------


_AUTH_SERVER_METADATA_PATH = "/.well-known/oauth-authorization-server"
_PROTECTED_RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"
_RESOURCE_METADATA_PARAM = re.compile(r'(?:^|[\s,])resource_metadata\s*=\s*(?:"([^"]+)"|([^\s,]+))', re.I)


async def _get_metadata(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    try:
        # Follow redirects by hand so every hop is re-checked and pinned.
        for _ in range(_MAX_METADATA_REDIRECTS + 1):
            response = await pinned_request(client, "GET", url)
            if response.is_redirect and response.headers.get("location"):
                url = urljoin(url, response.headers["location"])
                continue
            if response.status_code == 200:
                data = response.json()
                if isinstance(data, dict):
                    return data
            break
    except (httpx.HTTPError, httpx.InvalidURL, UnsafeWebhookURLError, ValueError):
        pass
    return {}


async def _get_authorization_server_metadata(client: httpx.AsyncClient, url: str) -> Optional[dict[str, Any]]:
    data = await _get_metadata(client, url)
    for key in ("authorization_endpoint", "token_endpoint"):
        if not isinstance(data.get(key), str) or not data[key]:
            return None
    return {
        "authorization_endpoint": data["authorization_endpoint"],
        "token_endpoint": data["token_endpoint"],
        "registration_endpoint": data.get("registration_endpoint"),
        "scopes_supported": data.get("scopes_supported", []),
    }


async def discover_oauth_metadata(server_url: str) -> Optional[dict[str, Any]]:
    """Find authorization server metadata directly or via RFC 9728 discovery."""
    try:
        parsed = urlsplit(server_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
    except ValueError:
        return None

    async with httpx.AsyncClient(timeout=15.0) as client:
        metadata = await _get_authorization_server_metadata(client, origin + _AUTH_SERVER_METADATA_PATH)
        if metadata:
            return metadata

        try:
            response = await pinned_request(
                client, "POST", server_url, json=_initialize_request(), headers=_MCP_POST_HEADERS
            )
        except (httpx.HTTPError, httpx.InvalidURL, UnsafeWebhookURLError, ValueError):
            return None

        challenge = response.headers.get("www-authenticate", "") if response.status_code in (401, 403) else ""
        match = _RESOURCE_METADATA_PARAM.search(challenge)
        if match:
            resource_urls = [match.group(1) or match.group(2)]
        else:
            resource_url = origin + _PROTECTED_RESOURCE_METADATA_PATH
            resource_urls = list(dict.fromkeys((resource_url + parsed.path.rstrip("/"), resource_url)))

        for resource_url in resource_urls:
            resource = await _get_metadata(client, resource_url)
            issuers = resource.get("authorization_servers")
            if not isinstance(issuers, list) or not issuers or not isinstance(issuers[0], str):
                continue
            try:
                issuer = urlsplit(issuers[0])
            except ValueError:
                continue
            if not issuer.netloc:
                continue
            issuer_origin = f"{issuer.scheme}://{issuer.netloc}"
            issuer_path = issuer.path.rstrip("/")
            for metadata_url in dict.fromkeys(
                (
                    issuer_origin + _AUTH_SERVER_METADATA_PATH + issuer_path,
                    issuer_origin + issuer_path + _AUTH_SERVER_METADATA_PATH,
                )
            ):
                metadata = await _get_authorization_server_metadata(client, metadata_url)
                if metadata:
                    return metadata
    return None


async def register_oauth_client(
    registration_endpoint: str, redirect_uri: str, scopes: Optional[list[str]] = None
) -> dict[str, Any]:
    """Dynamically register an OAuth client (RFC 7591).

    Returns dict with client_id and optionally client_secret.
    """
    payload = {
        "client_name": MCP_CLIENT_NAME,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    if scopes:
        payload["scope"] = " ".join(scopes)

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await pinned_request(client, "POST", registration_endpoint, json=payload)
        resp.raise_for_status()
        data = resp.json()
        logger.info(f"[MCP OAuth] Registration response: {sanitize(data)}")
        return {
            "client_id": data["client_id"],
            "client_secret": data.get("client_secret"),
        }


def generate_pkce_pair() -> tuple[str, str]:
    """Generate a PKCE code_verifier and code_challenge (S256).

    Returns (code_verifier, code_challenge).
    """
    code_verifier = secrets.token_urlsafe(64)[:128]
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return code_verifier, code_challenge


def build_authorization_url(
    authorization_endpoint: str,
    client_id: str,
    redirect_uri: str,
    state: str,
    scopes: Optional[list[str]] = None,
    code_challenge: Optional[str] = None,
) -> str:
    """Build the authorization URL for the OAuth flow."""
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
    }
    if scopes:
        params["scope"] = " ".join(scopes)
    if code_challenge:
        params["code_challenge"] = code_challenge
        params["code_challenge_method"] = "S256"
    return f"{authorization_endpoint}?{urlencode(params)}"


async def exchange_oauth_code(
    token_endpoint: str,
    code: str,
    redirect_uri: str,
    client_id: str,
    client_secret: Optional[str] = None,
    code_verifier: Optional[str] = None,
) -> dict[str, Any]:
    """Exchange an authorization code for access + refresh tokens."""
    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
    }
    if client_secret:
        payload["client_secret"] = client_secret
    if code_verifier:
        payload["code_verifier"] = code_verifier

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await pinned_request(client, "POST", token_endpoint, data=payload)
        resp.raise_for_status()
        data = resp.json()
        token_type = data.get("token_type", "Bearer")
        has_access = bool(data.get("access_token"))
        has_refresh = bool(data.get("refresh_token"))
        expires_in = data.get("expires_in")
        logger.info(
            f"[MCP OAuth] Token exchange OK: type={token_type}, has_access={has_access}, has_refresh={has_refresh}, expires_in={expires_in}"
        )
        return {
            "access_token": data["access_token"],
            "refresh_token": data.get("refresh_token"),
            "expires_in": data.get("expires_in"),
            "token_type": token_type,
        }


async def refresh_oauth_token(
    token_endpoint: str,
    refresh_token: str,
    client_id: str,
    client_secret: Optional[str] = None,
) -> dict[str, Any]:
    """Refresh an expired access token."""
    payload = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id,
    }
    if client_secret:
        payload["client_secret"] = client_secret

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await pinned_request(client, "POST", token_endpoint, data=payload)
        resp.raise_for_status()
        data = resp.json()
        return {
            "access_token": data["access_token"],
            "refresh_token": data.get("refresh_token", refresh_token),
            "expires_in": data.get("expires_in"),
            "token_type": data.get("token_type", "Bearer"),
        }


# ---------------------------------------------------------------------------
# MCP JSON-RPC helpers
# ---------------------------------------------------------------------------


def _jsonrpc_request(
    method: str, params: Optional[dict[str, Any]] = None, req_id: Optional[int] = None
) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "jsonrpc": "2.0",
        "method": method,
    }
    if params is not None:
        msg["params"] = params
    if req_id is not None:
        msg["id"] = req_id
    return msg


def _initialize_request() -> dict[str, Any]:
    return _jsonrpc_request(
        "initialize",
        params={
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": MCP_CLIENT_NAME, "version": MCP_CLIENT_VERSION},
        },
        req_id=1,
    )


def _resolve_mcp_url(server_url: str) -> list[str]:
    """Return a list of candidate URLs to try for an MCP server.

    Many MCP servers expose their Streamable HTTP transport at /http or /sse
    rather than at the root. If the user provides just the origin (no path or
    path is /), we generate candidates with the common suffixes so that tool
    discovery and invocation succeed without requiring the user to know the
    exact path.
    """
    parsed = urlparse(server_url)
    path = parsed.path.rstrip("/")
    if path in ("", "/"):
        base = server_url.rstrip("/")
        return [base, f"{base}/http", f"{base}/sse"]
    return [server_url]


async def _mcp_post(
    server_url: str,
    payload: dict[str, Any],
    access_token: Optional[str] = None,
    session_id: Optional[str] = None,
) -> tuple[dict[str, Any], Optional[str]]:
    """Send a JSON-RPC request to an MCP server via Streamable HTTP.

    Returns (response_dict, session_id). The session_id may be updated from the
    Mcp-Session-Id response header and should be passed to subsequent requests.
    """
    headers = dict(_MCP_POST_HEADERS)
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    if session_id:
        headers["Mcp-Session-Id"] = session_id

    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
        resp = await pinned_request(client, "POST", server_url, json=payload, headers=headers)

        if resp.status_code == 401:
            raise McpAuthenticationRequired("MCP server returned 401 Unauthorized")

        if resp.status_code == 403:
            resp.raise_for_status()

        # Capture session ID from response
        new_session_id = resp.headers.get("mcp-session-id", session_id)

        # Notifications (no "id" in request) may return 202/204 with no body
        if resp.status_code in (202, 204) or not resp.text.strip():
            return {}, new_session_id

        resp.raise_for_status()

        content_type = resp.headers.get("content-type", "")

        # Handle SSE response
        if "text/event-stream" in content_type:
            return _parse_sse_response(resp.text), new_session_id

        # Handle plain JSON response
        return resp.json(), new_session_id


def _parse_sse_response(text: str) -> dict[str, Any]:
    """Parse an SSE response and extract the last JSON-RPC result."""
    last_data = None
    for line in text.split("\n"):
        line = line.strip()
        if line.startswith("data:"):
            data_str = line[5:].strip()
            if data_str:
                try:
                    last_data = json.loads(data_str)
                except (json.JSONDecodeError, ValueError):
                    pass
    if last_data:
        return last_data
    return {}


# ---------------------------------------------------------------------------
# SSE transport helpers
# ---------------------------------------------------------------------------


async def _sse_send_and_receive(
    sse_url: str,
    payloads: list[dict[str, Any]],
    access_token: Optional[str] = None,
    timeout_seconds: float = 30.0,
) -> list[dict[str, Any]]:
    """Send JSON-RPC requests via the MCP SSE transport and collect responses.

    Opens a GET connection to the SSE endpoint, waits for the endpoint event,
    then POSTs each payload to the advertised endpoint URL and collects
    JSON-RPC responses from the SSE stream.

    Returns a list of JSON-RPC response dicts (one per payload that has an id).
    """
    return await asyncio.wait_for(
        _sse_send_and_receive_inner(sse_url, payloads, access_token),
        timeout=timeout_seconds,
    )


async def _sse_send_and_receive_inner(
    sse_url: str,
    payloads: list[dict[str, Any]],
    access_token: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Inner SSE implementation wrapped by _sse_send_and_receive with a timeout."""
    parsed = urlparse(sse_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"

    headers = {"Accept": "text/event-stream"}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"

    expected_responses = sum(1 for p in payloads if "id" in p)
    responses: list[dict[str, Any]] = []
    post_endpoint: Optional[str] = None

    # No keep-alive: pinned connections present another hostname, so a pooled
    # connection must never be reused for the (possibly different) POST host.
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(30.0, connect=10.0), limits=httpx.Limits(max_keepalive_connections=0)
    ) as client:
        async with _pinned_stream(client, sse_url, headers) as stream:
            if stream.status_code == 401:
                raise McpAuthenticationRequired("MCP server returned 401 Unauthorized")
            if stream.status_code >= 400 or 300 <= stream.status_code < 400:
                await stream.aread()
                raise httpx.HTTPStatusError(
                    f"SSE connection failed with {stream.status_code}",
                    request=stream.request,
                    response=httpx.Response(stream.status_code),
                )

            logger.info(f"[MCP SSE] Connected to {sse_url}, status={stream.status_code}")
            buf = ""
            event_type = ""
            event_data_lines: list[str] = []

            async for raw_chunk in stream.aiter_text():
                buf += raw_chunk
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    line = line.rstrip("\r")

                    if line.startswith("event:"):
                        event_type = line[6:].strip()
                    elif line.startswith("data:"):
                        event_data_lines.append(line[5:].strip())
                    elif line == "":
                        # End of event
                        data_str = "\n".join(event_data_lines)
                        event_data_lines = []

                        if event_type == "endpoint" and data_str:
                            # Endpoint may be relative or absolute
                            if data_str.startswith("http"):
                                post_endpoint = data_str
                            else:
                                post_endpoint = origin + data_str
                            logger.info(f"[MCP SSE] Got endpoint: {sanitize(post_endpoint)}")

                            # Now send all payloads
                            post_headers = {"Content-Type": "application/json"}
                            if access_token:
                                post_headers["Authorization"] = f"Bearer {access_token}"
                            for payload in payloads:
                                post_response = await pinned_request(
                                    client, "POST", post_endpoint, json=payload, headers=post_headers
                                )
                                if post_response.status_code in (401, 403):
                                    post_response.raise_for_status()
                                if 300 <= post_response.status_code < 400:
                                    raise httpx.HTTPStatusError(
                                        f'SSE endpoint redirected with {post_response.status_code}',
                                        request=post_response.request,
                                        response=post_response,
                                    )

                        elif event_type == "message" and data_str:
                            try:
                                loaded: object = json.loads(data_str)
                                if isinstance(loaded, dict) and ("result" in loaded or "error" in loaded):
                                    responses.append(cast(dict[str, Any], loaded))
                                    logger.info(f"[MCP SSE] Got response {len(responses)}/{expected_responses}")
                            except (json.JSONDecodeError, ValueError):
                                pass

                        event_type = ""

                        if len(responses) >= expected_responses:
                            return responses

    if not post_endpoint:
        raise Exception(f"SSE endpoint at {sse_url} did not advertise a POST endpoint")
    return responses


async def _discover_tools_via_sse(sse_url: str, access_token: Optional[str] = None) -> list[dict[str, Any]]:
    """Discover MCP tools using SSE transport.

    Sends initialize + notifications/initialized + tools/list via SSE and returns
    the raw tool dicts from the server.
    """
    init_req = _initialize_request()
    notif = _jsonrpc_request("notifications/initialized")
    tools_req = _jsonrpc_request("tools/list", params={}, req_id=2)

    responses = await _sse_send_and_receive(
        sse_url,
        [init_req, notif, tools_req],
        access_token,
    )

    # Find the tools/list response (id=2)
    for resp in responses:
        if resp.get("id") == 2:
            return resp.get("result", {}).get("tools", [])

    # Fallback: check last response
    if responses:
        return responses[-1].get("result", {}).get("tools", [])
    return []


async def _call_tool_via_sse(
    sse_url: str,
    tool_name: str,
    arguments: dict[str, Any],
    access_token: Optional[str] = None,
) -> dict[str, Any]:
    """Call an MCP tool using SSE transport. Returns the JSON-RPC response dict."""
    init_req = _initialize_request()
    notif = _jsonrpc_request("notifications/initialized")
    call_req = _jsonrpc_request(
        "tools/call",
        params={"name": tool_name, "arguments": arguments},
        req_id=3,
    )

    responses = await _sse_send_and_receive(
        sse_url,
        [init_req, notif, call_req],
        access_token,
    )

    # Find the tools/call response (id=3)
    for resp in responses:
        if resp.get("id") == 3:
            return resp
    if responses:
        return responses[-1]
    return {}


async def discover_mcp_tools(server_url: str, access_token: Optional[str] = None) -> list[ChatTool]:
    """Connect to an MCP server and discover available tools.

    Tries Streamable HTTP transport first (POST-based), then falls back to
    SSE transport (GET event stream + POST to advertised endpoint).
    Returns a list of ChatTool objects with is_mcp=True.
    """
    candidates = _resolve_mcp_url(server_url)
    errors: list[str] = []
    auth_required = False

    # --- Attempt 1: Streamable HTTP transport ---
    for url in candidates:
        try:
            logger.info(f"[MCP Discovery] Trying Streamable HTTP at {url}")
            session_id = await _initialize_session(url, access_token)

            tools_req = _jsonrpc_request("tools/list", params={}, req_id=2)
            tools_resp, session_id = await _mcp_post(url, tools_req, access_token, session_id)

            result = tools_resp.get("result", {})
            mcp_tools = result.get("tools", [])
            if not mcp_tools:
                raise Exception(f"No tools returned from {url}")

            logger.info(f"[MCP Discovery] Success via Streamable HTTP at {url}, found {len(mcp_tools)} tools")
            return _build_chat_tools(mcp_tools, url, transport="streamable_http")
        except Exception as e:
            logger.error(f"[MCP Discovery] Streamable HTTP failed at {url}: {e}")
            auth_required |= isinstance(e, McpAuthenticationRequired) or (
                isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (401, 403)
            )
            errors.append(f"HTTP {url}: {e}")
            continue

    # --- Attempt 2: SSE transport ---
    sse_candidates = _resolve_sse_url(server_url)
    for url in sse_candidates:
        try:
            logger.info(f"[MCP Discovery] Trying SSE at {url}")
            mcp_tools = await _discover_tools_via_sse(url, access_token)
            if not mcp_tools:
                raise Exception(f"No tools returned from SSE at {url}")

            logger.info(f"[MCP Discovery] Success via SSE at {url}, found {len(mcp_tools)} tools")
            return _build_chat_tools(mcp_tools, url, transport="sse")
        except Exception as e:
            logger.error(f"[MCP Discovery] SSE failed at {url}: {e}")
            auth_required |= isinstance(e, McpAuthenticationRequired) or (
                isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (401, 403)
            )
            errors.append(f"SSE {url}: {e}")
            continue

    if auth_required:
        raise McpAuthenticationRequired("MCP server requires authentication")

    error_summary = "; ".join(errors)
    raise Exception(f"Failed to discover tools at {server_url}. Tried: {error_summary}")


def _resolve_sse_url(server_url: str) -> list[str]:
    """Return candidate SSE endpoint URLs."""
    parsed = urlparse(server_url)
    path = parsed.path.rstrip("/")
    base = server_url.rstrip("/")
    if path in ("", "/"):
        return [f"{base}/sse", base]
    if path == "/sse":
        return [server_url]
    return [server_url, f"{base}/sse"]


def _build_chat_tools(
    mcp_tools: list[dict[str, Any]], endpoint_url: str, transport: str = "streamable_http"
) -> list[ChatTool]:
    """Convert raw MCP tool dicts to ChatTool objects."""
    chat_tools: list[ChatTool] = []
    for tool in mcp_tools:
        input_schema: Any = tool.get("inputSchema", {})
        parameters: Optional[dict[str, Any]] = None
        if input_schema and input_schema.get("properties"):
            parameters = {
                "properties": input_schema.get("properties", {}),
                "required": input_schema.get("required", []),
            }

        chat_tool = ChatTool(
            name=tool["name"],
            description=tool.get("description", ""),
            endpoint=endpoint_url,
            method="POST",
            parameters=parameters,
            auth_required=False,
            status_message=f"Running {tool['name']}...",
            is_mcp=True,
            transport=transport,
        )
        chat_tools.append(chat_tool)
    return chat_tools


async def _initialize_session(server_url: str, access_token: Optional[str] = None) -> Optional[str]:
    """Establish an MCP session by sending initialize + notifications/initialized.

    Returns the session_id to use for subsequent requests.
    """
    init_req = _initialize_request()
    _, session_id = await _mcp_post(server_url, init_req, access_token)

    notif = _jsonrpc_request("notifications/initialized")
    try:
        _, session_id = await _mcp_post(server_url, notif, access_token, session_id)
    except Exception:
        pass  # Notifications may not return a response

    return session_id


async def call_mcp_tool(
    server_url: str,
    tool_name: str,
    arguments: dict[str, Any],
    access_token: Optional[str] = None,
    oauth_tokens: Optional[dict[str, Any]] = None,
    transport: str = "streamable_http",
) -> str:
    """Call an MCP tool and return the text result.

    Supports both Streamable HTTP and SSE transports.
    If a 401 is received and oauth_tokens are available, attempts a token refresh and retries once.
    """
    if transport == "sse":
        return await _call_mcp_tool_sse(server_url, tool_name, arguments, access_token, oauth_tokens)

    return await _call_mcp_tool_http(server_url, tool_name, arguments, access_token, oauth_tokens)


async def _call_mcp_tool_http(
    server_url: str,
    tool_name: str,
    arguments: dict[str, Any],
    access_token: Optional[str] = None,
    oauth_tokens: Optional[dict[str, Any]] = None,
) -> str:
    """Call an MCP tool via Streamable HTTP transport."""
    req = _jsonrpc_request(
        "tools/call",
        params={"name": tool_name, "arguments": arguments},
        req_id=3,
    )

    candidates = _resolve_mcp_url(server_url)
    last_error = None

    for url in candidates:
        try:
            session_id = await _initialize_session(url, access_token)
            resp, _ = await _mcp_post(url, req, access_token, session_id)
            break
        except PermissionError:
            if oauth_tokens and oauth_tokens.get("refresh_token"):
                new_tokens = await refresh_oauth_token(
                    oauth_tokens["token_endpoint"],
                    oauth_tokens["refresh_token"],
                    oauth_tokens["client_id"],
                    oauth_tokens.get("client_secret"),
                )
                oauth_tokens["access_token"] = new_tokens["access_token"]
                if new_tokens.get("refresh_token"):
                    oauth_tokens["refresh_token"] = new_tokens["refresh_token"]
                if new_tokens.get("expires_in"):
                    oauth_tokens["expires_at"] = time.time() + new_tokens["expires_in"]

                session_id = await _initialize_session(url, new_tokens["access_token"])
                resp, _ = await _mcp_post(url, req, new_tokens["access_token"], session_id)
                break
            else:
                return "Error: MCP server returned 401 Unauthorized and no refresh token available."
        except httpx.HTTPStatusError as e:
            if 300 <= e.response.status_code < 400:
                raise
            last_error = e
            continue
        except Exception as e:
            last_error = e
            continue
    else:
        if last_error:
            return f"Error calling MCP tool: {last_error}"
        return f"Error: Failed to connect to MCP server at {server_url}"

    return _extract_tool_result(resp)


async def _call_mcp_tool_sse(
    server_url: str,
    tool_name: str,
    arguments: dict[str, Any],
    access_token: Optional[str] = None,
    oauth_tokens: Optional[dict[str, Any]] = None,
) -> str:
    """Call an MCP tool via SSE transport."""
    try:
        resp = await _call_tool_via_sse(server_url, tool_name, arguments, access_token)
    except PermissionError:
        if oauth_tokens and oauth_tokens.get("refresh_token"):
            new_tokens = await refresh_oauth_token(
                oauth_tokens["token_endpoint"],
                oauth_tokens["refresh_token"],
                oauth_tokens["client_id"],
                oauth_tokens.get("client_secret"),
            )
            oauth_tokens["access_token"] = new_tokens["access_token"]
            if new_tokens.get("refresh_token"):
                oauth_tokens["refresh_token"] = new_tokens["refresh_token"]
            if new_tokens.get("expires_in"):
                oauth_tokens["expires_at"] = time.time() + new_tokens["expires_in"]

            resp = await _call_tool_via_sse(server_url, tool_name, arguments, new_tokens["access_token"])
        else:
            return "Error: MCP server returned 401 Unauthorized and no refresh token available."
    except httpx.HTTPStatusError as e:
        if 300 <= e.response.status_code < 400:
            raise
        return f"Error calling MCP tool via SSE: {e}"
    except Exception as e:
        return f"Error calling MCP tool via SSE: {e}"

    return _extract_tool_result(resp)


def _extract_tool_result(resp: dict[str, Any]) -> str:
    """Extract text result from a JSON-RPC tool call response.

    Tool execution failures are reported in-band as result.isError=true (MCP
    spec), not as JSON-RPC errors. Those must be returned with an "Error"
    prefix: callers (utils/retrieval/tools/app_tools.py) detect failures by
    prefix to drive circuit-breaker/webhook-health tracking, and the LLM needs
    an explicit failure marker to avoid claiming the action succeeded.
    """
    result: Any = resp.get("result", {})
    is_result_dict = isinstance(result, dict)
    result_dict: dict[str, Any] = cast(dict[str, Any], result) if is_result_dict else {}
    is_error = result_dict.get("isError") is True

    content: list[Any] = result_dict.get("content", [])
    texts: list[str] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        item_dict = cast(dict[str, Any], item)
        if item_dict.get("type") == "text":
            texts.append(item_dict.get("text", ""))
    if texts:
        text = "\n".join(texts)
        return f"Error: MCP tool failed: {text}" if is_error else text

    if is_error:
        return "Error: MCP tool failed with no error details."
    if result:
        return str(result)
    if resp.get("error"):
        return f"MCP error: {resp['error'].get('message', str(resp['error']))}"
    return "No result returned from MCP tool."


# ---------------------------------------------------------------------------
# Brandfetch logo
# ---------------------------------------------------------------------------


def _extract_root_domain(domain: str) -> str:
    """Extract root domain from a full domain (e.g. mcp.notion.com -> notion.com)."""
    parts = domain.split(".")
    if len(parts) > 2:
        return ".".join(parts[-2:])
    return domain


async def fetch_brandfetch_logo(domain: str) -> Optional[str]:
    """Fetch a logo URL for a domain using Brandfetch CDN.

    Strips subdomains (e.g. mcp.notion.com -> notion.com) since logo services
    only have logos for root domains.
    Returns the logo CDN URL (which can be used as an image URL directly).
    """
    root_domain = _extract_root_domain(domain)
    return f"https://cdn.brandfetch.io/domain/{root_domain}?c=1idiDEee8WtzJbSEuuW"


MCP_OAUTH_STATE_EXPIRY_SECONDS = 600  # 10 minutes, same as the integration OAuth flows


def create_mcp_oauth_state(app_id: str, uid: str) -> str:
    """Create a single-use OAuth state for an MCP app connection.

    The state is an opaque random token; the app_id/uid pair it stands for lives
    server-side in Redis. The callback trusts only a state this server issued, so a
    caller cannot forge a state that binds an app connection to another account.
    """
    state_token = secrets.token_urlsafe(32)
    redis_db.r.setex(
        f"mcp_oauth_state:{state_token}",
        MCP_OAUTH_STATE_EXPIRY_SECONDS,
        json.dumps({'app_id': app_id, 'uid': uid}),
    )
    return state_token


def consume_mcp_oauth_state(state_token: str) -> Optional[tuple[str, str]]:
    """Atomically consume an MCP OAuth state and return its (app_id, uid) pair.

    Returns None for a missing, expired, already-used, or malformed state. GETDEL
    keeps consumption single-use: a separate GET then DELETE would let two concurrent
    callbacks carrying the same state both read it before either delete runs.
    """
    if not state_token:
        return None
    raw = redis_db.r.getdel(f"mcp_oauth_state:{state_token}")
    if not raw:
        return None
    try:
        loaded: object = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(loaded, dict):
        return None
    app_id = loaded.get('app_id')
    uid = loaded.get('uid')
    if not isinstance(app_id, str) or not isinstance(uid, str) or not app_id or not uid:
        return None
    return app_id, uid
