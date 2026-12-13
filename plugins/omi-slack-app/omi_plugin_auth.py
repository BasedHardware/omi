"""V2 account binding for standalone Omi plugins, copied into each deployment root."""

import asyncio
import hashlib
import hmac
import html
import json
import os
import secrets
import sqlite3
import time
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from typing import Optional

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

from plugin_transport_wire import (
    DELIVERY_HEADER,
    b64encode,
    canonical_payload,
    check_delivery,
    check_launch,
    decode_base64url,
    decode_key,
    decode_token,
    nonce_key,
    nonce_ttl,
    request_target,
    single_header,
    verify_keyring,
)

SESSION_COOKIE = "omi_plugin_session"
STATE_COOKIE = "omi_plugin_oauth_state"
SESSION_TTL_SECONDS = 24 * 60 * 60
STATE_TTL_SECONDS = 15 * 60


def _unauthorized() -> HTTPException:
    return HTTPException(status_code=401, detail="unauthorized")


def _unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail="Omi plugin authentication is unavailable")


def _verification_config():
    app_id = os.getenv("OMI_PLUGIN_APP_ID", "").strip()
    try:
        if not app_id:
            raise ValueError("Missing app ID")
        return app_id, verify_keyring(os.getenv("OMI_PLUGIN_VERIFY_KEYS", ""))
    except ValueError:
        raise _unavailable() from None


def _cookie_secret() -> bytes:
    try:
        return decode_key(os.getenv("OMI_PLUGIN_COOKIE_SECRET", ""))
    except ValueError:
        raise _unavailable() from None


def _same(left: str, right: str) -> bool:
    """Constant-time equality for Unicode account IDs."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def _mac(key: bytes, purpose: str, *parts: str) -> str:
    message = "\n".join((purpose,) + parts).encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def verify_token(token: str, scope: str) -> dict:
    import jwt

    app_id, keys = _verification_config()
    try:
        return decode_token(token, app_id, scope, keys)
    except (ValueError, jwt.PyJWTError):
        raise _unauthorized() from None


@lru_cache(maxsize=2)
def _redis_client(url: str):
    from redis import Redis

    return Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)


def _replay_config() -> tuple[str, str]:
    url = os.getenv("OMI_PLUGIN_REPLAY_REDIS_URL", "")
    path = os.getenv("OMI_PLUGIN_REPLAY_DB_PATH", "")
    if bool(url) == bool(path) or (path and not Path(path).is_absolute()):
        raise _unavailable()
    return url, path


def _sqlite(path: str) -> sqlite3.Connection:
    # The deployment supplies the persistent volume and directory.
    return sqlite3.connect(path, timeout=2)


def _ensure_nonce_table(connection: sqlite3.Connection):
    connection.execute(
        "CREATE TABLE IF NOT EXISTS omi_plugin_nonces (nonce TEXT PRIMARY KEY, expires INTEGER NOT NULL)"
    )


def auth_ready() -> None:
    from redis.exceptions import RedisError

    _verification_config()
    _cookie_secret()
    url, path = _replay_config()
    try:
        if url:
            _redis_client(url).ping()
        else:
            with closing(_sqlite(path)) as connection, connection:
                _ensure_nonce_table(connection)
    except (OSError, ValueError, RedisError, sqlite3.Error):
        raise _unavailable() from None


def _consume_nonce(claims: dict) -> bool:
    from redis.exceptions import RedisError

    url, path = _replay_config()
    ttl = nonce_ttl(claims)
    if ttl <= 0:
        return False
    key = nonce_key(claims)
    try:
        if url:
            return bool(_redis_client(url).set(key, "1", nx=True, ex=ttl))
        with closing(_sqlite(path)) as connection, connection:
            _ensure_nonce_table(connection)
            now = int(time.time())
            connection.execute("DELETE FROM omi_plugin_nonces WHERE expires <= ?", (now,))
            cursor = connection.execute(
                "INSERT OR IGNORE INTO omi_plugin_nonces VALUES (?, ?)", (key, now + ttl + 1)
            )
            return cursor.rowcount == 1
    except (OSError, ValueError, RedisError, sqlite3.Error):
        raise _unavailable() from None


async def require_delivery(request: Request, uid: str | None, *, raw_body: bool = False) -> str:
    """Verify the actual request and claim its nonce before the route can act."""
    _verification_config()
    _cookie_secret()
    try:
        token = single_header(request, DELIVERY_HEADER)
        if not token or not uid:
            raise ValueError("Missing delivery credential or account")
        claims = verify_token(token, "delivery")
        body = await request.body()
        if request.method == "GET":
            if body:
                raise ValueError("GET delivery must have an empty body")
        elif not raw_body:
            body = canonical_payload(json.loads(body))
        check_delivery(request, claims, uid, body)
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise _unauthorized() from None
    if not await asyncio.to_thread(_consume_nonce, claims):
        raise _unauthorized()
    return uid


async def require_tool_call(request: Request) -> dict:
    """Return the authenticated JSON body or GET query for a tool call."""
    if request.method == "GET":
        body = _request_query(request)
    else:
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            body = None
    if not isinstance(body, dict):
        _verification_config()
        raise _unauthorized()
    uid = body.get("uid")
    await require_delivery(request, uid if isinstance(uid, str) else None)
    return body


# ---------------------------------------------------------------------------
# Browser session for the settings pages
# ---------------------------------------------------------------------------


def _session_value(key: bytes, uid: str, expires: int) -> str:
    encoded_uid = b64encode(uid.encode("utf-8"))
    return f"{encoded_uid}.{expires}.{_mac(key, 'session', encoded_uid, str(expires))}"


def session_uid(request: Request) -> Optional[str]:
    """The account of a valid session cookie on this request, or None."""
    try:
        key = _cookie_secret()
    except HTTPException:
        return None
    cookie = request.cookies.get(SESSION_COOKIE)
    if not isinstance(cookie, str):
        return None
    parts = cookie.split(".")
    if len(parts) != 3 or not (parts[1].isascii() and parts[1].isdigit()):
        return None
    encoded_uid, expires, signature = parts
    if not _same(signature, _mac(key, "session", encoded_uid, expires)):
        return None
    if int(expires) <= time.time():
        return None
    try:
        uid = decode_base64url(encoded_uid).decode("utf-8")
    except (ValueError, UnicodeError):
        return None
    return uid or None


def _request_query(request: Request) -> dict:
    try:
        _, pairs = request_target(request)
        return dict(pairs)
    except (ValueError, UnicodeError):
        raise _unauthorized() from None


def _launch_claims(request: Request, token: str, uid: str, scope: str) -> dict | None:
    try:
        claims = verify_token(token, scope)
        check_launch(request, token, uid, claims)
        return claims
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
    except ValueError:
        pass
    return None


def page_account(request: Request, uid: str | None, omi_token: str | None = None) -> str | None:
    """Establish a session once per grant, or reuse the browser's same-account session."""
    _verification_config()
    _cookie_secret()
    query = _request_query(request)
    if not uid:
        return None
    current = session_uid(request)
    same_session = current is not None and _same(current, uid)
    token = query.get('omi_token')
    if token:
        if token == omi_token:
            claims = _launch_claims(request, token, uid, 'setup')
            if claims is not None and (_consume_nonce(claims) or same_session):
                return uid
        return uid if same_session else None
    if same_session:
        return uid
    return None


