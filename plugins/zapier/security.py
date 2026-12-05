"""Verify the Omi backend's Zapier transport credentials."""

import hashlib
import json
import logging
import os

import jwt
from fastapi import HTTPException, Request

from db import get_zapier_connection_id

ISSUER = 'omi-plugin-transport/v1'
CONNECTION_SCOPE = 'zapier-connection'
DELIVERY_HEADER = 'X-Omi-Plugin-Authorization'
logger = logging.getLogger(__name__)


def _enforce() -> bool:
    mode = os.getenv('OMI_ZAPIER_AUTH_MODE', 'transition')
    if mode not in ('transition', 'enforce'):
        raise HTTPException(status_code=503, detail='Zapier transport is unavailable')
    return mode == 'enforce'


def _transport() -> tuple[str, str] | None:
    enforce = _enforce()
    key = os.getenv('OMI_PLUGIN_SIGNING_KEY', '')
    app_id = os.getenv('OMI_ZAPIER_APP_ID', '')
    if len(key.encode()) >= 32 and app_id:
        return app_id, key
    if enforce:
        raise HTTPException(status_code=503, detail='Zapier transport is unavailable')
    return None


def _legacy_uid(uid: str) -> str:
    if _enforce():
        raise HTTPException(status_code=401, detail='A Zapier credential is required')
    if not uid:
        raise HTTPException(status_code=400, detail='UID is required')
    logger.warning('zapier_unsigned_request_count=1')
    return uid


def _verify(token: str, scope: str, transport: tuple[str, str] | None) -> dict:
    if transport is None:
        raise HTTPException(status_code=503, detail='Zapier transport is unavailable')
    app_id, key = transport
    required = ['iat', 'sub', 'jti', 'scope']
    if scope != CONNECTION_SCOPE:
        required.append('exp')
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=['HS256'],
            audience=app_id,
            issuer=ISSUER,
            options={'require': required},
        )
    except (ValueError, jwt.PyJWTError):
        raise HTTPException(status_code=401, detail='Invalid or expired Zapier credential') from None

    if claims['scope'] != scope or not isinstance(claims['sub'], str) or not claims['sub']:
        raise HTTPException(status_code=401, detail='Invalid Zapier credential scope or subject')
    return claims


def _subject(claims: dict, uid: str) -> str:
    if uid and claims['sub'] != uid:
        raise HTTPException(status_code=401, detail='Zapier credential does not match this request')
    return claims['sub']


def launch_uid(uid: str, omi_token: str, scope: str = 'setup') -> str:
    transport = _transport()
    if not omi_token:
        return _legacy_uid(uid)
    claims = _verify(omi_token, scope, transport)
    if not uid:
        raise HTTPException(status_code=401, detail='Zapier setup account is required')
    return _subject(claims, uid)


def connection_claims(token: str) -> dict:
    return _verify(token, CONNECTION_SCOPE, _transport())


def zapier_api_uid(request: Request, uid: str = '') -> str:
    transport = _transport()
    scheme, _, bearer = request.headers.get('Authorization', '').partition(' ')
    if transport is None or scheme.lower() != 'bearer' or not bearer:
        return _legacy_uid(uid)
    try:
        claims = _verify(bearer, CONNECTION_SCOPE, transport)
    except HTTPException as exc:
        if exc.status_code != 401 or _enforce():
            raise
        return _legacy_uid(uid)

    subject = _subject(claims, uid)
    if get_zapier_connection_id(subject) != claims['jti']:
        raise HTTPException(status_code=401, detail='Zapier connection has been revoked')
    return subject


def transport_health() -> dict:
    _transport()
    return {}


async def delivery_uid(request: Request, uid: str = '') -> str:
    transport = _transport()
    signatures = request.headers.getlist(DELIVERY_HEADER)
    if not signatures:
        return _legacy_uid(uid)
    if len(signatures) != 1:
        raise HTTPException(status_code=401, detail='Expected one Zapier delivery signature')
    claims = _verify(signatures[0], 'delivery', transport)
    subject = _subject(claims, uid)
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError('Expected a JSON object')
        canonical = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
    except (ValueError, RecursionError):
        raise HTTPException(status_code=422, detail='Invalid Zapier delivery payload') from None

    if (
        claims.get('path') != request.url.path
        or claims.get('method') != request.method
        or claims.get('sha256') != hashlib.sha256(canonical.encode()).hexdigest()
    ):
        raise HTTPException(status_code=401, detail='Zapier delivery signature does not match this request')
    return subject
