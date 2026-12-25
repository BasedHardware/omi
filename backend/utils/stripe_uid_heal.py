"""Find a paying owner's subscription on a second Stripe customer (#27876).

App-open healing lists active subscriptions on the stored Stripe customer first. An owner
who pays on another customer (a second checkout created one) then stays on Basic until that subscription
sends its next event, which for an annual plan can be months away. The heal falls back to a Stripe search
on metadata.uid, at most once per owner per day, so Stripe's search rate limit is never the bound. The
daily claim is a Redis write: callers run it on the DB executor (read_billing_db), not the Stripe one.
BILLING_UID_SUBSCRIPTION_HEAL=false turns the fallback off.
"""

import logging
from typing import Any, Iterator, Mapping

import stripe

from config.refactor_modes import default_on
from database import redis_db, stripe_checkout
from utils.billing_reads import stripe_read
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

GUARD = 'BILLING_UID_SUBSCRIPTION_HEAL'
INTERVAL_SECONDS = 86400


def stripe_binding_guard(uid: str) -> bool:
    """One fresh ops read on the DB executor, shared by webhook and app-open repair."""
    try:
        return stripe_checkout.rollout(uid, 'stripe_binding_guard') in ('qa', 'canary', 'all')
    except Exception as error:
        logger.warning('Stripe binding switch unavailable: %s', type(error).__name__)
        record_fallback(
            component='feature_flags',
            from_mode='stripe_binding_guard',
            to_mode='legacy',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False


def claim(uid: str, session: str | None = None, *, seconds: int = INTERVAL_SECONDS, renew: bool = False) -> bool:
    """True when this owner (or this one checkout of theirs) may be looked up now.

    ``renew`` extends a claim already held. A Redis error skips the lookup (fail closed)."""
    if not default_on(GUARD):
        return False
    try:
        # Inside read_billing_db's bounded scope this is the 1s-bounded client, so a stalled Redis reaches
        # the skip below instead of holding a worker.
        client = redis_db.request_deadline_redis_client()
        key = f'billing:uid_heal:{uid}:{session}' if session else f'billing:uid_heal:{uid}'
        return bool(client.set(key, '1', nx=not renew, ex=seconds))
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
# Read with a subscription that may be stored, for returned().
INVOICE = ['latest_invoice.charge']


def returned(invoice: Any) -> bool:
    """The payment went back to the buyer, or their bank is taking it back."""
    if not isinstance(invoice, Mapping):
        return False
    charge = invoice.get('charge') or {}
    paid = invoice.get('amount_paid') or 0
    back = max(charge.get('amount_refunded') or 0, invoice.get('post_payment_credit_notes_amount') or 0)
    return charge.get('disputed') is True or 0 < paid <= back


def take_returned(row: dict[str, Any]) -> bool:
    """``returned`` for a subscription row, whose other readers expect the plain invoice ID that is left in it."""
    invoice = row.get('latest_invoice')
    if isinstance(invoice, Mapping):
        row['latest_invoice'] = invoice.get('id')
    return returned(invoice)


def owned(session: Any, uid: str, customer: str | None) -> bool:
    """This Checkout session was started by this person, for a plan."""
    meta = session.get('metadata') or {}
    return (
        session.get('mode') == 'subscription'
        and session.get('client_reference_id') == uid
        and meta.get('uid') == uid
        and not meta.get('app_id')
        and (not customer or session.get('customer') == customer)
    )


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


def verified_candidates(uid: str, old_id: str | None = None, **read: Any) -> Iterator[Any]:
    """Search may return canceled or transferred subscriptions. Verify again by ID."""
    for hit in search_active(uid, all_pages=True):
        sid = hit.get('id')
        if not sid or sid == old_id or not hit.get('customer') or (hit.get('metadata') or {}).get('uid') != uid:
            continue
        try:
            live = stripe_read(stripe.Subscription.retrieve, 'subscriptions', 'retrieve', sid, **read)
        except stripe.InvalidRequestError as exc:
            if exc.code == 'resource_missing':
                continue
            raise
        metadata = live.get('metadata') or {}
        if (
            live.get('id') == sid
            and live.get('customer') == hit.get('customer')
            and live.get('status') in LIVE_STATUSES
            and metadata.get('uid') == uid
            and not metadata.get('app_id')
        ):
            yield live
