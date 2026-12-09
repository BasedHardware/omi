"""Caller authentication and operator context for the internal support API (``support_api.py``).

The support API runs as its own Cloud Run service with ``--no-allow-unauthenticated``.
Cloud Run IAM already restricts who can invoke it; this module verifies the Google
OIDC ID token again in-process so a misconfigured IAM binding, a direct pod hit or
a wrong audience still fails closed:

- ``SUPPORT_API_AUDIENCE`` (required): the token audience (the service URL or a
  Cloud Run custom audience). Unset means every request is refused with 503.
- ``SUPPORT_API_ALLOWED_CALLERS``: comma-separated service-account emails allowed
  to call. Unset means ``DEFAULT_ALLOWED_CALLER``; set but empty refuses everyone.

Every operator request also carries who asked and why, as headers (values may be
percent-encoded UTF-8): ``X-Support-Ticket``, ``X-Support-Actor``,
``X-Support-Reason`` and optionally ``X-Support-Agent`` (default
``omi-support-bot``). They are recorded on ``support_actions/{id}`` before any
customer data is read.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

from fastapi import Header, HTTPException
from google.auth.transport import requests as google_auth_requests
from google.oauth2 import id_token

AUDIENCE_ENV = 'SUPPORT_API_AUDIENCE'
ALLOWED_CALLERS_ENV = 'SUPPORT_API_ALLOWED_CALLERS'
DEFAULT_ALLOWED_CALLER = 'support-operator@based-hardware.iam.gserviceaccount.com'
DEFAULT_AGENT = 'omi-support-bot'
_GOOGLE_ISSUERS = frozenset({'accounts.google.com', 'https://accounts.google.com'})
_FIELD_LIMITS = {'ticket': 128, 'actor': 200, 'reason': 300, 'agent': 128}


@dataclass(frozen=True)
class SupportCaller:
    """The verified service-account identity that invoked the API."""

    email: str


@dataclass(frozen=True)
class OperatorContext:
    """Who asked, for which ticket, and why; required on every operator request."""

    ticket: str
    actor: str
    reason: str
    agent: str


def _audience() -> str:
    audience = (os.getenv(AUDIENCE_ENV) or '').strip()
    if not audience:
        raise HTTPException(status_code=503, detail='Support API authentication is not configured')
    return audience


def allowed_callers() -> frozenset[str]:
    raw = os.getenv(ALLOWED_CALLERS_ENV)
    if raw is None:
        return frozenset({DEFAULT_ALLOWED_CALLER})
    return frozenset(email.strip().lower() for email in raw.split(',') if email.strip())


def _verify_id_token(token: str, audience: str) -> dict[str, Any]:
    """Seam: verify signature, expiry and audience against Google's public certificates."""

    return id_token.verify_oauth2_token(token, google_auth_requests.Request(), audience=audience)


def get_support_caller(authorization: str | None = Header(default=None)) -> SupportCaller:
    audience = _audience()
    callers = allowed_callers()
    if not callers:
        raise HTTPException(status_code=503, detail='Support API authentication is not configured')
    parts = (authorization or '').split()
    if len(parts) != 2 or parts[0].lower() != 'bearer':
        raise HTTPException(status_code=401, detail='Invalid support authentication')
    try:
        claims = _verify_id_token(parts[1], audience)
    except Exception:
        raise HTTPException(status_code=401, detail='Invalid support authentication') from None
    # verify_oauth2_token checks the audience and issuer; re-check here so a changed seam cannot widen access.
    if not isinstance(claims, dict) or claims.get('aud') != audience or claims.get('iss') not in _GOOGLE_ISSUERS:
        raise HTTPException(status_code=401, detail='Invalid support authentication')
    email = claims.get('email')
    if not isinstance(email, str) or claims.get('email_verified') is not True:
        raise HTTPException(status_code=403, detail='Support access denied')
    if email.lower() not in callers:
        raise HTTPException(status_code=403, detail='Support access denied')
    return SupportCaller(email=email.lower())


def _field(name: str, value: str | None) -> str:
    text = unquote(value or '').strip()
    if not text:
        raise HTTPException(status_code=422, detail=f'X-Support-{name.capitalize()} is required')
    if '\n' in text or '\r' in text or len(text) > _FIELD_LIMITS[name]:
        raise HTTPException(
            status_code=422,
            detail=f'X-Support-{name.capitalize()} must be one line of at most {_FIELD_LIMITS[name]} characters',
        )
    return text


def get_operator_context(
    x_support_ticket: str | None = Header(default=None),
    x_support_actor: str | None = Header(default=None),
    x_support_reason: str | None = Header(default=None),
    x_support_agent: str | None = Header(default=None),
) -> OperatorContext:
    return OperatorContext(
        ticket=_field('ticket', x_support_ticket),
        actor=_field('actor', x_support_actor),
        reason=_field('reason', x_support_reason),
        agent=_field('agent', x_support_agent) if (x_support_agent or '').strip() else DEFAULT_AGENT,
    )
