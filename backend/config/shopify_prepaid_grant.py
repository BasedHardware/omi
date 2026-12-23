"""Shopify prepaid Omi Pro grants: kill switch, SKU table and pure helpers.

Pure module: stdlib and ``config.subscription_promo`` only.

``SHOPIFY_PREPAID_GRANT_MODE`` (read at call time):

- ``off`` (default, and any unknown value): webhooks answer ``disabled`` and read nothing, the
  subscription route does no extra read, and the claim route is 404.
- ``shadow``: webhooks verify and record grants with ``shadow: true``; the subscription route logs
  auto-match telemetry. Nothing is granted and no email is sent; the claim route is 404.
- ``pilot``: live for ``PILOT_SKUS`` only.
- ``on``: live for every SKU in ``SKU_GRANTS``.

A grant is a cardless 30-day ``users/{uid}.subscription_promo``, never a Stripe subscription.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from datetime import datetime
from typing import Any, Mapping, Optional

from config.subscription_promo import promo_subscription_payload

ENV = 'SHOPIFY_PREPAID_GRANT_MODE'
SECRET_ENV = 'SHOPIFY_WEBHOOK_SECRET'
# The shared Resend key under a grant-only name, so giving it to a service turns on no other sender.
RESEND_KEY_ENV = 'SHOPIFY_GRANT_RESEND_API_KEY'
MODES = ('off', 'shadow', 'pilot', 'on')
LIVE_MODES = ('pilot', 'on')

PLAN = 'unlimited_v2'
SOURCE = 'shopify_prepaid_grant'
CLAIM_URL = 'https://h.omi.me/claim-pro'

# SKU -> (plan, days). One grant per unit.
SKU_GRANTS: dict[str, tuple[str, int]] = {
    'omi-q4-free-month': (PLAN, 30),
    'omi-q4-free-month-2': (PLAN, 30),
    'omi-q4-free-month-3': (PLAN, 30),
}
PILOT_SKUS = frozenset({'omi-q4-free-month', 'omi-q4-free-month-2', 'omi-q4-free-month-3'})

STATUS_UNCLAIMED = 'unclaimed'
STATUS_CLAIMED = 'claimed'
STATUS_REVOKED = 'revoked'

# Claim token: ``OMS-XXXX-XXXX-XXXX``, 12 Crockford base32 characters (60 random bits). One string is
# both the link's ``token`` and the code a buyer types under Restore Purchases.
TOKEN_PREFIX = 'OMS-'
TOKEN_ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
TOKEN_GROUPS = 3
TOKEN_GROUP_LENGTH = 4


def mode(environ: Optional[Mapping[str, str]] = None) -> str:
    """'off', 'shadow', 'pilot' or 'on'. Unknown and unset values are 'off'. An env read only."""
    env = os.environ if environ is None else environ
    value = (env.get(ENV) or '').strip().lower()
    return value if value in MODES else 'off'


def is_live(mode_value: str) -> bool:
    return mode_value in LIVE_MODES


def webhook_secret(environ: Optional[Mapping[str, str]] = None) -> str:
    env = os.environ if environ is None else environ
    return (env.get(SECRET_ENV) or '').strip()


def eligible_skus(mode_value: str) -> frozenset[str]:
    """SKUs that create grants in this mode: pilot SKUs in pilot, the whole table in shadow and on."""
    if mode_value == 'pilot':
        return PILOT_SKUS
    if mode_value in ('shadow', 'on'):
        return frozenset(SKU_GRANTS)
    return frozenset()


def verify_hmac(raw_body: bytes, header_value: Optional[str], secret: str) -> bool:
    """Shopify's ``X-Shopify-Hmac-Sha256``: base64 HMAC-SHA256 of the raw body, compared in constant time."""
    if not header_value or not secret:
        return False
    digest = base64.b64encode(hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).digest())
    return hmac.compare_digest(digest, header_value.strip().encode('utf-8'))


def email_hash(email: Any) -> Optional[str]:
    if not isinstance(email, str):
        return None
    normalized = email.strip().lower()
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest() if normalized else None


def new_claim_token() -> str:
    groups = (''.join(secrets.choice(TOKEN_ALPHABET) for _ in range(TOKEN_GROUP_LENGTH)) for _ in range(TOKEN_GROUPS))
    return TOKEN_PREFIX + '-'.join(groups)


def canonical_token(token: str) -> str:
    """Typed and linked tokens hash the same: whitespace dropped, uppercased."""
    return ''.join(token.split()).upper()


def token_hash(token: str) -> str:
    return hashlib.sha256(canonical_token(token).encode('utf-8')).hexdigest()


def has_live_paid_plan(subscription: Any, promo: Any, now: datetime) -> bool:
    """A live stored paid plan (Stripe or Google Play row) or an unexpired promotional grant."""
    if isinstance(subscription, Mapping):
        plan = subscription.get('plan') or 'basic'
        status = subscription.get('status') or 'active'
        end = subscription.get('current_period_end')
        # Same rule as plan_catalog._paid_period_still_open: a missing, zero or past period end is not paid.
        if plan not in ('basic', 'free') and status in ('active', 'trialing'):
            if isinstance(end, (int, float)) and not isinstance(end, bool) and end and end >= now.timestamp():
                return True
    return promo_subscription_payload(promo, now=now) is not None
