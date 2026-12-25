"""Late Stripe subscription deliveries (#27851, #27886).

Stripe does not deliver subscription events in order and retries a failed delivery for days, so a
webhook can carry a snapshot older than the one already applied. The webhook compares such an event
with what Stripe reports now: status (#27851) and, for a still-live subscription, the plan price,
period end and scheduled cancellation (#27886). When Stripe definitively reports the subscription
does not exist (``resource_missing``) or the paid snapshot has no valid subscription id, the
snapshot is ignored instead of applied. BILLING_STALE_SUBSCRIPTION_EVENT_GUARD=false restores
last-delivery-wins.
"""

import logging
from typing import Any

import stripe
from prometheus_client import Counter

from config.refactor_modes import default_on
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

GUARD = 'BILLING_STALE_SUBSCRIPTION_EVENT_GUARD'
LIVE_PAID_STATUSES = ('active', 'trialing')
MISSING_SUBSCRIPTION_STATUS = 'resource_missing'

_MISSING_REASONS = ('resource_missing', 'missing_id')
MISSING_SUBSCRIPTION_IGNORED = Counter(
    'omi_billing_missing_subscription_ignored_total',
    'Paid subscription webhook snapshots ignored because Stripe reported resource_missing or id was missing.',
    ['reason'],
)
for _reason in _MISSING_REASONS:
    MISSING_SUBSCRIPTION_IGNORED.labels(reason=_reason)


def guard_enabled() -> bool:
    return default_on(GUARD)


def _fail_open(reason: str, message: str, *args) -> None:
    """The guard did not run: the event is applied as before (last delivery wins)."""
    logger.warning(message, *args)
    record_fallback(
        component='webhook',
        from_mode='late_subscription_event_guard',
        to_mode='apply_event',
        reason=reason,
        outcome='degraded',
        log=logger,
    )


def _ignore_missing(reason: str, subscription_id: object) -> dict:
    """Stripe definitively reported no subscription (or the snapshot lacked a valid id)."""
    MISSING_SUBSCRIPTION_IGNORED.labels(reason=reason).inc()
    if reason == 'resource_missing':
        safe_id = ''.join(ch for ch in str(subscription_id) if ch >= ' ' and ch != '\x7f')[:128]
        logger.warning(
            'Ignoring paid subscription snapshot for %s: Stripe reported resource_missing',
            safe_id,
        )
    else:
        logger.warning('Ignoring paid subscription snapshot without a valid subscription id')
    return {
        'id': subscription_id if isinstance(subscription_id, str) else '',
        'status': MISSING_SUBSCRIPTION_STATUS,
    }


def _paid_shape(stripe_sub: dict) -> tuple:
    """items[0].price.id, current_period_end, cancel_at_period_end, cancel_at: the
    fields a paid snapshot carries that must not move backwards once a later
    snapshot has landed."""
    items = (stripe_sub.get('items') or {}).get('data') or []
    price_id = (items[0].get('price') or {}).get('id') if items else None
    return (
        price_id,
        stripe_sub.get('current_period_end'),
        stripe_sub.get('cancel_at_period_end'),
        stripe_sub.get('cancel_at'),
    )


def resolve_stale_paid_snapshot(stripe_sub: dict) -> dict | None:
    """The live Stripe subscription (Stripe IO; call off the event loop) when the
    event's paid snapshot is stale: Stripe no longer reports it active/trialing
    (#27851), Stripe definitively reports the subscription does not exist
    (``resource_missing``) or the paid snapshot has no valid subscription id, or
    Stripe reports it live but disagrees with the event on `_paid_shape` (#27886).
    None means apply the event as delivered: the guard does not apply, the event
    matches live, the live read failed transiently or is unusable (not a dict, or
    no string status), or the live object belongs to another subscription/customer
    (fail open - today's last-delivery-wins).
    """
    if stripe_sub.get('status') not in LIVE_PAID_STATUSES:
        return None
    subscription_id = stripe_sub.get('id')
    if not isinstance(subscription_id, str) or not subscription_id.strip():
        return _ignore_missing('missing_id', subscription_id)
    try:
        live: Any = stripe.Subscription.retrieve(subscription_id).to_dict()
    except stripe.InvalidRequestError as e:
        if getattr(e, 'code', None) == 'resource_missing' and getattr(e, 'http_status', None) == 404:
            return _ignore_missing('resource_missing', subscription_id)
        return _fail_open(
            'unavailable', 'Late subscription event check skipped for %s: %s', subscription_id, type(e).__name__
        )
    except Exception as e:
        return _fail_open(
            'unavailable', 'Late subscription event check skipped for %s: %s', subscription_id, type(e).__name__
        )
    if not isinstance(live, dict):
        return _fail_open(
            'malformed_doc', 'Late subscription event check skipped for %s: live object malformed', subscription_id
        )
    live_customer, event_customer = live.get('customer'), stripe_sub.get('customer')
    if live.get('id') != subscription_id or (
        isinstance(live_customer, str) and isinstance(event_customer, str) and live_customer != event_customer
    ):
        return _fail_open(
            'malformed_doc', 'Late subscription event check skipped for %s: live object owner mismatch', subscription_id
        )
    live_status = live.get('status')
    if not isinstance(live_status, str):
        return _fail_open(
            'malformed_doc', 'Late subscription event check skipped for %s: live status malformed', subscription_id
        )
    if live_status not in LIVE_PAID_STATUSES:
        return live
    return live if _paid_shape(stripe_sub) != _paid_shape(live) else None
