"""How long a plan outlives a Stripe subscription that ended before its term did (an immediate cancel).

Support's rule (Dec 13 2026), applied in this order. The answer is the date the plan is kept to, or None
when it ends now:

1. ``prepaid_code_redemption=1``: ends now. Refunded years and moved or new grants carry it.
2. Account deletion: never reaches this; the webhook stops before entitlement.
3. A paid Shopify term: the date on the subscription, whatever its latest invoice. A Shopify refund does
   not show in Stripe; a refunded term ends only through the marker.
   a. Code year (``config.prepaid_year``): the discount's end, which may lie past Stripe's period end.
   b. A Shopify term redeemed as a ``once`` coupon (the older year coupon, a monthly's first month, the Pro year
      and the bundle): the period its first invoice paid for (``current_period_end``). A repeating one (the
      first 3 months): the discount's end or the period end, the later.
   c. Support's paid-term extensions and older grants (``shopify_order``): the trial end, or rule 6's
      paid-through date when that is later.
4. An ordinary trial (latest invoice $0, no 100%-off discount): the trial end.
5. Any other $0 latest invoice (creator, free and other 100%-off codes): ends now.
6. Any other latest invoice: the period end if it is paid and no refund returned the unused time. A credit
   (negative total) is not $0, and neither is a plan change's invoice unless a 100%-off code made it $0: an
   in-app plan change bills at once, so after a downgrade the latest invoice is a credit for paid time.

Pure: the caller reads the latest invoice (line discounts expanded: a ``once`` coupon can sit on a line only) and
passes ``refunded``, called only for rule 6's date.
"""

from __future__ import annotations

from typing import Callable, Mapping, Optional

from config import prepaid_code_redeem, prepaid_year

# Shopify terms redeemed as a ``once`` coupon. Stripe takes it off the subscription after the first invoice, so
# only that invoice (or one of its lines) still names it; the term is the period that invoice paid for.
FIRST_INVOICE_TERM_COUPONS = frozenset(
    {
        'PchpQw20',  # the Shopify year before Nov 2 2026, 100% off
        '31HHBoYp',  # Omi Monthly: first month included
        '7Yu36kA7',  # Omi Pro Shopify, yearly
        'OJTiG8hS',  # omi Bundle, on the bundle's yearly price
    }
)
# Shopify terms redeemed as a repeating coupon: the term ends with the discount.
DISCOUNT_TERM_COUPONS = frozenset({'B5XN4vco'})  # first 3 months included
SHOPIFY_ORDER = 'shopify_order'


def _ts(value: object) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _discounts(*holders: object) -> list:
    """Expanded discounts on a subscription or an invoice and its lines (ids alone name no coupon)."""
    found = []
    for holder in holders:
        if not isinstance(holder, Mapping):
            continue
        lines = holder.get('lines')
        items = (lines.get('data') or []) if isinstance(lines, Mapping) else []
        line_discounts = [d for line in items if isinstance(line, Mapping) for d in line.get('discounts') or []]
        for discount in [holder.get('discount'), *(holder.get('discounts') or []), *line_discounts]:
            if isinstance(discount, Mapping):
                found.append(discount)
    return found


def _coupon(discount: Mapping) -> object:
    # A discount carries its coupon directly, or under ``source`` on newer Stripe API versions.
    return discount.get('coupon') or (discount.get('source') or {}).get('coupon')


def _coupon_id(discount: Mapping) -> object:
    coupon = _coupon(discount)
    return coupon.get('id') if isinstance(coupon, Mapping) else coupon


def _coupon_ids(*holders: object) -> set:
    return {_coupon_id(d) for d in _discounts(*holders)}


def _discount_end(coupon_ids: frozenset, *holders: object) -> Optional[int]:
    ends = (_ts(d.get('end')) for d in _discounts(*holders) if _coupon_id(d) in coupon_ids)
    return max((end for end in ends if end), default=None)


def _full_discount(*holders: object) -> bool:
    coupons = [_coupon(d) for d in _discounts(*holders)]
    return any(isinstance(c, Mapping) and (c.get('percent_off') or 0) >= 100 for c in coupons)


def _charged_nothing(stripe_sub: Mapping, invoice: object) -> bool:
    """The latest invoice was exactly $0 (rules 4 and 5). An invoice that states no amount reads as paid."""
    if not isinstance(invoice, Mapping):
        return False
    if invoice.get('billing_reason') == 'subscription_update' and not _full_discount(stripe_sub, invoice):
        return False
    amount = invoice.get('total')
    amount = amount if isinstance(amount, int) else invoice.get('amount_paid')
    return isinstance(amount, int) and amount == 0


def latest_end(stripe_sub: Mapping) -> Optional[int]:
    """The latest date any rule can keep this subscription to, read from the subscription alone."""
    ends = (
        stripe_sub.get('current_period_end'),
        stripe_sub.get('trial_end'),
        prepaid_year.year_end(stripe_sub),
        _discount_end(DISCOUNT_TERM_COUPONS, stripe_sub),
    )
    return max((end for end in map(_ts, ends) if end), default=None)


def kept_until(stripe_sub: Mapping, invoice: object, now: int, refunded: Callable[[], bool]) -> Optional[int]:
    """Until when an immediately canceled subscription keeps its plan; None ends it now (rules above)."""
    if prepaid_code_redeem.is_prepaid_subscription(stripe_sub):
        return None
    zero = _charged_nothing(stripe_sub, invoice)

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
    coupons = _coupon_ids(stripe_sub, invoice)
    if coupons & FIRST_INVOICE_TERM_COUPONS:
        return future(stripe_sub.get('current_period_end'))
    if coupons & DISCOUNT_TERM_COUPONS:
        return future(_discount_end(DISCOUNT_TERM_COUPONS, stripe_sub, invoice), stripe_sub.get('current_period_end'))
    if (stripe_sub.get('metadata') or {}).get(SHOPIFY_ORDER):
        return future(stripe_sub.get('trial_end'), paid_through())
    if not zero:
        return future(paid_through())
    trial_end, ended = _ts(stripe_sub.get('trial_end')), stripe_sub.get('ended_at') or stripe_sub.get('canceled_at')
    in_trial = trial_end is not None and (_ts(ended) or now) < trial_end
    return future(trial_end) if in_trial and not _full_discount(stripe_sub, invoice) else None
