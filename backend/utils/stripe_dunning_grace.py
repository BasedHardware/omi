"""Which Stripe past_due renewals keep the paid plan while Stripe is still retrying (STRIPE_DUNNING_GRACE_ENABLED).

Owns the payable predicate only; ``routers/payment.py`` wires it into the subscription webhook. Off (the default,
and any value but ``true``) keeps past_due -> Basic. On, a consumer subscription in ``past_due`` whose latest
renewal invoice Stripe is still collecting keeps its plan until Stripe gives up (``unpaid``, ``canceled``, a void
or an uncollectible invoice) or ``current_period_end`` passes. The predicate fails closed: anything it cannot
prove payable projects Basic as before.
"""

from collections.abc import Mapping

import stripe

from config import prepaid_code_redeem, prepaid_year
from utils.billing_flags import stripe_dunning_grace_enabled


def local_candidate(stripe_sub: Mapping, now: int) -> bool:
    """Every check that needs no Stripe read. False whenever the flag is off, so flag off adds no IO."""
    if not stripe_dunning_grace_enabled() or stripe_sub.get('status') != 'past_due':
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
        except stripe.error.InvalidRequestError as e:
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
