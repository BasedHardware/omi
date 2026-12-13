"""Find a paying owner's subscription on a second Stripe customer (#27876).

The webhook and the app-open heal list active subscriptions on the stored Stripe customer only. An owner
who pays on another customer (a second checkout created one) then stays on Basic until that subscription
sends its next event, which for an annual plan can be months away. The heal falls back to a Stripe search
on metadata.uid, at most once per owner per day, so Stripe's search rate limit is never the bound. The
daily claim is a Redis write: callers run it on the DB executor (read_billing_db), not the Stripe one.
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
        # Inside read_billing_db's bounded scope this is the 1s-bounded client, so a stalled Redis reaches
        # the skip below instead of holding a worker.
        client = redis_db.request_deadline_redis_client()
        return bool(client.set(f'billing:uid_heal:{uid}', '1', nx=True, ex=INTERVAL_SECONDS))
    except Exception as e:
        logger.warning('Stripe uid heal skipped: %s', type(e).__name__)
        record_fallback(
            component='other',
            from_mode='stripe_uid_heal',
            to_mode='skip_search',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False


LIVE_STATUSES = ('active', 'trialing')
# Creator-app purchases share metadata.uid; one page covers an owner with many of them.
SEARCH_LIMIT = 100


def query(uid: str) -> str:
    # Stripe search cannot mix AND with OR, so statuses are filtered after the search.
    escaped = uid.replace('\\', '\\\\').replace("'", "\\'")
    return f"metadata['uid']:'{escaped}'"


def search_active(uid: str) -> list[Any]:
    """Active or trialing Omi plan subscriptions naming this owner, on any customer (Stripe IO; raises)."""
    found = stripe_read(stripe.Subscription.search, 'subscriptions', 'search', query=query(uid), limit=SEARCH_LIMIT)
    return [
        sub
        for sub in found.data
        if sub.get('status') in LIVE_STATUSES and not (sub.get('metadata') or {}).get('app_id')
    ]
