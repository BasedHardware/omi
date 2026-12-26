"""Prove who opens the Notion CRM setup and status links, and that one browser finishes what it started.

The backend signs both links for the signed-in account (Plugin Transport v2). There is no
unsigned mode: register the app with the backend before deploying this check.
"""

import hashlib
import math
import re
import secrets
import time

import jwt
from cryptography.exceptions import InvalidSignature
from fastapi import HTTPException, Request
from redis.exceptions import RedisError

from plugin_transport_wire import CLOCK_SKEW_SECONDS, check_launch, decode_token, nonce_key

from .notion_crm_auth import APP_ID, claim_nonce, verification_keys

BROWSER_COOKIE = '__Host-omi_notion_setup'
BROWSER_COOKIE_SECONDS = 3600
# Everything started from one signed link ends this long after the backend issued it.
SETUP_SECONDS = 1800


def _unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail='Notion setup is unavailable')


def launch_claims(request: Request, uid: str, omi_token: str, scope: str) -> dict | None:
    """The claims of a link the backend signed for this account and address, else None."""
    keys = verification_keys()
    try:
        claims = decode_token(omi_token, APP_ID, scope, keys)
        check_launch(request, omi_token, uid, claims)
    except (ValueError, jwt.PyJWTError):
        if scope == 'status':
            _refuse_missing_key(omi_token, keys)
        return None
    return claims


def _refuse_missing_key(omi_token: str, keys: dict) -> None:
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
    kid = proof['header'].get('kid')
    key = keys.get(kid) if isinstance(kid, str) else None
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
    return claim_nonce(grant['nonce'] + ':save', seconds_left(grant))


def bind_browser(grant: dict, browser: str) -> bool:
    """Reserve the launch nonce on first open. Only that browser may reopen it."""
    import db

    key = grant['nonce']
    digest = hashlib.sha256(browser.encode()).digest()
    try:
        return bool(db.r.set(key, digest, nx=True, ex=seconds_left(grant))) or db.r.get(key) == digest
    except (OSError, ValueError, RedisError):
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
