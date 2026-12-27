"""How long a plan outlives a Stripe subscription that ended before its term did (an immediate cancel).

Support's rule (Dec 13 2026), applied in this order. The answer is the date the plan is kept to, or None
when it ends now:

1. ``prepaid_code_redemption=1``: ends now. Refunded years and moved or new grants carry it.
2. Account deletion: never reaches this; the webhook stops before entitlement.
3. A term paid in the shop (or owed): the date on the subscription, whatever its latest invoice. A Shopify
   refund does not show in Stripe; a refunded term ends only through the marker.
   a. Code year (``config.prepaid_year``): the discount's end, which may lie past Stripe's period end.
   b. A Shopify coupon keeps the calendar months sold (1, 3 or 12) from the trial end, subscription start
      or later redemption. For a repeating Pro code redeemed mid-cycle, count from the first billing boundary
      at or after redemption, unless the payment for that period was refunded. After renewal only the latest
      invoice is visible, so honor the full term. Either the subscription or the invoice can name the code.
      Older coupons also keep a later period billed at $0. A trial Support set to the paid days (``prepaid_days``)
      is the term itself. The older year coupon keeps the period its first invoice paid for.
   c. Support's paid-term extensions and older grants (``shopify_order``): the trial end, or rule 6's
      paid-through date when that is later.
   d. A free month owed for late shipping: still waiting on the subscription, a calendar month past the date the
      later rules give (trial end or paid-through date; nothing when they end it now) or past a repeating shop term or
      the $0 period of an older shop term (b), which was paid in the shop; on the latest invoice, the period it made free.
   In b and d the later rules still apply when they give a later date. Both give the same date when the trial (in d
   also the period) runs out after a period-end cancel as when it is cut now. Every date comes from the Stripe
   subscription and invoice, never from the stored row, so a replayed event cannot add a month twice.
4. An ordinary trial (latest invoice $0, no 100%-off discount): the trial end.
5. Any other $0 latest invoice (creator, free and comp codes, or any other code that brought it to $0): ends now.
6. Any other latest invoice: the period end if it is paid and no refund returned the unused time. A credit
   (negative total) is not $0, and neither is a plan change's invoice unless a 100%-off code made it $0: an
   in-app plan change bills at once, so after a downgrade the latest invoice is a credit for paid time.

Pure: the caller reads the latest invoice (line discounts expanded: a ``once`` coupon can sit on a line only) and
passes ``refunded``, called only for a paid period (rules 3b and 6).
"""

from __future__ import annotations

import calendar
from datetime import datetime, timezone
from functools import cache
from typing import Callable, Mapping, Optional

from config import prepaid_code_redeem, prepaid_year

# The Shopify year before Nov 2 2026 (100% off, once): only its first invoice names it, so the term is the period
# that invoice paid for. Live, every such subscription is active with a 365-day period.
FIRST_INVOICE_YEAR_COUPONS = frozenset({'PchpQw20'})
# A repeating Pro discount can expire partway through the last month it paid for.
REPEATING_SHOP_MONTHS = {
    'omi_shopify_pro_month_20261217': 1,
    'omi_shopify_pro_3month_20261217': 3,
}
SHOP_TERM_MONTHS = {
    **REPEATING_SHOP_MONTHS,
    '31HHBoYp': 1,  # Omi Monthly: first month included
    'B5XN4vco': 3,  # first 3 months included (its discount ends about a week early after a trial: not used)
    '7Yu36kA7': 12,  # Omi Pro Shopify, yearly
    'OJTiG8hS': 12,  # omi Bundle, yearly
}
# The once coupon leaves the subscription on use. The repeating one can stay through its free month.
REPEATING_FREE_MONTH = 'omi_late_ship_month_20261217'
FREE_MONTH_COUPONS = frozenset({'J772qq1M', REPEATING_FREE_MONTH})
TERM_COUPONS = frozenset(SHOP_TERM_MONTHS) | FREE_MONTH_COUPONS
SHOPIFY_ORDER = 'shopify_order'
PREPAID_DAYS = 'prepaid_days'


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


