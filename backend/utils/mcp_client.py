"""
MCP (Model Context Protocol) client for connecting to remote MCP servers.

Handles:
- OAuth metadata discovery and authorization flow
- MCP tool discovery via JSON-RPC (initialize + tools/list)
- MCP tool execution via JSON-RPC (tools/call)
- Brandfetch logo fetching
"""

import asyncio
import base64
import hashlib
import json
import math
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Any, Optional, cast
from urllib.parse import urlencode, urljoin, urlparse, urlsplit

import httpx

from database import redis_db
from models.app import ChatTool
from utils.http_client import (
    PINNED_FALLBACK_ERRORS,
    TOOL_BODY_CAP,
    ResponseTooLarge,
    UnsafeWebhookURLError,
    iter_decoded_text,
    pinned_request,
    pinned_stream,
)
from utils.log_sanitizer import sanitize
from utils.webhook_delivery import DeliveryBlocked, DeliveryCheckUnavailable, delivery_check_for_attempt
import logging

logger = logging.getLogger(__name__)

MCP_CLIENT_NAME = "Omi"
MCP_CLIENT_VERSION = "1.0.0"
MCP_PROTOCOL_VERSION = "2025-03-26"
_MCP_POST_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


class McpAuthenticationRequired(PermissionError):
    """The MCP server refused to serve the request without authorization."""


class McpSignInRequired(Exception):
    """The stored sign-in no longer works and only a new authorization can restore it.

    Carries the refused credentials so the connection is marked only while they are
    still the stored ones. They stay out of the message, which can reach logs.
    """

    def __init__(self, access_token: Optional[str], refresh_token: Optional[str]):
        super().__init__("MCP connection needs a new sign-in")
        self.access_token = access_token
        self.refresh_token = refresh_token


class McpAnswerLost(Exception):
    """The tool call was sent and no usable answer came back, so nobody knows whether it was carried out."""


# The call never left: no connection, or an address that may not be called.
_NOT_SENT = (
    *PINNED_FALLBACK_ERRORS,
    httpx.PoolTimeout,
    UnsafeWebhookURLError,
    DeliveryBlocked,
    DeliveryCheckUnavailable,
)


def _raise_if_answer_lost(error: Exception) -> None:
    """Raise McpAnswerLost unless ``error`` proves that the server refused the call or never got it."""
    refused = isinstance(error, httpx.HTTPStatusError) and error.response.status_code < 500
    if not refused and not isinstance(error, (*_NOT_SENT, PermissionError)):
        raise McpAnswerLost(f"No answer to the MCP tool call: {type(error).__name__}") from None


# ---------------------------------------------------------------------------
# Outbound guard
# ---------------------------------------------------------------------------

_MAX_METADATA_REDIRECTS = 3


# ---------------------------------------------------------------------------
# OAuth helpers
# ---------------------------------------------------------------------------


_AUTH_SERVER_METADATA_PATH = "/.well-known/oauth-authorization-server"
_PROTECTED_RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"
_RESOURCE_METADATA_PARAM = re.compile(r'(?:^|[\s,])resource_metadata\s*=\s*(?:"([^"]+)"|([^\s,]+))', re.I)


def _url_origin_key(url: str) -> Optional[tuple[str, str, int]]:
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname:
            return None
        port = parsed.port
    except ValueError:
        return None
    if port is None:
        port = 443 if parsed.scheme == 'https' else 80
    return parsed.scheme, parsed.hostname.lower(), port


def _is_oauth_origin_allowed(origin: tuple[str, str, int]) -> bool:
    return origin[0] == 'https'


def oauth_endpoint_hosts_match(*urls: str) -> bool:
    """OAuth endpoints must share one HTTPS origin, which can differ from the resource."""
    if not urls:
        return False
    origin = _url_origin_key(urls[0])
    return (
        origin is not None
        and _is_oauth_origin_allowed(origin)
        and all(_url_origin_key(url) == origin for url in urls[1:])
    )


