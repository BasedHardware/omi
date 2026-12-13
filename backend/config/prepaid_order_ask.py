"""Ask once before a new app plan when the account already paid for a Shopify Pro year. Off by default.

A buyer of a Pro year on Shopify gets a single-use code by email (Sky Pilot). Some never open it and then
start a trial or buy Pro in the app, so they pay twice. Before a new Stripe Checkout the server looks up
fully paid Pro-year orders for the account's email and refuses the first attempt with a sentence that says
to use the code. A second attempt by the same account within ``ASKED_TTL_SECONDS`` goes through.

Nothing links an order to its code: the codes are a pre-minted pool and their Stripe metadata carries no
order or email. So "unused" is a guess: the account holds no subscription carrying that order
(``shopify_order``) and fewer redeemed Shopify codes than paid Pro years. Orders younger than
``MIN_ORDER_AGE_SECONDS`` are left out.

An owner is admitted when ``PREPAID_ORDER_ASK_ENABLED`` is on and the owner is on ``PREPAID_ORDER_ASK_OWNERS``
(owner tags, the first 12 hex of sha256(uid), comma-separated; ``*`` admits everyone; kept in Secret Manager,
never in Git) or inside ``PREPAID_ORDER_ASK_PERCENT`` of a stable uid hash. Pure module: env reads only.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence

from config import prepaid_year
from config.policy.batch import cohort_bucket

COHORT_SALT = 'prepaid-order-ask'
# The whole lookup (account email, Shopify orders, Stripe subscriptions) must answer within this, or the
# purchase goes through.
LOOKUP_TIMEOUT_SECONDS = 1.5
# A second attempt within this window goes through without a lookup; after it the account is asked again.
ASKED_TTL_SECONDS = 24 * 3600
# Buyers within a day of their order usually type the code on the Stripe page themselves, so only older orders ask.
MIN_ORDER_AGE_SECONDS = 24 * 3600
CODE = 'prepaid_year_unused'

# Shopify line titles of a Pro year (Omi Unlimited is Pro's earlier name). Months, free months and gift cards
# are not a year.
_YEAR_TITLE = re.compile(r'^omi (pro|unlimited)\b.*\b(1st year|yearly plan)\b', re.IGNORECASE)
# Older prepaid-year coupon (``once``): its discount leaves the subscription after the first invoice, so the
# metadata markers below are what still show the redemption.
_PREPAID_COUPON_IDS = prepaid_year.COUPON_IDS | {'PchpQw20'}
# Subscription metadata that shows a Shopify code (or Support's grant for an order) was used on the account.
_CODE_MARKERS = ('redeemed_promotion_code_id', 'prepaid_code_redemption', 'manual_redemption')


def enabled() -> bool:
    return os.getenv('PREPAID_ORDER_ASK_ENABLED', '').strip().lower() in ('1', 'true', 'on', 'yes')


def owner_tag(uid: str) -> str:
    return hashlib.sha256(str(uid).encode()).hexdigest()[:12]


def _percent() -> float:
    try:
        value = float(os.getenv('PREPAID_ORDER_ASK_PERCENT', '0'))
    except ValueError:
        return 0.0
    return min(100.0, max(0.0, value)) if math.isfinite(value) else 0.0


def owner_admitted(uid: str) -> bool:
    if not enabled() or not uid:
        return False
    listed = {tag.strip().lower() for tag in os.getenv('PREPAID_ORDER_ASK_OWNERS', '').split(',')}
    listed.discard('')
    if '*' in listed or owner_tag(uid) in listed:
        return True
    percent = _percent()
    return percent > 0 and cohort_bucket(uid, COHORT_SALT) < percent


def is_prepaid_year_coupon(coupon_id: object) -> bool:
    return coupon_id in _PREPAID_COUPON_IDS


def _amount(line: Mapping[str, Any]) -> float:
    try:
        return float(((line.get('discountedTotalSet') or {}).get('shopMoney') or {}).get('amount') or 0)
    except (TypeError, ValueError):
        return 0.0


def _quantity(line: Mapping[str, Any]) -> int:
    value = line.get('currentQuantity')
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def year_units(order: Mapping[str, Any]) -> int:
    """Pro years still on the order that someone paid for (refunded or removed lines have no current quantity)."""
    lines = ((order.get('lineItems') or {}).get('nodes')) or []
    return sum(
        _quantity(line)
        for line in lines
        if isinstance(line, Mapping)
        and line.get('requiresShipping') is False
        and _YEAR_TITLE.match(str(line.get('title') or ''))
        and _amount(line) > 0
    )


def _order_key(name: object) -> str:
    return str(name or '').strip().lstrip('#')


def old_enough(order: Mapping[str, Any], now: datetime) -> bool:
    """The order is at least ``MIN_ORDER_AGE_SECONDS`` old. An unreadable creation time counts as too new."""
    try:
        created = datetime.fromisoformat(str(order.get('createdAt') or ''))
    except ValueError:
        return False
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (now - created).total_seconds() >= MIN_ORDER_AGE_SECONDS


def paid_year_orders(orders: Sequence[Mapping[str, Any]], email: str, now: datetime) -> list[tuple[str, int]]:
    """(order name, Pro years) of this email's fully paid orders at least a day old, newest first. Fully paid:
    Shopify reads PAID (not partly paid, not partly or fully refunded) and the order is not cancelled."""
    wanted = (email or '').strip().casefold()
    if not wanted:
        return []
    found = []
    for order in orders:
        # Shopify's search matches loosely; only the exact order email counts.
        if str(order.get('email') or '').strip().casefold() != wanted:
            continue
        if order.get('displayFinancialStatus') != 'PAID' or order.get('cancelledAt'):
            continue
        if not old_enough(order, now):
            continue
        units = year_units(order)
        if units and _order_key(order.get('name')):
            found.append((str(order.get('createdAt') or ''), str(order['name']), units))
    found.sort(reverse=True)
    return [(name, units) for _, name, units in found]


def _discount_coupons(subscription: Mapping[str, Any]) -> list[object]:
    coupons = []
    for discount in [subscription.get('discount'), *(subscription.get('discounts') or [])]:
        if not isinstance(discount, Mapping):
            continue
        coupon = discount.get('coupon') or (discount.get('source') or {}).get('coupon')
        coupons.append(coupon.get('id') if isinstance(coupon, Mapping) else coupon)
    return coupons


def unused_order(
    orders: Sequence[Mapping[str, Any]], subscriptions: Sequence[Mapping[str, Any]], email: str, now: datetime
) -> Optional[str]:
    """The newest fully paid Pro-year order this account seems not to have used, or None.

    An order a subscription carries (metadata ``shopify_order``, Support's grants and extensions) is used. Every
    other subscription that redeemed a Shopify code (a code marker or the prepaid-year coupon) uses one paid year,
    since the server cannot tell which order a code came from."""
    paid = paid_year_orders(orders, email, now)
    if not paid:
        return None
    held = set()
    redeemed = 0
    for subscription in subscriptions:
        metadata = subscription.get('metadata') or {}
        if not isinstance(metadata, Mapping):
            metadata = {}
        if _order_key(metadata.get('shopify_order')):
            held.add(_order_key(metadata.get('shopify_order')))
        elif any(metadata.get(key) for key in _CODE_MARKERS) or any(
            is_prepaid_year_coupon(coupon) for coupon in _discount_coupons(subscription)
        ):
            redeemed += 1
    remaining = [(name, units) for name, units in paid if _order_key(name) not in held]
    if sum(units for _, units in remaining) <= redeemed:
        return None
    return remaining[0][0]


def ask_detail(order_name: str, email_verified: bool) -> str:
    """The refusal sentence. The order number only for a verified email: an unverified address may not be the
    buyer's."""
    order = f' with order #{_order_key(order_name)}' if email_verified and _order_key(order_name) else ''
    return (
        f'You already paid for a year of Omi Pro{order}. Use the code from your order email and pay nothing. '
        'If that year is for someone else, tap again to continue.'
    )
