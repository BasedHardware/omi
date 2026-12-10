"""Late Stripe subscription deliveries (#27851).

Stripe does not deliver subscription events in order and retries a failed delivery for days, so a
webhook can carry a snapshot older than the one already applied. The webhook compares such an event
with what Stripe reports now. BILLING_STALE_SUBSCRIPTION_EVENT_GUARD=false restores last-delivery-wins.
"""

import logging

import stripe

from config.refactor_modes import default_on
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

GUARD = 'BILLING_STALE_SUBSCRIPTION_EVENT_GUARD'
LIVE_PAID_STATUSES = ('active', 'trialing')


def guard_enabled() -> bool:
    return default_on(GUARD)


def paid_snapshot_is_late(stripe_sub: dict) -> bool:
    """A paid-shaped snapshot whose subscription Stripe no longer reports as active or trialing is
    older than the live state (Stripe IO; call off the event loop). Applying it would grant a plan
    that has since lapsed, been canceled or gone past_due. A failed read keeps the event (fail open).
    """
    subscription_id = stripe_sub.get('id')
    if stripe_sub.get('status') not in LIVE_PAID_STATUSES or not isinstance(subscription_id, str):
        return False
    try:
        live_status = stripe.Subscription.retrieve(subscription_id).get('status')
    except Exception as e:
        logger.warning('Late subscription event check skipped for %s: %s', subscription_id, type(e).__name__)
        # The guard did not run: the event is applied as before (last delivery wins).
        record_fallback(
            component='webhook',
            from_mode='late_subscription_event_guard',
            to_mode='apply_event',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False
    return isinstance(live_status, str) and live_status not in LIVE_PAID_STATUSES
