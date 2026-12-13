"""How long a plan outlives a Stripe subscription that ended before its term did (an immediate cancel).

Support's rule (Dec 13 2026), applied in this order. The answer is the date the plan is kept to, or None
when it ends now:

1. ``prepaid_code_redemption=1``: ends now. Refunded years and moved or new grants carry it.
2. Account deletion: never reaches this; the webhook stops before entitlement.
3. A term paid in the shop (or owed): the date on the subscription, whatever its latest invoice. A Shopify
   refund does not show in Stripe; a refunded term ends only through the marker.
   a. Code year (``config.prepaid_year``): the discount's end, which may lie past Stripe's period end.
   b. A Shopify term redeemed as a coupon: the calendar months the shop sold (1, 3 or 12), counted from the trial
      end (from the start without a trial, or from when the code was added if later), or the end of a period Stripe
      billed at $0, whichever is later. The older year coupon: the period its first invoice paid for.
   c. Support's paid-term extensions and older grants (``shopify_order``): the trial end, or rule 6's
      paid-through date when that is later.
   d. A free month owed for late shipping: still waiting on the subscription, a calendar month past the current
      period (the trial end in a trial); on the latest invoice, the period it made free.
   In b and d the later rules still apply when they give a later date.
4. An ordinary trial (latest invoice $0, no 100%-off discount): the trial end.
5. Any other $0 latest invoice (creator, free and comp codes, or any other code that brought it to $0): ends now.
6. Any other latest invoice: the period end if it is paid and no refund returned the unused time. A credit
   (negative total) is not $0, and neither is a plan change's invoice unless a 100%-off code made it $0: an
   in-app plan change bills at once, so after a downgrade the latest invoice is a credit for paid time.

Pure: the caller reads the latest invoice (line discounts expanded: a ``once`` coupon can sit on a line only) and
passes ``refunded``, called only for rule 6's date.
"""

from __future__ import annotations

import calendar
from datetime import datetime, timezone
from typing import Callable, Mapping, Optional

from config import prepaid_code_redeem, prepaid_year

# The Shopify year before Nov 2 2026 (100% off, once): only its first invoice names it, so the term is the period
# that invoice paid for. Live, every such subscription is active with a 365-day period.
FIRST_INVOICE_YEAR_COUPONS = frozenset({'PchpQw20'})
# Shopify terms redeemed as an amount-off coupon, by the calendar months the shop sold.
SHOP_TERM_MONTHS = {
    '31HHBoYp': 1,  # Omi Monthly: first month included
    'B5XN4vco': 3,  # first 3 months included (its discount ends about a week early after a trial: not used)
    '7Yu36kA7': 12,  # Omi Pro Shopify, yearly
    'OJTiG8hS': 12,  # omi Bundle, yearly
}
# Free months Stripe takes off the next invoice (once): a month owed, not yet given while still on the subscription.
FREE_MONTH_COUPONS = frozenset({'J772qq1M'})  # Late shipping: 1 free month Omi Pro
TERM_COUPONS = frozenset(SHOP_TERM_MONTHS) | FREE_MONTH_COUPONS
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


# The same arithmetic as ``utils.prepaid_code_redemption.add_months``; that module reaches Stripe and Firestore.
def _add_months(ts: int, months: int) -> int:
    """``ts`` plus calendar months in UTC, as Stripe adds them: the day stops at the month's end (Jan 31 -> Feb 28)."""
    start = datetime.fromtimestamp(ts, tz=timezone.utc)
    years, month = divmod(start.month - 1 + months, 12)
    year = start.year + years
    day = min(start.day, calendar.monthrange(year, month + 1)[1])
    return int(start.replace(year=year, month=month + 1, day=day).timestamp())


def _term_end(stripe_sub: Mapping, invoice: object) -> Optional[int]:
    """The end of a shop term (its months from the latest of the trial end, the start and the code's own start), or of
    a free month still waiting on the subscription (a month past the current period)."""
    ends = []
    for discount in _discounts(stripe_sub, invoice):
        coupon_id = _coupon_id(discount)
        months = SHOP_TERM_MONTHS.get(coupon_id) if isinstance(coupon_id, str) else None
        starts = (stripe_sub.get('trial_end'), stripe_sub.get('start_date'), discount.get('start'))
        anchor = max((t for t in map(_ts, starts) if t), default=None)
        if months and anchor:
            ends.append(_add_months(anchor, months))
    period_end = _ts(stripe_sub.get('current_period_end'))
    if period_end and _coupon_ids(stripe_sub) & FREE_MONTH_COUPONS:
        ends.append(_add_months(period_end, 1))
    return max(ends, default=None)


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
        _term_end(stripe_sub, None),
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

    def later_rules() -> Optional[int]:
        """Rules 3c to 6."""
        if (stripe_sub.get('metadata') or {}).get(SHOPIFY_ORDER):
            return future(stripe_sub.get('trial_end'), paid_through())
        if not zero:
            return future(paid_through())
        trial_end = _ts(stripe_sub.get('trial_end'))
        ended = stripe_sub.get('ended_at') or stripe_sub.get('canceled_at')
        in_trial = trial_end is not None and (_ts(ended) or now) < trial_end
        return future(trial_end) if in_trial and not _full_discount(stripe_sub, invoice) else None

    year = future(prepaid_year.year_end(stripe_sub))
    if year is not None:
        return year
    coupons = _coupon_ids(stripe_sub, invoice)
    if coupons & FIRST_INVOICE_YEAR_COUPONS:
        return future(stripe_sub.get('current_period_end'))
    if not coupons & TERM_COUPONS:
        return later_rules()
    # The term's own end, or the period it made $0; never earlier than the later rules (a plan Stripe charged keeps
    # what it paid for).
    return future(_term_end(stripe_sub, invoice), stripe_sub.get('current_period_end') if zero else None, later_rules())
