"""How long a plan outlives a Stripe subscription that ended before its term did (an immediate cancel).

Support's rule (Dec 13 2026), applied in this order. The answer is the date the plan is kept to, or None
when it ends now:

1. ``prepaid_code_redemption=1``: ends now. Refunded years and moved or new grants carry it.
2. Account deletion: never reaches this; the webhook stops before entitlement.
3. A term paid in the shop (or owed): the date on the subscription, whatever its latest invoice. A Shopify
   refund does not show in Stripe; a refunded term ends only through the marker.
   a. Code year (``config.prepaid_year``): the discount's end, which may lie past Stripe's period end.
   b. A Shopify term redeemed as a coupon: the calendar months the shop sold (1, 3 or 12), counted from the trial
      end (from the start without a trial, or from when the code was added if later), or a later period end if
      Stripe billed it at $0. For repeating Pro codes the invoice must name the code and the period must start
      before its discount expires. A trial Support set to the paid days (``prepaid_days``) is the term itself.
      The older year coupon keeps the period its first invoice paid for.
   c. Support's paid-term extensions and older grants (``shopify_order``): the trial end, or rule 6's
      paid-through date when that is later.
   d. A free month owed for late shipping: still waiting on the subscription, a calendar month past the date the
      later rules give (trial end or paid-through date; nothing when they end it now) or past the $0 period of a
      shop term (b), which was paid in the shop; on the latest invoice, the period it made free.
   In b and d the later rules still apply when they give a later date. Both give the same date when the trial (in d
   also the period) runs out after a period-end cancel as when it is cut now. Every date comes from the Stripe
   subscription and invoice, never from the stored row, so a replayed event cannot add a month twice.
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


def _term_end(stripe_sub: Mapping, invoice: object) -> Optional[int]:
    """The end of a shop term: its months from the latest of the trial end, the start and the code's own start. A
    trial of ``prepaid_days`` is the term itself, not a week before it."""
    trial_end = _ts(stripe_sub.get('trial_end'))
    trial_is_term = trial_end is not None and bool((stripe_sub.get('metadata') or {}).get(PREPAID_DAYS))
    ends = []
    for discount in _discounts(stripe_sub, invoice):
        coupon_id = _coupon_id(discount)
        months = SHOP_TERM_MONTHS.get(coupon_id) if isinstance(coupon_id, str) else None
        starts = (trial_end, stripe_sub.get('start_date'), discount.get('start'))
        anchor = max((t for t in map(_ts, starts) if t), default=None)
        if months and anchor:
            ends.append(trial_end if trial_is_term else _add_months(anchor, months))
    return max(ends, default=None)


def _shop_renewal(stripe_sub: Mapping, invoice: object) -> bool:
    """A code added mid-period first pays for a renewal, which can outlast the discount."""
    start = _ts(stripe_sub.get('current_period_start'))
    return start is not None and any(
        _coupon_id(d) in REPEATING_SHOP_MONTHS and start < (_ts(d.get('end')) or 0) for d in _discounts(invoice)
    )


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


def latest_end(stripe_sub: Mapping) -> Optional[int]:
    """The latest date any rule can keep this subscription to, read from the subscription alone (an upper bound: a
    waiting free month needs the invoice to say whether the period was paid)."""
    period_end = _ts(stripe_sub.get('current_period_end'))
    ends = (
        _add_months(period_end, 1) if period_end and _free_month_waiting(stripe_sub) else period_end,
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

    def future(*ends: object, at: int = now) -> Optional[int]:
        end = max((e for e in map(_ts, ends) if e), default=None)
        return end if end is not None and end > at else None

    def paid_through(at: int) -> Optional[int]:
        end = future(stripe_sub.get('current_period_end'), at=at)
        paid = end is not None and isinstance(invoice, Mapping) and not zero and invoice.get('status') == 'paid'
        return end if paid and not refunded() else None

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
    # The term's own end, or the period it made $0; never earlier than the later rules (a plan Stripe charged keeps
    # what it paid for). A month still waiting made nothing $0 yet: it adds to what the later rules keep, or to the $0
    # period of a shop term. A trial or a period that ran out after a period-end cancel comes through here too and
    # gets the same date; to change that for every coupon, stop here when ``ended_at`` reached ``current_period_end``.
    free_month = _free_month_waiting(stripe_sub)
    if free_month and REPEATING_FREE_MONTH in _coupon_ids(invoice):
        trial_end = _ts(stripe_sub.get('trial_end'))
        free_month = trial_end is not None and trial_end == stripe_sub.get('current_period_end')
    term_end = _term_end(stripe_sub, invoice)
    repeating_shop = bool(coupons.intersection(REPEATING_SHOP_MONTHS))
    if repeating_shop:
        made_free = zero and _shop_renewal(stripe_sub, invoice)
    else:
        made_free = zero and (not free_month or bool(coupons & frozenset(SHOP_TERM_MONTHS)))
    at = _free_month_from(stripe_sub, now) if free_month else now
    kept = future(
        term_end if repeating_shop else None,
        stripe_sub.get('current_period_end') if made_free else None,
        later_rules(at),
        at=at,
    )
    return future(term_end, _add_months(kept, 1) if kept and free_month else kept)