def _billing_term_end(stripe_sub: Mapping, redeemed: int, months: int) -> int:
    """Count from the first eligible renewal without losing the billing day when that renewal is clamped."""
    anchor = _ts(stripe_sub.get('billing_cycle_anchor'))
    if not anchor:
        # Of two adjacent boundaries, at most one is clamped (Jan 31 -> Feb 28 -> Mar 31).
        dates = map(_ts, (stripe_sub.get('current_period_start'), stripe_sub.get('current_period_end')))
        anchor = max(
            (t for t in dates if t), key=lambda t: datetime.fromtimestamp(t, timezone.utc).day, default=redeemed
        )
    cycle = datetime.fromtimestamp(anchor, timezone.utc)
    start = datetime.fromtimestamp(redeemed, timezone.utc)
    offset = 12 * (start.year - cycle.year) + start.month - cycle.month
    if _add_months(anchor, offset) < redeemed:
        offset += 1
    return _add_months(anchor, offset + months)


def _term_end(stripe_sub: Mapping, invoice: object, refunded: Optional[Callable[[], bool]] = None) -> Optional[int]:
    trial_end = _ts(stripe_sub.get('trial_end'))
    trial_is_term = trial_end and (stripe_sub.get('metadata') or {}).get(PREPAID_DAYS)
    signup = _ts(stripe_sub.get('start_date'))
    start = max(trial_end or 0, signup or 0)
    ends = []
    for discount in _discounts(stripe_sub, invoice):
        coupon_id = _coupon_id(discount)
        months = SHOP_TERM_MONTHS.get(coupon_id) if isinstance(coupon_id, str) else None
        anchor = max(start, _ts(discount.get('start')) or 0)
        if not months or not anchor:
            continue
        if trial_is_term:
            return trial_end
        if coupon_id in REPEATING_SHOP_MONTHS and anchor > start:
            # Stripe can timestamp a signup discount slightly after the subscription starts. Keep this short: whoever
            # pays by card and then redeems a code minutes later has bought both months.
            if signup and anchor <= signup + 60:
                ends.append(_add_months(start, months))
                continue
            in_period = (
                (_ts(stripe_sub.get('current_period_start')) or 0)
                < anchor
                < (_ts(stripe_sub.get('current_period_end')) or 0)
            )
            if in_period and refunded is None:
                # Both dates can clamp to the same day at different hours. Bound either refund outcome.
                ends.append(_add_months(anchor, months))
            if not (in_period and refunded and refunded()):
                ends.append(_billing_term_end(stripe_sub, anchor, months))
                continue
        ends.append(_add_months(anchor, months))
    return max(ends, default=None)


def _free_month_waiting(stripe_sub: Mapping) -> bool:
    return bool(_coupon_ids(stripe_sub) & FREE_MONTH_COUPONS)


def _free_month_from(stripe_sub: Mapping, now: int) -> int:
    """The moment whose kept date a waiting free month is added to. A trial or a period that ran out counts as cut
    just before its end, so both ways of cancelling give the month."""
    period_end = _ts(stripe_sub.get('current_period_end'))
    return min(now, period_end - 1) if period_end else now


def _full_discount(*holders: object, trial: bool = False) -> bool:
    coupons = [_coupon(d) for d in _discounts(*holders)]
    # A late-shipping month can appear on the trial invoice before it covers a renewal.
    return any(
        isinstance(c, Mapping)
        and (c.get('percent_off') or 0) >= 100
        and not (trial and c.get('id') == REPEATING_FREE_MONTH)
        for c in coupons
    )


def _charged_nothing(stripe_sub: Mapping, invoice: object) -> bool:
    """The latest invoice was exactly $0 (rules 4 and 5). An invoice that states no amount reads as paid."""
    if not isinstance(invoice, Mapping):
        return False
    if invoice.get('billing_reason') == 'subscription_update' and not _full_discount(stripe_sub, invoice):
        return False
    amount = invoice.get('total')
    amount = amount if isinstance(amount, int) else invoice.get('amount_paid')
    return isinstance(amount, int) and amount == 0


