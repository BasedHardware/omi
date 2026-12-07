"""Account binding for a standalone Omi plugin: backend-signed calls and the settings session.

Copied unchanged into every standalone plugin app that uses it, because each app
directory deploys on its own. ``plugins/test_omi_plugin_auth.py`` keeps the copies
identical. Wire contract: ``backend/docs/plugin-transport.md``; signer:
``backend/utils/plugin_transport.py``.

Configure the plugin with ``OMI_PLUGIN_APP_ID`` and ``OMI_PLUGIN_SIGNING_KEY`` (at
least 32 bytes), the same app ID and key the backend registers for this app in
``OMI_PLUGIN_TRANSPORT_JSON``.

* Backend calls (``/tools/*``, webhooks) carry ``X-Omi-Plugin-Authorization``: an
  HS256 token whose subject is the account and whose claims bind the request path,
  method and body digest. The account a route acts on must equal that subject.
* Browser pages opened from Omi carry ``omi_token`` (a short-lived setup grant for
  the account). A grant is used once per plugin process and starts an HttpOnly,
  SameSite=Lax session cookie;
  settings writes, disconnect and OAuth start require that session.
* OAuth ``state`` is a random value held in a signed, account-bound cookie for the
  browser that started the flow; the callback takes the account from that cookie,
  never from ``state`` or the query.

* Setup-status routes (``setup_completed_url``) answer only a ``status`` grant
  for the account (sent by the backend and the Omi app) or that account's session.

Fails closed: 503 when the plugin is not configured, 401 when a credential is
missing or does not match. There is no unsigned mode.
"""

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import time
from typing import Any, Optional, Tuple

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

ISSUER = "omi-plugin-transport/v1"
DELIVERY_HEADER = "X-Omi-Plugin-Authorization"
SESSION_COOKIE = "omi_plugin_session"
STATE_COOKIE = "omi_plugin_oauth_state"
SESSION_TTL_SECONDS = 24 * 60 * 60
STATE_TTL_SECONDS = 15 * 60
CLOCK_SKEW_SECONDS = 60

# Setup-grant IDs already used in this process, with their expiry. A grant starts
# at most one session; a reload of the same page is served by that session.
_used_grants: dict = {}


def _unauthorized() -> HTTPException:
    return HTTPException(status_code=401, detail="unauthorized")


def _config() -> Tuple[str, bytes]:
    app_id = os.getenv("OMI_PLUGIN_APP_ID", "").strip()
    key = os.getenv("OMI_PLUGIN_SIGNING_KEY", "").strip()
    if not app_id or len(key.encode("utf-8")) < 32:
        raise HTTPException(status_code=503, detail="omi plugin auth is not configured")
    return app_id, key.encode("utf-8")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode((value + "=" * (-len(value) % 4)).encode("ascii"))


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _same(left: str, right: str) -> bool:
    """Constant-time equality for any str (hmac.compare_digest rejects non-ASCII str)."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def _mac(key: bytes, purpose: str, *parts: str) -> str:
    message = "\n".join((purpose,) + parts).encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def verify_token(token: str, scope: str) -> dict:
    """Verify a backend-issued HS256 token for this app and return its claims."""
    app_id, key = _config()
    try:
        header_b64, payload_b64, signature_b64 = token.split(".")
        header = json.loads(_b64decode(header_b64))
        if not isinstance(header, dict) or header.get("alg") != "HS256":
            raise ValueError("unexpected algorithm")
        expected = hmac.new(key, f"{header_b64}.{payload_b64}".encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64decode(signature_b64)):
            raise ValueError("bad signature")
        claims = json.loads(_b64decode(payload_b64))
    except (ValueError, TypeError, UnicodeError, AttributeError):
        raise _unauthorized() from None
    if not isinstance(claims, dict):
        raise _unauthorized()
    now = time.time()
    audience = claims.get("aud")
    expires, issued = claims.get("exp"), claims.get("iat")
    if (
        claims.get("iss") != ISSUER
        or not (audience == app_id or (isinstance(audience, list) and app_id in audience))
        or claims.get("scope") != scope
        or not isinstance(claims.get("sub"), str)
        or not claims["sub"]
        or not claims.get("jti")
        or isinstance(expires, bool)
        or not isinstance(expires, (int, float))
        or expires <= now - CLOCK_SKEW_SECONDS
        or isinstance(issued, bool)
        or not isinstance(issued, (int, float))
        or issued > now + CLOCK_SKEW_SECONDS
    ):
        raise _unauthorized()
    return claims


def canonical_json(payload: Any) -> bytes:
    """The byte form the backend signs: sorted keys, compact separators, ASCII."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode(
        "utf-8"
    )


