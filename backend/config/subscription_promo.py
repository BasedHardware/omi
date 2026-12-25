"""Pure entitlement fallback helpers for persisted promotional grants (`users/{uid}.subscription_promo`).

Backer/partner grants (e.g. Makuake/AIomi 6-month Plus grants) live on the user
document under ``subscription_promo`` alongside the commercial ``subscription``
field. An active commercial paid subscription always takes precedence while it is
live; once it lapses or ends, an unexpired ``subscription_promo`` acts as the
entitlement floor through its original ``expires_at`` timestamp instead of
dropping the owner to Basic.

Pure module: stdlib + ``config.plan_catalog`` only, zero I/O at import or call time.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from config.plan_catalog import PAID_PLAN_IDS

PROMO_FIELD = 'subscription_promo'


def _parse_timestamp(value: Any) -> int | None:
    """Convert a tz-aware datetime (including Firestore DatetimeWithNanoseconds) or positive epoch to int seconds."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return None
        ts = int(value.astimezone(timezone.utc).timestamp())
        return ts if ts > 0 else None
    if isinstance(value, (int, float)):
        ts = int(value)
        return ts if ts > 0 else None
    return None


def normalize_subscription_promo(promo: Any) -> dict[str, Any] | None:
    """Return a JSON-safe normalized promo mapping, or None when absent or invalid."""
    if not isinstance(promo, Mapping):
        return None
    status = promo.get('status')
    if status is not None and status != 'active':
        return None
    plan = promo.get('plan')
    if not isinstance(plan, str) or plan not in PAID_PLAN_IDS:
        return None
    expires_at = _parse_timestamp(promo.get('expires_at'))
    if expires_at is None:
        return None
    granted_at = _parse_timestamp(promo.get('granted_at'))
    if promo.get('granted_at') is not None and granted_at is None:
        return None
    normalized: dict[str, Any] = {
        'plan': plan,
        'expires_at': expires_at,
    }
    if granted_at is not None:
        normalized['granted_at'] = granted_at
    if isinstance(status, str):
        normalized['status'] = status
    return normalized


def promo_subscription_payload(promo: Any, *, now: datetime | None = None) -> dict[str, Any] | None:
    """Build an active granted ``Subscription`` payload when ``promo`` is currently unexpired."""
    normalized = normalize_subscription_promo(promo)
    if normalized is None:
        return None
    now_ts = (now or datetime.now(timezone.utc)).timestamp()
    granted_at = normalized.get('granted_at')
    if granted_at is not None and granted_at > now_ts:
        return None
    expires_at = normalized['expires_at']
    if expires_at <= now_ts:
        return None
    return {
        'plan': normalized['plan'],
        'status': 'active',
        'current_period_start': granted_at,
        'current_period_end': expires_at,
        'cancel_at_period_end': False,
        'stripe_subscription_id': None,
        'current_price_id': None,
    }


def has_active_paid_access(subscription: Any, now: datetime) -> bool:
    """The one rule for a stored paid plan: active or trialing, with a period end that has not passed.

    A missing or zero end is not paid, as in ``plan_catalog._paid_period_still_open``. A plan set to
    cancel at the end of its period stays paid until then. This never changes the stored row.
    """
    if not isinstance(subscription, Mapping) or (subscription.get('plan') or 'basic') in ('basic', 'free'):
        return False
    if (subscription.get('status') or 'active') not in ('active', 'trialing'):
        return False
    end = subscription.get('current_period_end')
    return isinstance(end, (int, float)) and not isinstance(end, bool) and bool(end) and end >= now.timestamp()


def effective_promo_subscription_payload(
    subscription: Mapping[str, Any], promo: Any, *, now: datetime | None = None
) -> dict[str, Any]:
    """Compose ``subscription_promo`` as a fallback floor when ``subscription`` has no active paid access."""
    clock = now or datetime.now(timezone.utc)
    original = dict(subscription)
    if not promo or has_active_paid_access(original, clock):
        return original
    projected = promo_subscription_payload(promo, now=clock)
    return projected if projected is not None else original


def valid_plan_id(user: Mapping[str, Any], *, now: datetime | None = None) -> str:
    """The paid plan in effect on a ``users/{uid}`` document, prepaid grant included, else ``'basic'``."""
    clock = now or datetime.now(timezone.utc)
    subscription = user.get('subscription')
    plan = effective_promo_subscription_payload(
        subscription if isinstance(subscription, Mapping) else {}, user.get(PROMO_FIELD), now=clock
    )
    return plan['plan'] if has_active_paid_access(plan, clock) else 'basic'
