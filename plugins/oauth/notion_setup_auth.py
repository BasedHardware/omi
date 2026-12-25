"""Prove who opens the Notion CRM setup and status links, and that one browser finishes what it started.

The backend signs both links for the signed-in account (Plugin Transport v2). There is no
unsigned mode: register the app with the backend before deploying this check.
"""

import math
import os
import re
import secrets
import time

import jwt
from cryptography.exceptions import InvalidSignature
from fastapi import HTTPException, Request
from redis.exceptions import RedisError

import db
from plugin_transport_wire import CLOCK_SKEW_SECONDS, check_launch, decode_token, nonce_key, verify_keyring

BROWSER_COOKIE = '__Host-omi_notion_setup'
BROWSER_COOKIE_SECONDS = 3600
# Everything started from one signed link ends this long after the backend issued it.
SETUP_SECONDS = 1800


def _unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail='Notion setup is unavailable')


def launch_claims(request: Request, uid: str, omi_token: str, scope: str) -> dict | None:
    """The claims of a link the backend signed for this account and address, else None."""
    try:
        app_id = os.getenv('OMI_NOTION_CRM_APP_ID', '').strip()
        if not app_id:
            raise ValueError('Missing Notion CRM app ID')
        keys = verify_keyring(os.getenv('OMI_PLUGIN_VERIFY_KEYS', ''))
    except ValueError:
        raise _unavailable() from None
    try:
        claims = decode_token(omi_token, app_id, scope, keys)
        check_launch(request, omi_token, uid, claims)
    except (ValueError, jwt.PyJWTError):
        return None
    return claims


def refuse_missing_key(omi_token: str) -> None:
    """503 for a whole, unexpired proof that no key here verifies: the backend signs with a key we lack."""
    if not re.fullmatch(r'[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+){2}', omi_token):
        return  # No proof, or one garbled by phone builds before Sep 20 2026.
    try:
        proof = jwt.decode_complete(omi_token, options={'verify_signature': False})
    except jwt.PyJWTError:
        return
    expires = proof['payload'].get('exp')
    if type(expires) is not int or expires <= time.time() - CLOCK_SKEW_SECONDS:
        return
    key = verify_keyring(os.getenv('OMI_PLUGIN_VERIFY_KEYS', '')).get(proof['header'].get('kid'))
    if key is None:
        raise _unavailable()
    try:
        key.verify(proof['signature'], omi_token.rpartition('.')[0].encode())
    except InvalidSignature:
        raise _unavailable() from None


def grant_of(claims: dict) -> dict:
    """What the OAuth state keeps of a setup link: how to spend it, and when everything it started ends."""
    return {'nonce': nonce_key(claims), 'deadline': claims['iat'] + SETUP_SECONDS}


def seconds_left(grant: dict) -> int:
    return math.ceil(grant['deadline'] - time.time())


def spend_grant(grant: dict) -> bool:
    """Spend a setup link on its first saved connection. False when it was already used or its time is up."""
    left = seconds_left(grant)
    if left <= 0:
        return False
    try:
        return bool(db.r.set(grant['nonce'], '1', nx=True, ex=left))
    except RedisError:
        raise _unavailable() from None


def browser_secret(request: Request) -> str:
    """This browser's setup secret. It is kept across tabs, since setup may be opened twice."""
    return request.cookies.get(BROWSER_COOKIE) or secrets.token_urlsafe(32)


def remember_browser(response, browser: str) -> None:
    # Lax, not strict: Notion sends the browser back here from its own site.
    response.set_cookie(
        BROWSER_COOKIE,
        browser,
        max_age=BROWSER_COOKIE_SECONDS,
        path='/',
        secure=True,
        httponly=True,
        samesite='lax',
    )
