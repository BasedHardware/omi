"""Authenticate Zapier's short-lived Omi grants and revocable connection credentials."""

import hashlib
import hmac
import logging
import os

import jwt
from fastapi import HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from redis.exceptions import RedisError

from db import get_zapier_connection, r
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

CSRF_COOKIE = '__Host-omi_zapier_setup'
CONNECTION_PREFIX = 'oz2:'
logger = logging.getLogger(__name__)


def _unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail='Zapier transport is unavailable')


def _unauthorized() -> HTTPException:
    return HTTPException(status_code=401, detail='Invalid, expired, or revoked Zapier credential')


def _enforce() -> bool:
    mode = os.getenv('OMI_ZAPIER_AUTH_MODE', 'transition')
    if mode not in ('transition', 'enforce'):
        raise _unavailable()
    return mode == 'enforce'


def _transport():
    enforce = _enforce()
    app_id = os.getenv('OMI_PLUGIN_APP_ID', '').strip()
    zapier_id = os.getenv('OMI_ZAPIER_APP_ID', '').strip()
    if app_id and zapier_id and app_id != zapier_id:
        raise _unavailable()
    raw_keys = os.getenv('OMI_PLUGIN_VERIFY_KEYS', '')
    if not raw_keys and not enforce:
        return None
    try:
        if not (zapier_id or app_id):
            raise ValueError('Missing Zapier app ID')
        return zapier_id or app_id, verify_keyring(raw_keys)
    except ValueError:
        raise _unavailable() from None


def _legacy_uid(uid: str, slot: bytes | None = None) -> str:
    if _enforce() or (slot and slot.startswith(CONNECTION_PREFIX.encode())):
        raise _unauthorized()
    if not uid:
        raise HTTPException(status_code=400, detail='UID is required')
    logger.warning('zapier_unsigned_request_count=1')
    return uid


def _verify(token: str, scope: str, transport) -> dict:
    if transport is None:
        raise _unavailable()
    try:
        app_id, keys = transport
        return decode_token(token, app_id, scope, keys)
    except (ValueError, jwt.PyJWTError):
        raise _unauthorized() from None


def launch_uid(request: Request, uid: str, omi_token: str, scope: str = 'setup') -> str:
    transport = _transport()
    try:
        request_target(request)
        claims = _verify(omi_token, scope, transport)
        check_launch(request, omi_token, uid, claims)
    except ValueError:
        raise _unauthorized() from None
    return claims['sub']


def setup_form_binding(token: str, csrf: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest() + '.' + csrf


def setup_form_claims(request: Request, uid: str, token: str, csrf: str) -> dict:
    claims = _verify(token, 'setup', _transport())
    cookie = request.cookies.get(CSRF_COOKIE, '')
    if claims['sub'] != uid or not csrf or not hmac.compare_digest(
        cookie.encode(), setup_form_binding(token, csrf).encode()
    ):
        raise _unauthorized()
    return claims


def setup_form_uid(request: Request, uid: str, token: str, csrf: str) -> str:
    return setup_form_claims(request, uid, token, csrf)['sub']


def consume_setup_nonce(claims: dict) -> None:
    ttl = nonce_ttl(claims)
    if ttl <= 0:
        raise _unauthorized()
    try:
        consumed = r.set(nonce_key(claims), '1', nx=True, ex=ttl)
    except RedisError:
        raise _unavailable() from None
    if not consumed:
        raise _unauthorized()


def connection_uid(token: str) -> str:
    """Read the opaque token's lookup hint. The Redis digest is its authority."""
    try:
        version, encoded_uid, secret = token.split('.')
        uid_bytes = decode_base64url(encoded_uid)
        if version != 'oz2' or encoded_uid != b64encode(uid_bytes) or secret != b64encode(decode_key(secret)):
            raise ValueError('Malformed connection credential')
        return uid_bytes.decode('utf-8')
    except (ValueError, UnicodeError):
        raise _unauthorized() from None


def connection_digest(token: str) -> str:
    return CONNECTION_PREFIX + hashlib.sha256(token.encode()).hexdigest()


def connection_slot(uid: str) -> tuple[bytes | None, bytes | None]:
    try:
        return get_zapier_connection(uid)
    except RedisError:
        raise _unavailable() from None


def zapier_api_uid(request: Request, uid: str = '') -> str:
    _transport()
    try:
        _, pairs = request_target(request)
        query_uid = dict(pairs).get('uid')
        header_uid = single_header(request, 'X-UID')
        authorization = single_header(request, 'Authorization') or ''
        scheme, _, bearer = authorization.partition(' ')
    except ValueError:
        raise _unauthorized() from None

    opaque = any(part.lower().startswith('oz2') for part in authorization.split())
    if opaque:
        if scheme.lower() != 'bearer':
            raise _unauthorized()
        subject = connection_uid(bearer)
        if any(hint is not None and hint != subject for hint in (query_uid, header_uid)):
            raise _unauthorized()
        status, slot = connection_slot(subject)
        if status != b'enabled' or not slot or not hmac.compare_digest(slot, connection_digest(bearer).encode()):
            raise _unauthorized()
        return subject

    if not uid or (header_uid is not None and header_uid != uid):
        raise _unauthorized()
    status, slot = connection_slot(uid)
    if status != b'enabled':
        raise _unauthorized()
    return _legacy_uid(uid, slot)


def transport_health() -> dict:
    if _transport() is None:
        raise _unavailable()
    try:
        r.ping()
    except RedisError:
        raise _unavailable() from None
    return {}


def _consume_delivery(claims: dict) -> None:
    ttl = nonce_ttl(claims)
    if ttl <= 0:
        raise _unauthorized()
    try:
        consumed = r.set(nonce_key(claims), '1', nx=True, ex=ttl)
    except RedisError:
        raise _unavailable() from None
    if not consumed:
        raise _unauthorized()


async def delivery_uid(request: Request, uid: str = '') -> str:
    transport = _transport()
    if transport is None:
        raise _unavailable()
    try:
        signature = single_header(request, DELIVERY_HEADER)
        if not signature or not uid:
            raise ValueError('Missing signature or account')
        claims = _verify(signature, 'delivery', transport)
        payload = await request.json()
        check_delivery(request, claims, uid, canonical_payload(payload))
    except (ValueError, TypeError, RecursionError):
        raise _unauthorized() from None
    await run_in_threadpool(_consume_delivery, claims)
    return uid
