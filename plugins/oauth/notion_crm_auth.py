"""Verify Plugin Transport v2 credentials and browser sessions for Notion CRM.

Two separate callers are bound here:

* backend deliveries to the conversation webhook, verified with the app's
  ``delivery`` credential and a single-use nonce in the shared Redis;
* browsers opening the Notion CRM setup flow, authenticated with a signed
  ``setup`` launch grant or an existing browser session cookie.
"""

import asyncio
import hashlib
import hmac
import html
import logging
import os
import secrets
import time

logger = logging.getLogger(__name__)

APP_ID = 'notion-crm'  # The app's id in Omi, which the backend signs deliveries for.
SESSION_COOKIE = 'omi_notion_crm_session'
STATE_COOKIE = 'omi_notion_crm_oauth_state'
SESSION_TTL_SECONDS = 24 * 60 * 60
STATE_TTL_SECONDS = 10 * 60


def _unavailable():
    from fastapi import HTTPException

    return HTTPException(status_code=503, detail='Notion CRM transport is unavailable')


def _unauthorized():
    from fastapi import HTTPException

    return HTTPException(status_code=401, detail='Invalid, expired, or revoked Notion CRM credential')


def _enforce() -> bool:
    mode = os.getenv('OMI_NOTION_CRM_AUTH_MODE', 'transition')
    if mode not in ('transition', 'enforce'):
        raise _unavailable()
    return mode == 'enforce'


def _verification_config():
    raw_keys = os.getenv('OMI_PLUGIN_VERIFY_KEYS', '')
    try:
        from plugin_transport_wire import verify_keyring

        return APP_ID, verify_keyring(raw_keys)
    except ValueError:
        raise _unavailable() from None


def _transport():
    enforce = _enforce()
    raw_keys = os.getenv('OMI_PLUGIN_VERIFY_KEYS', '')
    if not enforce and not raw_keys:
        return None
    return _verification_config()


def _cookie_secret() -> bytes:
    raw = os.getenv('OMI_PLUGIN_COOKIE_SECRET', '')
    if raw:
        try:
            from plugin_transport_wire import decode_key

            return decode_key(raw)
        except ValueError:
            raise _unavailable() from None
    try:
        try:
            from .client import get_notion
        except ImportError:
            from oauth.client import get_notion

        secret = get_notion().oauth_client_secret or ''
    except Exception:
        secret = ''
    if not secret:
        raise _unavailable()
    return secret.encode('utf-8')


def _same(left: str, right: str) -> bool:
    """Constant-time equality for Unicode account IDs."""
    return hmac.compare_digest(left.encode('utf-8'), right.encode('utf-8'))


def _mac(key: bytes, purpose: str, *parts: str) -> str:
    message = "\n".join((purpose,) + parts).encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def verify_token(token: str, scope: str) -> dict:
    import jwt
    from plugin_transport_wire import decode_token

    _, keys = _verification_config()
    try:
        return decode_token(token, APP_ID, scope, keys)
    except (ValueError, jwt.PyJWTError):
        raise _unauthorized() from None


def _consume_browser_nonce(claims: dict) -> bool:
    from redis.exceptions import RedisError
    from plugin_transport_wire import nonce_key, nonce_ttl

    ttl = nonce_ttl(claims)
    if ttl <= 0:
        return False
    try:
        import db

        return bool(db.r.set(nonce_key(claims), '1', nx=True, ex=ttl))
    except (OSError, ValueError, RedisError):
        raise _unavailable() from None


def _request_query(request) -> dict:
    try:
        from plugin_transport_wire import request_target

        _, pairs = request_target(request)
        return dict(pairs)
    except (ValueError, UnicodeError):
        raise _unauthorized() from None


def _session_value(key: bytes, uid: str, expires: int) -> str:
    from plugin_transport_wire import b64encode

    encoded_uid = b64encode(uid.encode("utf-8"))
    return f"{encoded_uid}.{expires}.{_mac(key, 'session', encoded_uid, str(expires))}"


