"""How long a plan outlives a Stripe subscription that ended before its term did (an immediate cancel).

Support's rule (Dec 13 2026), applied in this order. The answer is the date the plan is kept to, or None
when it ends now:

1. ``prepaid_code_redemption=1``: ends now. Refunded years and moved or new grants carry it.
2. Account deletion: never reaches this; the webhook stops before entitlement.
3. A paid Shopify term: the date on the subscription, whatever its latest invoice. A Shopify refund does
   not show in Stripe; a refunded term ends only through the marker.
   a. Code year (``config.prepaid_year``): the discount's end, which may lie past Stripe's period end.
   b. The older ``once`` year coupon: the period its first invoice paid for (``current_period_end``).
   c. Support's paid-term extensions and older grants (``shopify_order``): the trial end, or rule 6's
      paid-through date when that is later.
4. An ordinary trial (latest invoice $0, no 100%-off discount): the trial end.
5. Any other $0 latest invoice (creator, free and other 100%-off codes): ends now.
6. A latest invoice above $0: the period end if it is paid and no refund returned the unused time.

Pure: the caller reads the latest invoice and passes ``refunded``, called only for rule 6's date.
"""

from __future__ import annotations

from typing import Callable, Mapping, Optional

from config import prepaid_code_redeem, prepaid_year

# The Shopify year coupon before Nov 2 2026. Being ``once``, Stripe takes it off the subscription after the first
# invoice, so only that invoice still names it; live, every such subscription is active with a 365-day period.
FIRST_INVOICE_YEAR_COUPONS = frozenset({'PchpQw20'})
SHOPIFY_ORDER = 'shopify_order'


def _ts(value: object) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _coupons(*holders: object) -> list:
    """Coupons (expanded objects or ids) of the discounts on a subscription or invoice."""
    coupons = []
    for holder in holders:
        if not isinstance(holder, Mapping):
            continue
        for discount in [holder.get('discount'), *(holder.get('discounts') or [])]:
            if isinstance(discount, Mapping):
                coupons.append(discount.get('coupon') or (discount.get('source') or {}).get('coupon'))
    return coupons


def _coupon_ids(*holders: object) -> set:
    return {c.get('id') if isinstance(c, Mapping) else c for c in _coupons(*holders)}


def _full_discount(*holders: object) -> bool:
    return any(isinstance(c, Mapping) and (c.get('percent_off') or 0) >= 100 for c in _coupons(*holders))


def zero_invoice(invoice: object) -> bool:
    """The invoice charged nothing. An invoice that states no amount reads as paid, as before this rule."""
    if not isinstance(invoice, Mapping):
        return False
    amount = invoice.get('total')
    amount = amount if isinstance(amount, int) else invoice.get('amount_paid')
    return isinstance(amount, int) and amount <= 0


def latest_end(stripe_sub: Mapping) -> Optional[int]:
    """The latest date any rule can keep this subscription to, read from the subscription alone."""
    ends = (stripe_sub.get('current_period_end'), stripe_sub.get('trial_end'), prepaid_year.year_end(stripe_sub))
    return max((end for end in map(_ts, ends) if end), default=None)


def kept_until(stripe_sub: Mapping, invoice: object, now: int, refunded: Callable[[], bool]) -> Optional[int]:
    """Until when an immediately canceled subscription keeps its plan; None ends it now (rules above)."""
    if prepaid_code_redeem.is_prepaid_subscription(stripe_sub):
        return None
    zero = zero_invoice(invoice)

    def future(*ends: object) -> Optional[int]:
        end = max((e for e in map(_ts, ends) if e), default=None)
        return end if end is not None and end > now else None

    def paid_through() -> Optional[int]:
        end = future(stripe_sub.get('current_period_end'))
        paid = end is not None and isinstance(invoice, Mapping) and not zero and invoice.get('status') == 'paid'
        return end if paid and not refunded() else None

    year = future(prepaid_year.year_end(stripe_sub))
    if year is not None:
        return year
    if _coupon_ids(stripe_sub, invoice) & FIRST_INVOICE_YEAR_COUPONS:
        return future(stripe_sub.get('current_period_end'))
    if (stripe_sub.get('metadata') or {}).get(SHOPIFY_ORDER):
        return future(stripe_sub.get('trial_end'), paid_through())
    if not zero:
        return future(paid_through())
    trial_end, ended = _ts(stripe_sub.get('trial_end')), stripe_sub.get('ended_at') or stripe_sub.get('canceled_at')
    in_trial = trial_end is not None and (_ts(ended) or now) < trial_end
    return future(trial_end) if in_trial and not _full_discount(stripe_sub, invoice) else None
