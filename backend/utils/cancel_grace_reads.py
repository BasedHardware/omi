"""Stripe reads behind the cancel grace: the coupons and the latest invoice that ``utils.cancel_grace`` decides from."""

from __future__ import annotations

import stripe

from utils import cancel_grace, refunded_period

# A ``once`` Shopify-term coupon can sit only on an invoice line, where Stripe gives the discount as an id; two or
# more discounts on the invoice itself are ids as well.
INVOICE_EXPAND = ['discounts', 'lines.data.discounts']


def with_discounts(stripe_sub: dict) -> dict:
    """``stripe_sub`` with its coupons readable, for the cancel grace.

    With two or more discounts Stripe sends ``discount: null`` and bare ids in ``discounts``. Stripe IO (call off the
    event loop), only for a canceled subscription in that shape. A failed read raises so the webhook is retried:
    without it a paid Shopify term would look like no coupon at all.
    """
    ids_only = not stripe_sub.get('discount') and any(isinstance(d, str) for d in stripe_sub.get('discounts') or [])
    if stripe_sub.get('status') != 'canceled' or not ids_only:
        return stripe_sub
    live = stripe.Subscription.retrieve(stripe_sub['id'], expand=['discounts'])
    return {**stripe_sub, 'discounts': live.get('discounts') or []}


def _read_invoice(latest):
    if isinstance(latest, str):
        try:
            latest = stripe.Invoice.retrieve(latest, expand=INVOICE_EXPAND)
        except stripe.InvalidRequestError as e:
            if e.code != 'resource_missing':
                raise
            latest = None
    return latest


def for_window(stripe_sub: dict, now: int) -> dict:
    """Expand once before closing a canceled subscription's window if only its invoice could extend it."""
    sub = with_discounts(stripe_sub)
    if sub.get('status') == 'canceled' and cancel_grace.needs_invoice_for_window(sub, now):
        return {**sub, 'latest_invoice': _read_invoice(sub['latest_invoice'])}
    return sub


def grace_end(stripe_sub: dict, now: int, invoice: dict | None = None) -> int | None:
    """Until when an immediately canceled subscription keeps its plan; None ends it now (``utils.cancel_grace``).

    Stripe IO (call off the event loop): reads the latest invoice unless the caller has it, and a paid invoice's
    charge for a refund of the time left (``utils.refunded_period``). A missing invoice counts as unpaid. Any
    other Stripe read failure raises so the webhook is retried rather than granting or revoking on a guess.
    """
    latest = invoice if invoice is not None else _read_invoice(stripe_sub.get('latest_invoice'))
    return cancel_grace.kept_until(stripe_sub, latest, now, lambda: refunded_period.period_refunded(stripe_sub, latest))