def session_uid(request) -> str | None:
    """The account of a valid session cookie on this request, or None."""
    try:
        key = _cookie_secret()
    except Exception:
        return None
    cookies = getattr(request, "cookies", None)
    if not hasattr(cookies, "get"):
        return None
    cookie = cookies.get(SESSION_COOKIE)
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
        from plugin_transport_wire import decode_base64url

        uid = decode_base64url(encoded_uid).decode("utf-8")
    except (ValueError, UnicodeError):
        return None
    return uid or None


def _launch_claims(request, token: str, uid: str, scope: str) -> dict | None:
    from fastapi import HTTPException
    from plugin_transport_wire import check_launch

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


def page_account(request, uid: str | None, omi_token: str | None = None) -> str | None:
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
            if claims is not None and (_consume_browser_nonce(claims) or same_session):
                return uid
        return uid if same_session else None
    if same_session:
        return uid
    return None


def require_session(request, uid: str | None) -> str:
    """Authorize a settings write for the signed-in account."""
    _verification_config()
    _cookie_secret()
    current = session_uid(request)
    if not uid or current is None or not _same(current, uid):
        raise _unauthorized()
    return uid


def require_status(request, uid: str | None) -> str:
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


def signin_required_page(app_name: str):
    from fastapi.responses import HTMLResponse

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


def start_oauth(response, uid: str, state: str | None = None) -> str:
    """Bind a fresh random OAuth ``state`` to ``uid`` and this browser."""
    key = _cookie_secret()
    state = state or secrets.token_urlsafe(32)
    expires = int(time.time()) + STATE_TTL_SECONDS
    from plugin_transport_wire import b64encode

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


def finish_oauth(request, state: str | None) -> str | None:
    """The account that started this browser's OAuth flow with ``state``, or None."""
    try:
        key = _cookie_secret()
    except Exception:
        return None
    cookies = getattr(request, "cookies", None)
    if not hasattr(cookies, "get"):
        return None
    cookie = cookies.get(STATE_COOKIE)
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
        from plugin_transport_wire import decode_base64url

        uid = decode_base64url(encoded_uid).decode("utf-8")
    except (ValueError, UnicodeError):
        return None
    return uid or None


def _legacy_uid(uid: str) -> str:
    if _enforce():
        raise _unauthorized()
    if not uid:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail='UID is required')
    logger.warning('notion_crm_unsigned_request_count=1')
    return uid


def _verify(request, token: str, transport, uid: str, payload) -> tuple[str, dict]:
    import jwt
    from plugin_transport_wire import canonical_payload, check_delivery, decode_token

    try:
        app_id, keys = transport
        claims = decode_token(token, app_id, 'delivery', keys)
        subject = claims['sub']
        if uid and uid != subject:
            raise ValueError('Notion CRM account does not match credential')
        check_delivery(request, claims, subject, canonical_payload(payload))
        return subject, claims
    except (ValueError, TypeError, RecursionError, UnicodeError, jwt.PyJWTError):
        raise _unauthorized() from None


def _consume_nonce(claims: dict) -> None:
    from redis.exceptions import RedisError
    from plugin_transport_wire import nonce_key, nonce_ttl

    ttl = nonce_ttl(claims)
    if ttl <= 0:
        raise _unauthorized()
    try:
        import db

        consumed = db.r.set(nonce_key(claims), '1', nx=True, ex=ttl)
    except (OSError, ValueError, RedisError):
        raise _unavailable() from None
    if not consumed:
        raise _unauthorized()


async def delivery_uid(request, uid: str = '') -> str:
    """Return the account bound to a verified delivery credential.

    Transition accepts an unsigned legacy request and counts it. Enforce requires
    the transport credential; a supplied credential is always verified.
    """
    transport = _transport()
    try:
        from plugin_transport_wire import DELIVERY_HEADER, single_header

        signature = single_header(request, DELIVERY_HEADER)
    except ValueError:
        raise _unauthorized() from None
    if transport is None:
        if signature is not None:
            raise _unavailable()
        return _legacy_uid(uid)
    if signature is None:
        return _legacy_uid(uid)
    if not signature:
        raise _unauthorized()
    try:
        payload = await request.json()
    except (ValueError, TypeError, UnicodeError):
        raise _unauthorized() from None
    subject, claims = _verify(request, signature, transport, uid, payload)
    await asyncio.to_thread(_consume_nonce, claims)
    return subject


same_uid = _same
