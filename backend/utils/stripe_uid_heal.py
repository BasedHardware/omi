"""Find a paying owner's subscription on a second Stripe customer (#27876).

App-open healing lists active subscriptions on the stored Stripe customer first. An owner
who pays on another customer (a second checkout created one) then stays on Basic until that subscription
sends its next event, which for an annual plan can be months away. The heal falls back to a Stripe search
on metadata.uid, at most once per owner per day, so Stripe's search rate limit is never the bound. The
daily claim is a Redis write: callers run it on the DB executor (read_billing_db), not the Stripe one.
BILLING_UID_SUBSCRIPTION_HEAL=false turns the fallback off.
"""

import logging
from typing import Any, Iterator

import stripe

from config.refactor_modes import default_on
from database import redis_db, stripe_checkout
from database.firestore_read_scope import request_read_budget
from utils.billing_reads import stripe_read
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

GUARD = 'BILLING_UID_SUBSCRIPTION_HEAL'
INTERVAL_SECONDS = 86400


def stripe_binding_guard(uid: str) -> bool:
    """One fresh ops read on the DB executor, shared by webhook and app-open repair."""
    return _enabled(uid, 'stripe_binding_guard')


def handover_enabled(uid: str) -> bool:
    """Independent subscription webhook opt-in. The binding guard has its own rollout."""
    return _enabled(uid, 'stripe_entitlement_handover')


def _enabled(uid: str, document: str) -> bool:
    # The switch has its own 250 ms timeout. Its read must not charge or exhaust the entitlement budget.
    token = request_read_budget.set(None)
    try:
        return stripe_checkout.rollout(uid, document) in ('qa', 'canary', 'all')
    except Exception as error:
        logger.warning('Stripe binding switch unavailable: %s', type(error).__name__)
        record_fallback(
            component='feature_flags',
            from_mode=document,
            to_mode='legacy',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False
    finally:
        request_read_budget.reset(token)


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
# Creator purchases share metadata.uid and can fill an entire search page.
SEARCH_LIMIT = 100


def query(uid: str) -> str:
    # Stripe search cannot mix AND with OR, so statuses are filtered after the search.
    escaped = uid.replace('\\', '\\\\').replace("'", "\\'")
    return f"metadata['uid']:'{escaped}'"


def search_active(uid: str, *, all_pages: bool = False) -> list[Any]:
    """Filter marketplace and terminal hits. Charge every page to the caller's read budget."""
    result = []
    params: dict[str, Any] = {'query': query(uid), 'limit': SEARCH_LIMIT}
    seen = set()
    while True:
        page = stripe_read(stripe.Subscription.search, 'subscriptions', 'search', **params)
        result.extend(
            sub
            for sub in page.data
            if sub.get('status') in LIVE_STATUSES and not (sub.get('metadata') or {}).get('app_id')
        )
        if not all_pages or not getattr(page, 'has_more', False):
            return result
        token = getattr(page, 'next_page', None)
        if not isinstance(token, str) or not token or token in seen:
            raise stripe.APIConnectionError('Unusable subscription search cursor')
        seen.add(token)
        params['page'] = token


def verified_candidate(uid: str, sid: str, customer: str) -> Any | None:
    """Both Search and a webhook hint are discovery only. Retrieve the subscription by ID."""
    try:
        live = stripe_read(stripe.Subscription.retrieve, 'subscriptions', 'retrieve', sid)
    except stripe.InvalidRequestError as exc:
        if exc.code == 'resource_missing':
            return None
        raise
    metadata = live.get('metadata') or {}
    if (
        live.get('id') == sid
        and live.get('customer') == customer
        and live.get('status') in LIVE_STATUSES
        and metadata.get('uid') == uid
        and not metadata.get('app_id')
    ):
        return live
    return None


def _customer_subscriptions(customer: str) -> Iterator[Any]:
    """List independently of Search, including pages after marketplace subscriptions."""
    page = stripe_read(
        stripe.Subscription.list, 'subscriptions', 'list', customer=customer, status='active', limit=SEARCH_LIMIT
    )
    yield from page.auto_paging_iter() if getattr(page, 'has_more', False) else page.data


def verified_candidates(uid: str, old_id: str | None = None, *, customer: str | None = None) -> Iterator[Any]:
    """Search and customer lists can both be stale. Verify again by ID."""
    hits = _customer_subscriptions(customer) if customer else search_active(uid, all_pages=True)
    for hit in hits:
        sid = hit.get('id')
        if not sid or sid == old_id or not hit.get('customer'):
            continue
        if customer:
            # Metadata can lag on a list entry. The direct read below must still prove ownership.
            if hit.get('customer') != customer or (hit.get('metadata') or {}).get('app_id'):
                continue
        elif (hit.get('metadata') or {}).get('uid') != uid:
            continue
        live = verified_candidate(uid, sid, hit['customer'])
        if live is not None:
            yield live
