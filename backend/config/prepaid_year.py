"""Prepaid Pro terms on Stripe subscriptions. Refunds and earlier fixed ends always win."""

from __future__ import annotations

from calendar import monthrange
from datetime import datetime, timezone
from typing import Mapping, Optional

YEAR_MONTHS = {'omi_shopify_pro_year_20261102': 12, 'omi_shopify_pro_2year_20261227': 24}
SHORT_MONTHS = {'31HHBoYp': 1, 'J772qq1M': 1, 'B5XN4vco': 3, '6Y0T3Rby': 3}
COUPON_IDS = frozenset(YEAR_MONTHS) | frozenset(SHORT_MONTHS)

# Support restores a cut-short year by extending the trial to about the year's end; a period that ends within a day
# of it already covers the year and is left as it is.
REACHES_YEAR_END_SECONDS = 86400

_RUNNING = ('trialing', 'active')


def _timestamp(value: object) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _coupon_id(discount: Mapping) -> object:
    # A discount carries its coupon directly, or under ``source`` on newer Stripe API versions.
    coupon = discount.get('coupon') or (discount.get('source') or {}).get('coupon')
    return coupon.get('id') if isinstance(coupon, Mapping) else coupon


def add_months(start: int, months: int, billing_anchor: Optional[int] = None) -> int:
    """Calendar months from a UTC anchor, clamped to the last day of the month."""
    date = datetime.fromtimestamp(start, timezone.utc)
    years, month = divmod(date.month - 1 + months, 12)
    year = date.year + years
    billing_day = datetime.fromtimestamp(billing_anchor, timezone.utc).day if billing_anchor else date.day
    day = min(billing_day, monthrange(year, month + 1)[1])
    return int(date.replace(year=year, month=month + 1, day=day).timestamp())


def year_end(stripe_sub: Mapping) -> Optional[int]:
    """When this subscription's prepaid year or two years end, or None."""
    discounts = [stripe_sub.get('discount'), *(stripe_sub.get('discounts') or [])]
    years = [d for d in discounts if isinstance(d, Mapping) and _coupon_id(d) in YEAR_MONTHS]
    return max((end for end in (_timestamp(d.get('end')) for d in years) if end is not None), default=None)


def term_end(stripe_sub: Mapping) -> Optional[int]:
    """Only extend billing through covered invoices. For an incompatible plan, cancellation
    stays at period end and cancel_grace grants the purchased time without another invoice.
    """
    end = year_end(stripe_sub)
    if end is not None or (stripe_sub.get('metadata') or {}).get('prepaid_days'):
        return end
    discounts = [stripe_sub.get('discount'), *(stripe_sub.get('discounts') or [])]
    for discount in discounts:
        if not isinstance(discount, Mapping):
            continue
        coupon = _coupon_id(discount)
        if not isinstance(coupon, str) or coupon not in SHORT_MONTHS:
            continue
        items = (stripe_sub.get('items') or {}).get('data') or []
        if len(items) != 1 or items[0].get('quantity', 1) != 1:
            return None
        price = items[0].get('price') or {}
        recurring = price.get('recurring') or {}
        if recurring.get('interval') != 'month' or recurring.get('interval_count', 1) != 1:
            return None
        details = discount.get('coupon') or (discount.get('source') or {}).get('coupon')
        if not isinstance(details, Mapping):
            return None
        currency = stripe_sub.get('currency') or price.get('currency')
        if not currency or currency != price.get('currency') or currency != details.get('currency'):
            return None
        if not 0 < (price.get('unit_amount') or 0) <= (details.get('amount_off') or 0):
            return None
        start = _timestamp(discount.get('start'))
        trial = _timestamp(stripe_sub.get('trial_end'))
        anchor = max(start or 0, trial or 0)
        months = SHORT_MONTHS[coupon]
        if months == 1 and stripe_sub.get('status') == 'active':
            # A once coupon still attached to an active plan has not yet paid its invoice.
            anchor = _timestamp(stripe_sub.get('current_period_end')) or 0
        if not anchor:
            return None
        if months == 1:
            # A once discount has no end. The first invoice after a trial uses it.
            billing_anchor = (
                _timestamp(stripe_sub.get('billing_cycle_anchor')) if stripe_sub.get('status') == 'active' else None
            )
            return add_months(anchor, 1, billing_anchor)
        # A long trial may outlast the discount before the third invoice.
        expiry = _timestamp(discount.get('end'))
        if expiry and expiry > add_months(anchor, months - 1):
            return add_months(anchor, months)
    return None


def kept_end(stripe_sub: Mapping) -> Optional[int]:
    """A fixed cancellation already set to the prepaid end."""
    end = term_end(stripe_sub)
    if end is None or stripe_sub.get('status') not in _RUNNING or stripe_sub.get('cancel_at_period_end') is True:
        return None
    return end if stripe_sub.get('cancel_at') == end else None


def cancel_end(stripe_sub: Mapping, now: int) -> Optional[int]:
    """Preserve the purchased term only when a period-end cancellation would cut it short."""
    end = term_end(stripe_sub)
    if end is None or end <= now or stripe_sub.get('status') not in _RUNNING or kept_end(stripe_sub) is not None:
        return None
    fixed_end = _timestamp(stripe_sub.get('cancel_at'))
    if fixed_end is not None and fixed_end < end and stripe_sub.get('cancel_at_period_end') is not True:
        return None
    period_end = _timestamp(stripe_sub.get('current_period_end'))
    if period_end is not None and period_end >= end - (REACHES_YEAR_END_SECONDS if year_end(stripe_sub) else 0):
        return None
    return end


def scheduled_cancel(stripe_sub: Mapping) -> bool:
    """A period-end cancellation whose future discounts must be checked on the attached schedule."""
    return (
        stripe_sub.get('cancel_at_period_end') is True
        and stripe_sub.get('status') in _RUNNING
        and bool(stripe_sub.get('schedule'))
    )


def cut_short(stripe_sub: Mapping, now: int) -> bool:
    """A cancel at period end that would end the prepaid term early (portal, Support or Dashboard)."""
    return stripe_sub.get('cancel_at_period_end') is True and cancel_end(stripe_sub, now) is not None
