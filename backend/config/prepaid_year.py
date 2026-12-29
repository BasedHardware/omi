"""Shopify prepaid year: a year of Omi Pro bought on Shopify and redeemed in the app. Pure module: stdlib only.

The buyer redeems the Sky Pilot code at Stripe Checkout (often behind a 7-day trial) or onto a running trial
(``/v1/payments/redeem-code``). Either way the subscription carries a discount whose coupon is 100% off for 12
months, and Stripe keeps that discount's ``start`` (the redemption) and ``end`` (12 months later) from then on.
The discount's coupon id is the marker, not the code typed or any subscription metadata.

A cancel stops the renewal after the year. A cancel at period end during the trial used to end the subscription at
trial end, losing the paid year (Dec 2026). A period-end cancel of a prepaid year therefore ends it at the year's end
instead (Stripe ``cancel_at``). A cancel that ends the subscription now (a refund) is never moved.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import datetime, timezone
from typing import Mapping, Optional

# Stripe coupon ids of the Shopify prepaid year (Stripe coupon metadata: channel shopify-skypilot). The older
# PchpQw20 coupon is ``once`` with no end date and has had no active code since this one replaced it on Nov 2 2026.
COUPON_IDS = frozenset({'omi_shopify_pro_year_20261102'})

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


def anniversary(start: int) -> int:
    """End of a rescheduled prepaid year in UTC, clamping February 29 to February 28."""
    date = datetime.fromtimestamp(start, timezone.utc)
    year = date.year + 1
    day = min(date.day, monthrange(year, date.month)[1])
    return int(date.replace(year=year, day=day).timestamp())


def year_end(stripe_sub: Mapping) -> Optional[int]:
    """When this subscription's prepaid year ends (its discount's end: redemption + 12 months), or None."""
    discounts = [stripe_sub.get('discount'), *(stripe_sub.get('discounts') or [])]
    years = [d for d in discounts if isinstance(d, Mapping) and _coupon_id(d) in COUPON_IDS]
    return max((end for end in (_timestamp(d.get('end')) for d in years) if end is not None), default=None)


def kept_end(stripe_sub: Mapping) -> Optional[int]:
    """The prepaid year's end when a cancel already ends the subscription there, or None."""
    end = year_end(stripe_sub)
    if end is None or stripe_sub.get('status') not in _RUNNING or stripe_sub.get('cancel_at_period_end') is True:
        return None
    return end if stripe_sub.get('cancel_at') == end else None


def cancel_end(stripe_sub: Mapping, now: int) -> Optional[int]:
    """Where a cancel must end this subscription: the prepaid year's end, while a cancel at the period end would end
    the year early. None: cancel at the period end as usual (no prepaid year, the year is over, the period already
    reaches the year's end, or a cancel already ends it there), or a fixed earlier end (a refund) must stay."""
    end = year_end(stripe_sub)
    if end is None or end <= now or stripe_sub.get('status') not in _RUNNING or kept_end(stripe_sub) is not None:
        return None
    fixed_end = _timestamp(stripe_sub.get('cancel_at'))
    if fixed_end is not None and fixed_end < end and stripe_sub.get('cancel_at_period_end') is not True:
        return None
    period_end = _timestamp(stripe_sub.get('current_period_end'))
    if period_end is not None and period_end >= end - REACHES_YEAR_END_SECONDS:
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
    """A cancel at period end that would end the prepaid year early (portal, Support or Dashboard)."""
    return stripe_sub.get('cancel_at_period_end') is True and cancel_end(stripe_sub, now) is not None
