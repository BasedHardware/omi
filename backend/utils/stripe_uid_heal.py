"""Find a paying owner's subscription on a second Stripe customer (#27876).

The webhook and the app-open heal list active subscriptions on the stored Stripe customer only. An owner
who pays on another customer (a second checkout created one) then stays on Basic until that subscription
sends its next event, which for an annual plan can be months away. The heal falls back to a Stripe search
on metadata.uid, at most once per owner per day, so Stripe's search rate limit is never the bound.
BILLING_UID_SUBSCRIPTION_HEAL=false turns the fallback off.
"""

import logging
from typing import Any

import stripe

from config.refactor_modes import default_on
from database import redis_db
from utils.billing_reads import stripe_read
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

GUARD = 'BILLING_UID_SUBSCRIPTION_HEAL'
INTERVAL_SECONDS = 86400


def claim(uid: str) -> bool:
    """True when this owner may be searched now. A Redis error skips the search (fail closed)."""
    if not default_on(GUARD):
        return False
    try:
        return bool(redis_db.r.set(f'billing:uid_heal:{uid}', '1', nx=True, ex=INTERVAL_SECONDS))
    except Exception as e:
        logger.warning('Stripe uid heal skipped: %s', type(e).__name__)
        record_fallback(
            component='billing',
            from_mode='stripe_uid_heal',
            to_mode='skip_search',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False


def query(uid: str) -> str:
    escaped = uid.replace('\\', '\\\\').replace("'", "\\'")
    return f"metadata['uid']:'{escaped}' AND status:'active'"


def search_active(uid: str) -> list[Any]:
    """Active subscriptions whose metadata names this owner, on any customer (Stripe IO; raises)."""
    return list(stripe_read(stripe.Subscription.search, 'subscriptions', 'search', query=query(uid), limit=10).data)
