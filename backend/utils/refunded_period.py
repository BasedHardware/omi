"""Whether an early-canceled subscription's period payment went back to the customer.

The paid-through cancel grace (``routers/payment.py``) keeps a plan to ``current_period_end`` after a
subscription is canceled early, because the customer paid for that period. A refund, or a
post-payment credit note, on the period's invoice gives that money back. Once what came back covers
the time left after the cancel, the grace has nothing to stand on and the plan ends now.

Partial refunds: the grace ends only when the amount returned is at least the unused share of the
period at the cancel, less one day for rounding. A full refund and Stripe's own prorated refund both
meet it. A smaller refund (goodwill, a price correction) leaves the rest of the period paid for, so the
plan stays to the period end as before. A $0 invoice (trial, 100% coupon) has nothing to refund.

A period that ran to its own end has no time left to give back; it counts as returned only when all of its
payment came back. Only a free month still owed after such a period asks (``utils.cancel_grace``).
"""

import stripe

from utils.billing_reads import stripe_read

DAY = 86400


def _ts(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _ended_at(stripe_sub):
    return stripe_sub.get('ended_at') or stripe_sub.get('canceled_at')


def ended_early(stripe_sub) -> bool:
    """A canceled subscription that ended before its current period did (an immediate cancel)."""
    ended, period_end = _ended_at(stripe_sub), stripe_sub.get('current_period_end')
    return stripe_sub.get('status') == 'canceled' and _ts(ended) and _ts(period_end) and ended < period_end


def returned_covers_unused(stripe_sub, amount_paid: int, returned: int) -> bool:
    """Pure: ``returned`` covers the period's time left at the cancel (less a day) of ``amount_paid``."""
    if amount_paid <= 0 or returned <= 0 or not ended_early(stripe_sub):
        return False
    start, end = stripe_sub.get('current_period_start'), stripe_sub['current_period_end']
    if not _ts(start) or end <= start:
        return returned >= amount_paid
    time_left = end - max(_ended_at(stripe_sub), start) - DAY
    return returned * (end - start) >= amount_paid * time_left


def period_refunded(stripe_sub, invoice) -> bool:
    """Whether ``invoice``, a canceled subscription's paid latest invoice, returned the unused time (all of the
    payment when the period ran to its end).

    Stripe IO: reads the invoice's charge when it carries only its id, so call it off the event loop. A
    read failure raises so the webhook is retried instead of deciding on a guess. A credit note that
    refunds also refunds the charge, so the larger of the two amounts is what came back.
    """
    amount_paid = invoice.get('amount_paid') or 0
    if amount_paid <= 0 or stripe_sub.get('status') != 'canceled':
        return False
    charge = invoice.get('charge')
    if isinstance(charge, str):
        charge = stripe_read(stripe.Charge.retrieve, 'charges', 'retrieve', charge) if charge else None
    refunded = (charge.get('amount_refunded') or 0) if charge is not None else 0
    returned = max(refunded, invoice.get('post_payment_credit_notes_amount') or 0)
    if not ended_early(stripe_sub):
        return returned >= amount_paid
    return returned_covers_unused(stripe_sub, amount_paid, returned)
