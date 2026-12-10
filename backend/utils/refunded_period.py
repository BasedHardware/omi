"""A canceled subscription whose period was fully refunded keeps no paid-through access (#26365).

Stripe leaves an invoice ``paid`` after its charge is refunded, so only the charge shows that the
money went back. A period counts as refunded when every paid invoice that bills it has a fully
refunded charge. A partial refund, a credit that returns no money, or one unrefunded payment for the
period keeps the access. BILLING_FULL_REFUND_ENDS_ACCESS=false restores the earlier behaviour, where
a refund never ends access.

Reads depend on the SDK's pinned API version, where an invoice carries ``charge`` and a charge
carries ``invoice``. A shape that cannot prove a full refund answers False: access stays.
"""

from typing import Any, Iterable, Mapping

import stripe

from config.refactor_modes import default_on

GUARD = 'BILLING_FULL_REFUND_ENDS_ACCESS'


def guard_enabled() -> bool:
    return default_on(GUARD)


def charge_fully_refunded(charge: Any) -> bool:
    """A positive charge whose whole amount went back. Same rule as ``account correct-plan``."""
    if not isinstance(charge, Mapping):
        return False
    amount, refunded = charge.get('amount'), charge.get('amount_refunded')
    return type(amount) is int and amount > 0 and type(refunded) is int and refunded == amount


def _bills_period(invoice: Mapping[str, Any], period_end: int) -> bool:
    # The plan line and any mid-period upgrade line both end at the subscription's period end.
    lines = (invoice.get('lines') or {}).get('data') or []
    return any((line.get('period') or {}).get('end') == period_end for line in lines)


def payments_fully_refunded(paid_invoices: Iterable[Mapping[str, Any]], period_end: int) -> bool:
    """The rule itself, over a subscription's paid invoices with ``charge`` expanded. No IO."""
    paid = [
        invoice
        for invoice in paid_invoices
        if (invoice.get('amount_paid') or 0) > 0 and _bills_period(invoice, period_end)
    ]
    return bool(paid) and all(charge_fully_refunded(invoice.get('charge')) for invoice in paid)


def period_fully_refunded(stripe_sub: Mapping[str, Any]) -> bool:
    """Whether every payment for the subscription's current period was fully refunded.

    Stripe IO: call off the event loop. A read failure raises, so the webhook is retried rather
    than granting or ending access on a guess.
    """
    subscription_id, period_end = stripe_sub.get('id'), stripe_sub.get('current_period_end')
    if not guard_enabled() or not isinstance(subscription_id, str) or type(period_end) is not int:
        return False
    invoices = stripe.Invoice.list(subscription=subscription_id, status='paid', limit=100, expand=['data.charge'])
    return payments_fully_refunded(invoices.data, period_end)


def refunded_subscription_id(charge_id: str) -> str | None:
    """The subscription whose invoice this charge paid, when Stripe reports the charge fully refunded.

    Read live (Stripe IO), so a late or repeated ``charge.refunded`` delivery is judged by the
    charge as it stands now. None for a partial refund and for a charge outside a subscription.
    """
    try:
        charge = stripe.Charge.retrieve(charge_id, expand=['invoice'])
    except stripe.InvalidRequestError as e:
        if e.code == 'resource_missing':
            return None
        raise
    invoice = charge.get('invoice')
    if not charge_fully_refunded(charge) or not isinstance(invoice, Mapping):
        return None
    subscription = invoice.get('subscription')
    if isinstance(subscription, Mapping):
        subscription = subscription.get('id')
    return subscription if isinstance(subscription, str) and subscription else None
