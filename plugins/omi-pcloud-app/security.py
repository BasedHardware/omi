"""Verify backend-issued, account-bound grants; UID hints never authorize."""

import os

import jwt
from fastapi import HTTPException, Request

from plugin_transport_wire import (
    DELIVERY_HEADER,
    canonical_payload,
    check_delivery,
    check_launch,
    decode_token,
    single_header,
    verify_keyring,
)


def verification_config():
    app_id = os.getenv('OMI_PLUGIN_APP_ID', '').strip()
    try:
        if not app_id:
            raise ValueError('Missing plugin app ID')
        return app_id, verify_keyring(os.getenv('OMI_PLUGIN_VERIFY_KEYS', ''))
    except ValueError:
        raise HTTPException(status_code=503, detail='pCloud transport authentication is unavailable') from None


def verify(token: str, scope: str) -> dict:
    app_id, keys = verification_config()
    try:
        return decode_token(token, app_id, scope, keys)
    except (ValueError, jwt.PyJWTError):
        raise HTTPException(
            status_code=401, detail='This connection link is invalid or expired. Open it again from Omi.'
        ) from None


def verify_launch(request: Request, token: str, uid: str, scope: str) -> dict:
    claims = verify(token, scope)
    try:
        check_launch(request, token, uid, claims)
    except ValueError:
        raise HTTPException(status_code=401, detail='The grant does not match this pCloud settings URL') from None
    return claims


def verify_delivery(request: Request, payload: dict, uid: str) -> dict:
    try:
        token = single_header(request, DELIVERY_HEADER)
        if not token:
            raise ValueError('Missing delivery credential')
        claims = verify(token, 'delivery')
        check_delivery(request, claims, uid, canonical_payload(payload))
    except (ValueError, TypeError, RecursionError):
        raise HTTPException(status_code=401, detail='The backup delivery identity or content did not match.') from None
    return claims