def require_session(request: Request, uid: str | None) -> str:
    """Authorize a settings write for the signed-in account."""
    _verification_config()
    _cookie_secret()
    current = session_uid(request)
    if not uid or current is None or not _same(current, uid):
        raise _unauthorized()
    return uid


def require_status(request: Request, uid: str | None) -> str:
    """Authorize polling with a reusable status grant or a same-account session."""
    _verification_config()
    _cookie_secret()
    query = _request_query(request)
    if not uid:
        raise _unauthorized()
    token = query.get('omi_token')
    if token and _launch_claims(request, token, uid, 'status') is not None:
        return uid
    current = session_uid(request)
    if current is not None and _same(current, uid):
        return uid
    raise _unauthorized()


def start_session(response, uid: str):
    """Attach (or refresh) the session cookie for ``uid`` to ``response``."""
    key = _cookie_secret()
    expires = int(time.time()) + SESSION_TTL_SECONDS
    response.set_cookie(
        SESSION_COOKIE,
        _session_value(key, uid, expires),
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return response


def signin_required_page(app_name: str) -> HTMLResponse:
    name = html.escape(app_name)
    return HTMLResponse(
        status_code=401,
        content=(
            '<html><head><meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{name}</title></head><body style=\"font-family: sans-serif; padding: 24px;\">"
            f"<h2>Open {name} settings from the Omi app</h2>"
            "<p>This link has expired or was not opened from your signed-in Omi app. "
            "Open the app's settings in Omi again to continue.</p></body></html>"
        ),
    )


# ---------------------------------------------------------------------------
# OAuth state
# ---------------------------------------------------------------------------


def start_oauth(response, uid: str, state: Optional[str] = None) -> str:
    """Bind a fresh random OAuth ``state`` to ``uid`` in this browser and return it.

    Pass ``state`` only when the provider flow needs a value generated elsewhere;
    it must itself be random.
    """
    key = _cookie_secret()
    state = state or secrets.token_urlsafe(32)
    expires = int(time.time()) + STATE_TTL_SECONDS
    encoded_uid = b64encode(uid.encode("utf-8"))
    value = f"{encoded_uid}.{expires}.{_mac(key, 'oauth-state', encoded_uid, str(expires), state)}"
    response.set_cookie(
        STATE_COOKIE,
        value,
        max_age=STATE_TTL_SECONDS,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return state


def finish_oauth(request: Request, state: Optional[str]) -> Optional[str]:
    """The account that started this browser's OAuth flow with ``state``, or None."""
    try:
        key = _cookie_secret()
    except HTTPException:
        return None
    cookie = request.cookies.get(STATE_COOKIE)
    if not state or not isinstance(cookie, str):
        return None
    parts = cookie.split(".")
    if len(parts) != 3 or not (parts[1].isascii() and parts[1].isdigit()):
        return None
    encoded_uid, expires, signature = parts
    if not _same(signature, _mac(key, "oauth-state", encoded_uid, expires, state)):
        return None
    if int(expires) <= time.time():
        return None
    try:
        uid = decode_base64url(encoded_uid).decode("utf-8")
    except (ValueError, UnicodeError):
        return None
    return uid or None


def clear_oauth(response):
    response.delete_cookie(STATE_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return response


# ---------------------------------------------------------------------------
# FastAPI dependencies for backend-called routes
# ---------------------------------------------------------------------------


async def require_query_delivery(request: Request) -> str:
    """Dependency for a signed JSON webhook whose account is the ``uid`` query value."""
    return await require_delivery(request, request.query_params.get("uid"))


async def require_query_raw_delivery(request: Request) -> str:
    """Dependency for a signed raw-bytes webhook (realtime audio) keyed by the ``uid`` query value."""
    return await require_delivery(request, request.query_params.get("uid"), raw_body=True)
