"""Verify Plugin Transport v2 delivery credentials for the Notion CRM webhook."""

import asyncio
import logging
import os

logger = logging.getLogger(__name__)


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


def _transport():
    enforce = _enforce()
    app_id = os.getenv('OMI_NOTION_CRM_APP_ID', '').strip()
    raw_keys = os.getenv('OMI_PLUGIN_VERIFY_KEYS', '')
    if not enforce and (not app_id or not raw_keys):
        return None
    try:
        if not app_id:
            raise ValueError('Missing Notion CRM app ID')
        from plugin_transport_wire import verify_keyring

        return app_id, verify_keyring(raw_keys)
    except ValueError:
        raise _unavailable() from None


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