async def require_delivery(request: Request, uid: Optional[str], *, raw_body: bool = False) -> str:
    """Authenticate a backend call and return the account it acts on.

    ``uid`` is the account the route is about to use (from the body or the query).
    It must equal the signed subject; the signed path, method and body digest must
    match this request. ``raw_body`` hashes the raw bytes instead of canonical JSON.
    """
    _config()
    tokens = request.headers.getlist(DELIVERY_HEADER)
    if len(tokens) != 1 or not uid:
        raise _unauthorized()
    claims = verify_token(tokens[0], "delivery")
    body = await request.body()
    if raw_body:
        digest = hashlib.sha256(body).hexdigest()
    else:
        try:
            digest = hashlib.sha256(canonical_json(json.loads(body))).hexdigest()
        except (ValueError, TypeError, RecursionError, UnicodeError):
            raise _unauthorized() from None
    if (
        claims.get("path") != request.url.path
        or str(claims.get("method", "")).upper() != request.method.upper()
        or not _same(str(claims.get("sha256", "")), digest)
        or not _same(claims["sub"], uid)
    ):
        raise _unauthorized()
    return uid


async def require_tool_call(request: Request) -> dict:
    """Return the JSON body of an authenticated ``/tools/*`` call; its ``uid`` is the signed account."""
    try:
        body = await request.json()
    except (ValueError, UnicodeError):
        body = None
    if not isinstance(body, dict):
        _config()
        raise _unauthorized()
    uid = body.get("uid")
    await require_delivery(request, uid if isinstance(uid, str) else None)
    return body


# ---------------------------------------------------------------------------
# Browser session for the settings pages
# ---------------------------------------------------------------------------


def _session_value(key: bytes, uid: str, expires: int) -> str:
    encoded_uid = _b64encode(uid.encode("utf-8"))
    return f"{encoded_uid}.{expires}.{_mac(key, 'session', encoded_uid, str(expires))}"


def session_uid(request: Request) -> Optional[str]:
    """The account of a valid session cookie on this request, or None."""
    try:
        _, key = _config()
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
        uid = _b64decode(encoded_uid).decode("utf-8")
    except (ValueError, UnicodeError):
        return None
    return uid or None


def _consume_grant(claims: dict) -> bool:
    """True the first time this process sees the grant's ID."""
    now = time.time()
    for jti, expires in list(_used_grants.items()):
        if expires <= now:
            _used_grants.pop(jti, None)
    jti = str(claims["jti"])
    if jti in _used_grants:
        return False
    _used_grants[jti] = float(claims["exp"]) + CLOCK_SKEW_SECONDS
    return True


def page_account(request: Request, uid: Optional[str], omi_token: Optional[str] = None) -> Optional[str]:
    """The account a browser page may act on, or None.

    Accepts an unused ``omi_token`` setup grant for ``uid`` or an existing session
    for ``uid``. A bare uid never authorizes.
    """
    if not uid:
        return None
    _config()
    if omi_token:
        try:
            claims = verify_token(omi_token, "setup")
        except HTTPException:
            claims = None
        if claims is not None and _same(claims["sub"], uid) and _consume_grant(claims):
            return uid
    current = session_uid(request)
    if current is not None and _same(current, uid):
        return uid
    return None


def require_session(request: Request, uid: Optional[str]) -> str:
    """Reject a settings write that does not come from a signed-in session for ``uid``."""
    _config()
    current = session_uid(request)
    if not uid or current is None or not _same(current, uid):
        raise _unauthorized()
    return uid


def require_status(request: Request, uid: Optional[str]) -> str:
    """Authorize a setup-status read for ``uid``: its ``status`` grant or its session.

    The grant arrives as the ``omi_token`` query value and may be reused until it
    expires, because the Omi app polls the same status URL.
    """
    _config()
    if not uid:
        raise _unauthorized()
    tokens = request.query_params.getlist("omi_token")
    if len(tokens) == 1 and tokens[0]:
        try:
            claims = verify_token(tokens[0], "status")
        except HTTPException:
            claims = None
        if claims is not None and _same(claims["sub"], uid):
            return uid
    current = session_uid(request)
    if current is not None and _same(current, uid):
        return uid
    raise _unauthorized()


def start_session(response, uid: str):
    """Attach (or refresh) the session cookie for ``uid`` to ``response``."""
    _, key = _config()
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
    _, key = _config()
    state = state or secrets.token_urlsafe(32)
    expires = int(time.time()) + STATE_TTL_SECONDS
    encoded_uid = _b64encode(uid.encode("utf-8"))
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
        _, key = _config()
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
        uid = _b64decode(encoded_uid).decode("utf-8")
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