async def _get_metadata(client: httpx.AsyncClient, url: str, *, uid: str) -> dict[str, Any]:
    origin = _url_origin_key(url)
    if origin is None:
        return {}
    try:
        # Follow redirects by hand so every hop is re-checked and pinned.
        for _ in range(_MAX_METADATA_REDIRECTS + 1):
            response = await pinned_request(
                client,
                "GET",
                url,
                max_bytes=TOOL_BODY_CAP,
                before_attempt=delivery_check_for_attempt(uid, 'mcp_oauth'),
            )
            if response.is_redirect and response.headers.get("location"):
                next_url = urljoin(url, response.headers["location"])
                if _url_origin_key(next_url) != origin:
                    return {}
                url = next_url
                continue
            if response.status_code == 200:
                data = response.json()
                if isinstance(data, dict):
                    return data
            break
    except (httpx.HTTPError, httpx.InvalidURL, UnsafeWebhookURLError, ResponseTooLarge, ValueError):
        pass
    return {}


async def _get_authorization_server_metadata(
    client: httpx.AsyncClient, url: str, *, uid: str
) -> Optional[dict[str, Any]]:
    origin = _url_origin_key(url)
    if origin is None or not _is_oauth_origin_allowed(origin):
        return None
    data = await _get_metadata(client, url, uid=uid)
    for key in ("authorization_endpoint", "token_endpoint"):
        if not isinstance(data.get(key), str) or not data[key]:
            return None
    endpoints = [data["authorization_endpoint"], data["token_endpoint"]]
    registration = data.get("registration_endpoint")
    if registration is not None and registration != "":
        if not isinstance(registration, str):
            return None
        endpoints.append(registration)
    if not oauth_endpoint_hosts_match(*endpoints):
        return None
    return {
        "authorization_endpoint": data["authorization_endpoint"],
        "token_endpoint": data["token_endpoint"],
        "registration_endpoint": data.get("registration_endpoint"),
        "scopes_supported": data.get("scopes_supported", []),
    }


