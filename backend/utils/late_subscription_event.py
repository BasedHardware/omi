"""Late Stripe subscription deliveries (#27851, #27886).

Stripe does not deliver subscription events in order and retries a failed delivery for days, so a
webhook can carry a snapshot older than the one already applied. The webhook compares such an event
with what Stripe reports now: status (#27851) and, for a still-live subscription, the plan price,
period end and scheduled cancellation (#27886). BILLING_STALE_SUBSCRIPTION_EVENT_GUARD=false restores
last-delivery-wins.
"""

import logging
from typing import Any

import stripe

from config.refactor_modes import default_on
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

GUARD = 'BILLING_STALE_SUBSCRIPTION_EVENT_GUARD'
LIVE_PAID_STATUSES = ('active', 'trialing')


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
    (#27851), or it does but the live object disagrees with the event on
    `_paid_shape`: a later paid snapshot already landed and this one arrived
    delayed or out of order (#27886). None means apply the event as delivered: the
    guard does not apply, the event matches live, the live read failed or is
    unusable (not a dict, or no string status), or the live object belongs to
    another subscription/customer (fail open - today's last-delivery-wins).
    """
    subscription_id = stripe_sub.get('id')
    if stripe_sub.get('status') not in LIVE_PAID_STATUSES or not isinstance(subscription_id, str):
        return None
    try:
        live: Any = stripe.Subscription.retrieve(subscription_id).to_dict()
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
