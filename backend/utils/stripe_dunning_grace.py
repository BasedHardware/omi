"""Which Stripe past_due renewals keep the paid plan while Stripe is still retrying (STRIPE_DUNNING_GRACE_ENABLED).

Owns the payable predicate only; ``routers/payment.py`` wires it into the subscription webhook. Outside the rollout,
past_due still projects Basic. Inside it, a consumer subscription in ``past_due`` whose latest
renewal invoice Stripe is still collecting keeps its plan until Stripe gives up (``unpaid``, ``canceled``, a void
or an uncollectible invoice) or ``current_period_end`` passes. The predicate fails closed: anything it cannot
prove payable projects Basic as before. The event's status is never trusted alone: Stripe delivers late and out of
order, so grace needs Stripe's live subscription to still be this same past_due renewal (``live_renewal_payable``).
"""

import logging
from collections.abc import Mapping

import stripe

from config import prepaid_code_redeem, prepaid_year
from utils.billing_flags import stripe_dunning_grace_enabled
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)


def local_candidate(stripe_sub: Mapping, now: int, uid: str) -> bool:
    """Every check that needs no Stripe read. False whenever the flag is off, so flag off adds no IO."""
    if stripe_sub.get('status') != 'past_due' or not stripe_dunning_grace_enabled(uid):
        return False
    if prepaid_code_redeem.is_prepaid_subscription(stripe_sub) or prepaid_year.year_end(stripe_sub) is not None:
        return False
    if (stripe_sub.get('metadata') or {}).get('app_id'):
        return False
    if stripe_sub.get('cancel_at_period_end') or stripe_sub.get('cancel_at'):
        return False
    if (stripe_sub.get('collection_method') or 'charge_automatically') != 'charge_automatically':
        return False
    # The first charge after a free trial was never paid: no paid period to keep.
    trial_end, period_start = stripe_sub.get('trial_end'), stripe_sub.get('current_period_start')
    if trial_end and period_start and period_start <= trial_end:
        return False
    # get_user_valid_subscription grants a paid plan only until current_period_end.
    period_end = stripe_sub.get('current_period_end')
    return bool(period_end) and period_end > now


def renewal_invoice_payable(stripe_sub: Mapping) -> bool:
    """Whether the latest invoice is an attempted, still-open renewal with money left to collect (Stripe IO).

    No latest invoice, or a deleted one (resource_missing), is not payable. Any other Stripe read error raises so
    the webhook is retried rather than granting or revoking on a guess. Call off the event loop.
    """
    latest = stripe_sub.get('latest_invoice')
    if not latest:
        return False
    if isinstance(latest, str):
        try:
            latest = stripe.Invoice.retrieve(latest)
        except stripe.InvalidRequestError as e:
            if e.code == 'resource_missing':
                return False
            raise
    amount_remaining = latest.get('amount_remaining')
    return (
        latest.get('status') == 'open'
        and latest.get('attempted') is True
        and latest.get('billing_reason') == 'subscription_cycle'
        and isinstance(amount_remaining, int)
        and amount_remaining > 0
    )


def _renewal_shape(stripe_sub: Mapping) -> tuple:
    """Latest invoice id, current_period_end and first price id: what a newer snapshot of the same sub changes."""
    latest = stripe_sub.get('latest_invoice')
    latest_id = latest if isinstance(latest, str) else (latest or {}).get('id')
    items = (stripe_sub.get('items') or {}).get('data') or []
    price_id = (items[0].get('price') or {}).get('id') if items else None
    return latest_id, stripe_sub.get('current_period_end'), price_id


def live_renewal_payable(stripe_sub: Mapping, now: int, uid: str) -> bool:
    """Whether Stripe's live subscription is still this event's payable past_due renewal (Stripe IO).

    A late or re-delivered past_due event must not undo a newer cancel, unpaid or paid renewal, so the live object
    has to pass ``local_candidate`` and match the event's latest invoice, period end and price. A failed live read
    grants no grace (past_due -> Basic, as with the flag off). Call off the event loop.
    """
    subscription_id = stripe_sub.get('id')
    if not isinstance(subscription_id, str):
        return False
    try:
        live = stripe.Subscription.retrieve(subscription_id)
    except Exception as e:
        logger.warning('Dunning grace skipped for %s: live read failed (%s)', subscription_id, type(e).__name__)
        record_fallback(
            component='webhook',
            from_mode='stripe_dunning_grace_live_read',
            to_mode='no_grace',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False
    if (
        live.get('id') != subscription_id
        or not local_candidate(live, now, uid)
        or _renewal_shape(live) != _renewal_shape(stripe_sub)
    ):
        return False
    return renewal_invoice_payable(live)