async def discover_oauth_metadata(server_url: str, *, uid: str) -> Optional[dict[str, Any]]:
    """Find authorization server metadata directly or via RFC 9728 discovery."""
    try:
        parsed = urlsplit(server_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
    except ValueError:
        return None

    async with httpx.AsyncClient(timeout=15.0) as client:
        metadata = await _get_authorization_server_metadata(client, origin + _AUTH_SERVER_METADATA_PATH, uid=uid)
        if metadata:
            return metadata

        try:
            response = await pinned_request(
                client,
                "POST",
                server_url,
                json=_initialize_request(),
                headers=_MCP_POST_HEADERS,
                max_bytes=TOOL_BODY_CAP,
                before_attempt=delivery_check_for_attempt(uid, 'mcp_oauth'),
            )
        except (httpx.HTTPError, httpx.InvalidURL, UnsafeWebhookURLError, ResponseTooLarge, ValueError):
            return None

        challenge = response.headers.get("www-authenticate", "") if response.status_code in (401, 403) else ""
        match = _RESOURCE_METADATA_PARAM.search(challenge)
        if match:
            resource_urls = [match.group(1) or match.group(2)]
        else:
            resource_url = origin + _PROTECTED_RESOURCE_METADATA_PATH
            resource_urls = list(dict.fromkeys((resource_url + parsed.path.rstrip("/"), resource_url)))

        for resource_url in resource_urls:
            resource = await _get_metadata(client, resource_url, uid=uid)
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
                metadata = await _get_authorization_server_metadata(client, metadata_url, uid=uid)
                if metadata:
                    return metadata
    return None


async def register_oauth_client(
    registration_endpoint: str,
    redirect_uri: str,
    scopes: Optional[list[str]] = None,
    *,
    uid: str,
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
        resp = await pinned_request(
            client,
            "POST",
            registration_endpoint,
            json=payload,
            max_bytes=TOOL_BODY_CAP,
            before_attempt=delivery_check_for_attempt(uid, 'mcp_oauth'),
        )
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
    *,
    uid: str,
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
        resp = await pinned_request(
            client,
            "POST",
            token_endpoint,
            data=payload,
            max_bytes=TOOL_BODY_CAP,
            before_attempt=delivery_check_for_attempt(uid, 'mcp_oauth'),
        )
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


def _positive_finite_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0:
        return None
    return numeric


def build_refreshed_oauth_payload(refreshed: dict[str, Any], *, now: Optional[float] = None) -> dict[str, Any]:
    """Build a persistable token-refresh payload from refresh_oauth_token() output."""
    payload: dict[str, Any] = {
        "access_token": refreshed["access_token"],
        "refresh_token": refreshed.get("refresh_token"),
    }
    expires_in = _positive_finite_number(refreshed.get("expires_in"))
    if expires_in is not None:
        base_now = time.time() if now is None else float(now)
        payload["expires_at"] = base_now + expires_in
    else:
        expires_at = _positive_finite_number(refreshed.get("expires_at"))
        if expires_at is not None:
            payload["expires_at"] = expires_at
    return payload


def merge_refreshed_oauth_tokens(
    current_tokens: Optional[dict[str, Any]],
    refreshed: dict[str, Any],
    *,
    now: Optional[float] = None,
    clear_code_verifier: bool = True,
) -> dict[str, Any]:
    """Return a new token dict merged with refreshed OAuth fields.

    Preserves the existing refresh_token when the issuer did not return a non-empty
    replacement, computes expires_at when expires_in is a positive finite number,
    and removes any spent PKCE code_verifier when clear_code_verifier is True.
    """
    updated: dict[str, Any] = dict(current_tokens or {})
    access_token = refreshed.get("access_token")
    if isinstance(access_token, str) and access_token:
        updated["access_token"] = access_token

    new_refresh = refreshed.get("refresh_token")
    if isinstance(new_refresh, str) and new_refresh.strip():
        updated["refresh_token"] = new_refresh

    expires_in = _positive_finite_number(refreshed.get("expires_in"))
    if expires_in is not None:
        base_now = time.time() if now is None else float(now)
        updated["expires_at"] = base_now + expires_in
    else:
        expires_at = _positive_finite_number(refreshed.get("expires_at"))
        if expires_at is not None:
            updated["expires_at"] = expires_at

    if clear_code_verifier:
        updated.pop("code_verifier", None)
    return updated


async def refresh_oauth_token(
    token_endpoint: str,
    refresh_token: str,
    client_id: str,
    client_secret: Optional[str] = None,
    *,
    uid: str,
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
        resp = await pinned_request(
            client,
            "POST",
            token_endpoint,
            data=payload,
            max_bytes=TOOL_BODY_CAP,
            before_attempt=delivery_check_for_attempt(uid, 'mcp_oauth'),
        )
        resp.raise_for_status()
        data = resp.json()
        raw_refresh = data.get("refresh_token")
        returned_refresh = raw_refresh if isinstance(raw_refresh, str) and raw_refresh.strip() else None
        rotated = bool(returned_refresh and returned_refresh != refresh_token)
        logger.info(
            "[MCP OAuth] Token refresh OK: rotated=%s, has_expires_in=%s",
            rotated,
            data.get("expires_in") is not None,
        )
        return {
            "access_token": data["access_token"],
            "refresh_token": returned_refresh,
            "refresh_token_rotated": rotated,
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
    *,
    uid: str,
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
        try:
            resp = await pinned_request(
                client,
                "POST",
                server_url,
                json=payload,
                headers=headers,
                max_bytes=TOOL_BODY_CAP,
                before_attempt=delivery_check_for_attempt(uid, 'mcp_rpc'),
            )
        except ResponseTooLarge as exc:
            if exc.status_code == 401:
                raise McpAuthenticationRequired("MCP server returned 401 Unauthorized") from None
            if exc.status_code == 403 or (
                exc.status_code is not None and exc.status_code >= 400 and payload["method"] == "tools/call"
            ):
                raise httpx.HTTPStatusError(
                    f"MCP request failed with {exc.status_code}",
                    request=httpx.Request("POST", server_url),
                    response=httpx.Response(exc.status_code),
                ) from None
            raise

        if resp.status_code == 401:
            raise McpAuthenticationRequired("MCP server returned 401 Unauthorized")

        # A refused tool call must not pass for an empty answer below.
        if resp.status_code == 403 or payload["method"] == "tools/call":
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


async def _post_tool_call(
    server_url: str,
    payload: dict[str, Any],
    access_token: Optional[str],
    session_id: Optional[str],
    *,
    uid: str,
) -> dict[str, Any]:
    try:
        return (await _mcp_post(server_url, payload, access_token, session_id, uid=uid))[0]
    except Exception as error:
        _raise_if_answer_lost(error)
        raise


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
    posted: Optional[list[str]] = None,
    *,
    uid: str,
) -> list[dict[str, Any]]:
    """Send JSON-RPC requests via the MCP SSE transport and collect responses.

    Opens a GET connection to the SSE endpoint, waits for the endpoint event,
    then POSTs each payload to the advertised endpoint URL and collects
    JSON-RPC responses from the SSE stream. The methods sent so far are added to ``posted``.

    Returns a list of JSON-RPC response dicts (one per payload that has an id).
    """
    return await asyncio.wait_for(
        _sse_send_and_receive_inner(sse_url, payloads, access_token, posted, uid=uid),
        timeout=timeout_seconds,
    )


async def _sse_send_and_receive_inner(
    sse_url: str,
    payloads: list[dict[str, Any]],
    access_token: Optional[str] = None,
    posted: Optional[list[str]] = None,
    *,
    uid: str,
) -> list[dict[str, Any]]:
    """Inner SSE implementation wrapped by _sse_send_and_receive with a timeout."""
    parsed = urlparse(sse_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"

    headers = {"Accept": "text/event-stream", "Accept-Encoding": "gzip, deflate, identity"}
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
        async with pinned_stream(
            client, sse_url, headers, before_attempt=delivery_check_for_attempt(uid, 'mcp_rpc')
        ) as stream:
            if stream.status_code == 401:
                raise McpAuthenticationRequired("MCP server returned 401 Unauthorized")
            if stream.status_code >= 400 or 300 <= stream.status_code < 400:
                raise httpx.HTTPStatusError(
                    f"SSE connection failed with {stream.status_code}",
                    request=stream.request,
                    response=httpx.Response(stream.status_code),
                )

            logger.info(f"[MCP SSE] Connected to {sse_url}, status={stream.status_code}")
            buf = ""
            event_type = ""
            event_data_lines: list[str] = []

            event_bytes = 0
            async for raw_chunk in iter_decoded_text(stream):
                for fragment in raw_chunk.splitlines(keepends=True):
                    event_bytes += len(fragment.encode("utf-8"))
                    if event_bytes > TOOL_BODY_CAP:
                        await stream.aclose()
                        raise ResponseTooLarge()
                    buf += fragment
                    if not fragment.endswith("\n"):
                        continue
                    line, buf = buf.rstrip("\r\n"), ""

                    if line.startswith("event:"):
                        event_type = line[6:].strip()
                    elif line.startswith("data:"):
                        event_data_lines.append(line[5:].strip())
                    elif line == "":
                        event_bytes = 0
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
                                if posted is not None:
                                    posted.append(payload["method"])
                                try:
                                    post_response = await pinned_request(
                                        client,
                                        "POST",
                                        post_endpoint,
                                        json=payload,
                                        headers=post_headers,
                                        max_bytes=TOOL_BODY_CAP,
                                        before_attempt=delivery_check_for_attempt(uid, 'mcp_rpc'),
                                    )
                                except ResponseTooLarge as exc:
                                    if exc.status_code == 401:
                                        raise McpAuthenticationRequired(
                                            "MCP server returned 401 Unauthorized"
                                        ) from None
                                    if exc.status_code == 403 or (
                                        exc.status_code is not None
                                        and (
                                            300 <= exc.status_code < 400
                                            or ("id" in payload and 400 <= exc.status_code < 500)
                                        )
                                    ):
                                        raise httpx.HTTPStatusError(
                                            f"MCP SSE request failed with {exc.status_code}",
                                            request=httpx.Request("POST", post_endpoint),
                                            response=httpx.Response(exc.status_code),
                                        ) from None
                                    raise
                                if post_response.status_code in (401, 403) or (
                                    "id" in payload and post_response.status_code >= 400
                                ):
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


async def _discover_tools_via_sse(
    sse_url: str, access_token: Optional[str] = None, *, uid: str
) -> list[dict[str, Any]]:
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
        uid=uid,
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
    *,
    uid: str,
) -> dict[str, Any]:
    """Call an MCP tool using SSE transport. Returns the JSON-RPC response dict."""
    init_req = _initialize_request()
    notif = _jsonrpc_request("notifications/initialized")
    call_req = _jsonrpc_request(
        "tools/call",
        params={"name": tool_name, "arguments": arguments},
        req_id=3,
    )

    posted: list[str] = []
    try:
        responses = await _sse_send_and_receive(
            sse_url, [init_req, notif, call_req], access_token, posted=posted, uid=uid
        )
    except Exception as error:
        if "tools/call" in posted:
            _raise_if_answer_lost(error)
        raise

    # Find the tools/call response (id=3)
    for resp in responses:
        if resp.get("id") == 3:
            return resp
    if responses and responses[-1].get("id") != init_req["id"]:
        return responses[-1]
    raise McpAnswerLost("The MCP event stream ended without an answer to the tool call")


async def discover_mcp_tools(server_url: str, access_token: Optional[str] = None, *, uid: str) -> list[ChatTool]:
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
            session_id = await _initialize_session(url, access_token, uid=uid)

            tools_req = _jsonrpc_request("tools/list", params={}, req_id=2)
            tools_resp, session_id = await _mcp_post(url, tools_req, access_token, session_id, uid=uid)

            result = tools_resp.get("result", {})
            mcp_tools = result.get("tools", [])
            if not mcp_tools:
                raise Exception(f"No tools returned from {url}")

            logger.info(f"[MCP Discovery] Success via Streamable HTTP at {url}, found {len(mcp_tools)} tools")
            return _build_chat_tools(mcp_tools, url, transport="streamable_http")
        except (DeliveryBlocked, DeliveryCheckUnavailable):
            raise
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
            mcp_tools = await _discover_tools_via_sse(url, access_token, uid=uid)
            if not mcp_tools:
                raise Exception(f"No tools returned from SSE at {url}")

            logger.info(f"[MCP Discovery] Success via SSE at {url}, found {len(mcp_tools)} tools")
            return _build_chat_tools(mcp_tools, url, transport="sse")
        except (DeliveryBlocked, DeliveryCheckUnavailable):
            raise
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


async def _initialize_session(server_url: str, access_token: Optional[str] = None, *, uid: str) -> Optional[str]:
    """Establish an MCP session by sending initialize + notifications/initialized.

    Returns the session_id to use for subsequent requests.
    """
    init_req = _initialize_request()
    _, session_id = await _mcp_post(server_url, init_req, access_token, uid=uid)

    notif = _jsonrpc_request("notifications/initialized")
    try:
        _, session_id = await _mcp_post(server_url, notif, access_token, session_id, uid=uid)
    except (DeliveryBlocked, DeliveryCheckUnavailable):
        raise
    except Exception:
        pass  # Notifications may not return a response

    return session_id


def _replace_token_dict(target: dict[str, Any], source: dict[str, Any]) -> None:
    snapshot = dict(source)
    target.clear()
    target.update(snapshot)


async def _recover_mcp_access_token(
    tried_access_token: Optional[str],
    initial_oauth_access: Optional[str],
    initial_oauth_refresh: Optional[str],
    oauth_tokens: Optional[dict[str, Any]],
    *,
    uid: str,
    on_token_refresh: Optional[Callable[[str, dict[str, Any]], Awaitable[Optional[dict[str, Any]]]]] = None,
    reload_tokens: Optional[Callable[[], Awaitable[Optional[dict[str, Any]]]]] = None,
) -> tuple[Optional[str], Optional[str]]:
    """Refresh or reload MCP OAuth credentials after a 401 response.

    Returns ``(effective_access_token, None)`` on recovery, or ``(None, error_message)``
    when recovery fails for a reason that may pass. Raises ``McpSignInRequired`` when the
    connection has no refresh token or its provider refused it.
    """
    if not oauth_tokens:
        return None, "Error: MCP server returned 401 Unauthorized and no refresh token available."

    # Another concurrent call sharing this in-memory token dict may have already refreshed
    # while our request was in flight; reuse it without forcing an extra rotation.
    current_access = oauth_tokens.get("access_token")
    current_refresh = oauth_tokens.get("refresh_token")
    if (
        isinstance(current_access, str)
        and current_access
        and current_access != tried_access_token
        and (current_access != initial_oauth_access or current_refresh != initial_oauth_refresh)
    ):
        return current_access, None

    old_refresh = oauth_tokens.get("refresh_token")
    if not isinstance(old_refresh, str) or not old_refresh.strip():
        raise McpSignInRequired(current_access, old_refresh)

    token_endpoint = oauth_tokens.get("token_endpoint")
    client_id = oauth_tokens.get("client_id")
    if not isinstance(token_endpoint, str) or not token_endpoint or not isinstance(client_id, str) or not client_id:
        return None, "Error: MCP server returned 401 Unauthorized and OAuth refresh configuration is incomplete."

    effective_tried_access = tried_access_token if tried_access_token is not None else initial_oauth_access
    try:
        new_tokens = await refresh_oauth_token(
            token_endpoint,
            old_refresh,
            client_id,
            oauth_tokens.get("client_secret"),
            uid=uid,
        )
    except (DeliveryBlocked, DeliveryCheckUnavailable):
        raise
    except Exception as refresh_err:
        status_part = (
            f" status={refresh_err.response.status_code}" if isinstance(refresh_err, httpx.HTTPStatusError) else ""
        )
        logger.warning(
            "[MCP OAuth] Live token refresh failed: %s%s",
            type(refresh_err).__name__,
            status_part,
        )
        if reload_tokens is not None:
            try:
                fresh = await reload_tokens()
            except Exception as reload_err:
                logger.warning(
                    "[MCP OAuth] Reloading MCP tokens after refresh failure errored: %s",
                    type(reload_err).__name__,
                )
                fresh = None
            if isinstance(fresh, dict):
                fresh_access = fresh.get("access_token")
                fresh_refresh = fresh.get("refresh_token")
                if (
                    isinstance(fresh_access, str)
                    and fresh_access
                    and (
                        fresh_access != effective_tried_access
                        or (isinstance(fresh_refresh, str) and fresh_refresh and fresh_refresh != old_refresh)
                    )
                ):
                    _replace_token_dict(oauth_tokens, fresh)
                    return fresh_access, None
        # 400 and 401 are the token endpoint's refusals (RFC 6749 section 5.2). Providers differ
        # on the error code in the body; anything else, such as a timeout or 5xx, may pass.
        if isinstance(refresh_err, httpx.HTTPStatusError) and refresh_err.response.status_code in (400, 401):
            raise McpSignInRequired(current_access, old_refresh) from None
        return None, "Error: MCP server returned 401 Unauthorized and token refresh failed."

    refreshed_payload = build_refreshed_oauth_payload(new_tokens)
    if on_token_refresh is not None:
        try:
            persisted = await on_token_refresh(old_refresh, refreshed_payload)
        except Exception as persist_err:
            logger.warning(
                "[MCP OAuth] Persisting refreshed MCP tokens failed: %s",
                type(persist_err).__name__,
            )
            return None, "Error: MCP server returned 401 Unauthorized and token refresh could not be persisted."
        if isinstance(persisted, dict):
            persisted_access = persisted.get("access_token")
            if isinstance(persisted_access, str) and persisted_access:
                _replace_token_dict(oauth_tokens, persisted)
                return persisted_access, None
        return None, "Error: MCP server returned 401 Unauthorized and authorization was superseded."

    merged = merge_refreshed_oauth_tokens(oauth_tokens, refreshed_payload)
    _replace_token_dict(oauth_tokens, merged)
    return merged["access_token"], None


async def call_mcp_tool(
    server_url: str,
    tool_name: str,
    arguments: dict[str, Any],
    access_token: Optional[str] = None,
    oauth_tokens: Optional[dict[str, Any]] = None,
    transport: str = "streamable_http",
    *,
    uid: str,
    on_token_refresh: Optional[Callable[[str, dict[str, Any]], Awaitable[Optional[dict[str, Any]]]]] = None,
    reload_tokens: Optional[Callable[[], Awaitable[Optional[dict[str, Any]]]]] = None,
) -> str:
    """Call an MCP tool and return the text result.

    Supports both Streamable HTTP and SSE transports.
    If a 401 is received and oauth_tokens are available, attempts a token refresh and retries once.
    Raises McpAnswerLost when the call was sent but nobody knows whether it was carried out.
    """
    if transport == "sse":
        return await _call_mcp_tool_sse(
            server_url,
            tool_name,
            arguments,
            access_token,
            oauth_tokens,
            on_token_refresh=on_token_refresh,
            reload_tokens=reload_tokens,
            uid=uid,
        )

    return await _call_mcp_tool_http(
        server_url,
        tool_name,
        arguments,
        access_token,
        oauth_tokens,
        on_token_refresh=on_token_refresh,
        reload_tokens=reload_tokens,
        uid=uid,
    )


async def _call_mcp_tool_http(
    server_url: str,
    tool_name: str,
    arguments: dict[str, Any],
    access_token: Optional[str] = None,
    oauth_tokens: Optional[dict[str, Any]] = None,
    *,
    uid: str,
    on_token_refresh: Optional[Callable[[str, dict[str, Any]], Awaitable[Optional[dict[str, Any]]]]] = None,
    reload_tokens: Optional[Callable[[], Awaitable[Optional[dict[str, Any]]]]] = None,
) -> str:
    """Call an MCP tool via Streamable HTTP transport."""
    req = _jsonrpc_request(
        "tools/call",
        params={"name": tool_name, "arguments": arguments},
        req_id=3,
    )

    candidates = _resolve_mcp_url(server_url)
    last_error = None
    initial_oauth_access = oauth_tokens.get("access_token") if oauth_tokens else None
    initial_oauth_refresh = oauth_tokens.get("refresh_token") if oauth_tokens else None

    for url in candidates:
        try:
            session_id = await _initialize_session(url, access_token, uid=uid)
            resp = await _post_tool_call(url, req, access_token, session_id, uid=uid)
            break
        except PermissionError:
            effective_access_token, auth_error = await _recover_mcp_access_token(
                access_token,
                initial_oauth_access,
                initial_oauth_refresh,
                oauth_tokens,
                on_token_refresh=on_token_refresh,
                reload_tokens=reload_tokens,
                uid=uid,
            )
            if auth_error or not effective_access_token:
                return auth_error or "Error: MCP server returned 401 Unauthorized and token refresh failed."
            try:
                session_id = await _initialize_session(url, effective_access_token, uid=uid)
                resp = await _post_tool_call(url, req, effective_access_token, session_id, uid=uid)
                break
            except PermissionError:
                return "Error: MCP server returned 401 Unauthorized after token refresh."
            except (McpAnswerLost, DeliveryBlocked, DeliveryCheckUnavailable):
                raise
            except httpx.HTTPStatusError as e:
                if 300 <= e.response.status_code < 400:
                    raise
                return f"Error calling MCP tool: HTTP {e.response.status_code}"
            except Exception as e:
                return f"Error calling MCP tool: {type(e).__name__}"
        except (McpAnswerLost, DeliveryBlocked, DeliveryCheckUnavailable):
            raise  # another address must not get a call that may already have been carried out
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
            return f"Error calling MCP tool: {_failure(last_error)}"
        return "Error: Failed to connect to the MCP server"

    return _extract_tool_result(resp)


def _failure(error: Exception) -> str:
    """Whoever uses the app reads this. The text of an exception can hold the address of its server."""
    return f"HTTP {error.response.status_code}" if isinstance(error, httpx.HTTPStatusError) else type(error).__name__


async def _call_mcp_tool_sse(
    server_url: str,
    tool_name: str,
    arguments: dict[str, Any],
    access_token: Optional[str] = None,
    oauth_tokens: Optional[dict[str, Any]] = None,
    *,
    uid: str,
    on_token_refresh: Optional[Callable[[str, dict[str, Any]], Awaitable[Optional[dict[str, Any]]]]] = None,
    reload_tokens: Optional[Callable[[], Awaitable[Optional[dict[str, Any]]]]] = None,
) -> str:
    """Call an MCP tool via SSE transport."""
    initial_oauth_access = oauth_tokens.get("access_token") if oauth_tokens else None
    initial_oauth_refresh = oauth_tokens.get("refresh_token") if oauth_tokens else None
    try:
        resp = await _call_tool_via_sse(server_url, tool_name, arguments, access_token, uid=uid)
    except PermissionError:
        effective_access_token, auth_error = await _recover_mcp_access_token(
            access_token,
            initial_oauth_access,
            initial_oauth_refresh,
            oauth_tokens,
            on_token_refresh=on_token_refresh,
            reload_tokens=reload_tokens,
            uid=uid,
        )
        if auth_error or not effective_access_token:
            return auth_error or "Error: MCP server returned 401 Unauthorized and token refresh failed."
        try:
            resp = await _call_tool_via_sse(server_url, tool_name, arguments, effective_access_token, uid=uid)
        except PermissionError:
            return "Error: MCP server returned 401 Unauthorized after token refresh."
        except (McpAnswerLost, DeliveryBlocked, DeliveryCheckUnavailable):
            raise
        except httpx.HTTPStatusError as e:
            if 300 <= e.response.status_code < 400:
                raise
            return f"Error calling MCP tool via SSE: HTTP {e.response.status_code}"
        except Exception as e:
            return f"Error calling MCP tool via SSE: {type(e).__name__}"
    except (McpAnswerLost, DeliveryBlocked, DeliveryCheckUnavailable):
        raise
    except httpx.HTTPStatusError as e:
        if 300 <= e.response.status_code < 400:
            raise
        return f"Error calling MCP tool via SSE: {_failure(e)}"
    except Exception as e:
        return f"Error calling MCP tool via SSE: {_failure(e)}"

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
