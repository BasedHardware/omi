"""Prove who opens the Notion CRM setup and status links, and that one browser finishes what it started.

The backend signs both links for the signed-in account (Plugin Transport v2). There is no
unsigned mode: register the app with the backend before deploying this check.
"""

import os
import secrets

import jwt
from fastapi import HTTPException, Request
from redis.exceptions import RedisError

import db
from plugin_transport_wire import check_launch, decode_token, nonce_key, nonce_ttl, verify_keyring

BROWSER_COOKIE = '__Host-omi_notion_setup'
BROWSER_COOKIE_SECONDS = 3600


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


def grant_of(claims: dict) -> dict:
    """What the OAuth state keeps of a setup link, so that saving can spend it."""
    return {'nonce': nonce_key(claims), 'exp': claims['exp']}


def spend_grant(grant: dict) -> bool:
    """Spend a setup link on its first saved connection. False when it was already used."""
    ttl = nonce_ttl(grant)
    if ttl <= 0:
        return True  # The link itself no longer opens the page, so nothing is left to replay.
    try:
        return bool(db.r.set(grant['nonce'], '1', nx=True, ex=ttl))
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