def latest_end(stripe_sub: Mapping, invoice: object = None) -> Optional[int]:
    """Upper bound before checking payment or refunds. Include an invoice-only term when available."""
    if invoice is None:
        invoice = stripe_sub.get('latest_invoice')
    ends = (
        stripe_sub.get('current_period_end'),
        stripe_sub.get('trial_end'),
        prepaid_year.year_end(stripe_sub),
        _term_end(stripe_sub, invoice),
    )
    end = max((end for end in map(_ts, ends) if end), default=None)
    return _add_months(end, 1) if end and _free_month_waiting(stripe_sub) else end


def needs_invoice_for_window(stripe_sub: Mapping, now: int) -> bool:
    """Only a hidden shop term can reopen an otherwise expired window."""
    if not isinstance(stripe_sub.get('latest_invoice'), str) or prepaid_code_redeem.is_prepaid_subscription(stripe_sub):
        return False
    # Checkout and in-app redemption record the promotion id, not the coupon it applied.
    metadata = stripe_sub.get('metadata') or {}
    if not (
        metadata.get('redeemed_promotion_code_id') or metadata.get(SHOPIFY_ORDER) or _free_month_waiting(stripe_sub)
    ):
        return False
    end = latest_end(stripe_sub)
    return (
        end is not None
        and end <= now < _add_months(end, max(SHOP_TERM_MONTHS.values()))
        and not _coupon_ids(stripe_sub).intersection(SHOP_TERM_MONTHS)
    )


def kept_until(stripe_sub: Mapping, invoice: object, now: int, refunded: Callable[[], bool]) -> Optional[int]:
    """Until when an immediately canceled subscription keeps its plan; None ends it now (rules above)."""
    if prepaid_code_redeem.is_prepaid_subscription(stripe_sub):
        return None
    zero = _charged_nothing(stripe_sub, invoice)

    def future(*ends: object, at: int = now) -> Optional[int]:
        end = max((e for e in map(_ts, ends) if e), default=None)
        return end if end is not None and end > at else None

    paid = isinstance(invoice, Mapping) and not zero and invoice.get('status') == 'paid'

    @cache
    def paid_period_refunded() -> bool:
        return paid and refunded()

    def paid_through(at: int) -> Optional[int]:
        end = future(stripe_sub.get('current_period_end'), at=at)
        return end if end and paid and not paid_period_refunded() else None

    def later_rules(at: int = now) -> Optional[int]:
        """Rules 3c to 6, as they stood at ``at``."""
        if (stripe_sub.get('metadata') or {}).get(SHOPIFY_ORDER):
            return future(stripe_sub.get('trial_end'), paid_through(at), at=at)
        if not zero:
            return paid_through(at)
        trial_end = _ts(stripe_sub.get('trial_end'))
        ended = min(_ts(stripe_sub.get('ended_at')) or _ts(stripe_sub.get('canceled_at')) or at, at)
        in_trial = trial_end is not None and ended < trial_end
        return future(trial_end, at=at) if in_trial and not _full_discount(stripe_sub, invoice, trial=True) else None

    year = future(prepaid_year.year_end(stripe_sub))
    if year is not None:
        return year
    coupons = _coupon_ids(stripe_sub, invoice)
    if coupons & FIRST_INVOICE_YEAR_COUPONS:
        return future(stripe_sub.get('current_period_end'))
    if not coupons & TERM_COUPONS:
        return later_rules()
    # A waiting month follows a repeating shop term even if Stripe has not billed its first renewal.
    # Older shop coupons keep the $0 period they paid for.
    free_month = _free_month_waiting(stripe_sub)
    if free_month and REPEATING_FREE_MONTH in _coupon_ids(invoice):
        trial_end = _ts(stripe_sub.get('trial_end'))
        free_month = trial_end is not None and trial_end == stripe_sub.get('current_period_end')
    term_end = _term_end(stripe_sub, invoice, paid_period_refunded)
    repeating_shop = bool(coupons.intersection(REPEATING_SHOP_MONTHS))
    made_free = zero and not repeating_shop and (not free_month or bool(coupons.intersection(SHOP_TERM_MONTHS)))
    at = _free_month_from(stripe_sub, now) if free_month else now
    kept = future(
        term_end if repeating_shop else None,
        stripe_sub.get('current_period_end') if made_free else None,
        later_rules(at),
        at=at,
    )
    return future(term_end, _add_months(kept, 1) if kept and free_month else kept)
