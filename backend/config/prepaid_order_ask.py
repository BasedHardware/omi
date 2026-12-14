"""Ask once before a new app plan when the account already paid for Omi Pro on Shopify. Off by default.

A Shopify buyer of a paid Pro term (a year, 3 months or a month) gets a single-use code by email (Sky Pilot). Some
never used it and then started a trial or bought Pro in the app, so they paid twice. Support now switches such plans
on itself: an hourly job (``omi-support-audit/tools/paid-twice/switch_on.py``) activates every paid, unused Shopify
Pro order whose email has a verified Omi account once its Omi is delivered, and turns the code off. Before a new
Stripe Checkout the server looks for such an order and refuses the first attempt with a sentence that says it will be
switched on. A second attempt by the same account within ``ASKED_TTL_SECONDS`` goes through.

The rule mirrors every skip of that job (``switch_on.py`` ``main``, with ``term`` and ``norm`` from ``daily.py``) so
the sentence's promise holds; whatever the server cannot decide lets the purchase through. This module judges the
orders and subscriptions; the account checks (one usable account for the email, an app profile, no deletion, no app
plan) are reads in ``utils/prepaid_order_ask.py``. The job reads each code's state from Sky Pilot, which the server
cannot: any code redeemed on the account (any promotion code at an app Checkout, a Shopify plan coupon, or Support's
markers) counts as this order's, the safe direction. An order a subscription carries (``shopify_order``) is used.
Orders younger than ``MIN_ORDER_AGE_SECONDS`` are left out. So are orders with an open return, and orders the job tags
``JOB_HOLD_TAG`` because the buyer's money question is open. Delivery only picks the sentence. The job acts within the
hour once Shopify shows the Omi delivered; it also asks the carrier's tracker (``arrived.py``), which the server cannot,
so a shipped Omi with no delivery after ``DELIVERED_AFTER_SECONDS`` gets a sentence without a time.

An owner is admitted when ``PREPAID_ORDER_ASK_ENABLED`` is on and the owner is on ``PREPAID_ORDER_ASK_OWNERS``
(owner tags, the first 12 hex of sha256(uid), comma-separated; ``*`` admits everyone; kept in Secret Manager,
never in Git) or inside ``PREPAID_ORDER_ASK_PERCENT`` of a stable uid hash. Pure module: env reads only.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import unicodedata
from dataclasses import dataclass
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
# Support's job reads orders created from here on (switch_on.py ``cache``); it never switches on an older one.
SUPPORT_JOB_SINCE = datetime(2026, 10, 1, tzinfo=timezone.utc)
# Shopify misses many carriers' deliveries (12 of 15 older "undelivered" orders had arrived): the job counts an Omi
# shipped this long ago as arrived when the carrier's tracker shows no events at all (arrived.py, Dec 13 2026).
DELIVERED_AFTER_SECONDS = 21 * 24 * 3600
# Support's job owns this Shopify order tag (hourly.py ``hold_tags``): it adds it while a return or a refund is open and
# removes it when that closes. The job switches nothing on meanwhile.
JOB_HOLD_TAG = 'pro-switch-hold'
# The job holds an order for this long after a return starts (switch_on.py ``return_open``).
RETURN_OPEN_SECONDS = 45 * 24 * 3600
_FINISHED_RETURNS = ('CLOSED', 'DECLINED')

# What the server knows about the Omi's delivery: Shopify shows it (or nothing ships), only the 21 days say so, or no.
DELIVERED = 'delivered'
PRESUMED = 'presumed'
NOT_DELIVERED = 'not_delivered'

# Coupons behind Shopify plan codes: the year (repeating, and the older ``once`` one), the first 3 months, the
# first month, and an unlabelled "Omi Pro Shopify" one. A ``once`` discount leaves the subscription after the first
# invoice, so the metadata markers below are what still show those redemptions.
_SHOPIFY_PLAN_COUPON_IDS = prepaid_year.COUPON_IDS | {'PchpQw20', 'B5XN4vco', '31HHBoYp', '7Yu36kA7'}
# Subscription metadata that shows a code (or Support's grant) was used on the account.
_CODE_MARKERS = ('redeemed_promotion_code_id', 'prepaid_code_redemption', 'manual_redemption')
# A subscription in one of these is an app plan (switch_on.py's ``live`` and ``own_sub`` checks).
LIVE_STATUSES = ('active', 'trialing', 'past_due', 'unpaid', 'paused')
_TERM_WORDS = {'year': 'a year', '3 months': '3 months', 'month': 'a month'}


@dataclass(frozen=True)
class Verdict:
    # unused, or why the purchase goes through: no_paid_plan, not_paid, disputed, job_hold, return_open, too_new,
    # free_month, term_unknown, gift, surname_unknown, has_plan, code_used
    outcome: str
    order_name: str = ''
    term: str = ''
    delivery: str = NOT_DELIVERED
    created: Optional[datetime] = None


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


def is_shopify_plan_coupon(coupon_id: object) -> bool:
    return coupon_id in _SHOPIFY_PLAN_COUPON_IDS


def _money(value: Any) -> float:
    try:
        return float(((value or {}).get('shopMoney') or {}).get('amount') or 0)
    except (TypeError, ValueError, AttributeError):
        return 0.0


def _quantity(line: Mapping[str, Any]) -> int:
    value = line.get('currentQuantity')
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _title(line: Mapping[str, Any]) -> str:
    return str(line.get('title') or '')


def _lines(order: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    nodes = (order.get('lineItems') or {}).get('nodes') or []
    return [line for line in nodes if isinstance(line, Mapping)]


def is_plan_line(line: Mapping[str, Any]) -> bool:
    """A digital Omi line still on the order (switch_on.py ``isplan``). Includes free months and any digital band."""
    title = _title(line)
    return (
        not line.get('requiresShipping')
        and 'Omi' in title
        and 'Protection' not in title
        and 'Gift Card' not in title
        and _quantity(line) > 0
    )


def _paid_plan_lines(order: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [line for line in _lines(order) if is_plan_line(line) and 'Free Month' not in _title(line)]


def term(titles: Sequence[str]) -> Optional[str]:
    """The paid Pro term these line titles name (daily.py ``term``), or None. Free months never count."""
    text = ' '.join(title for title in titles if 'Free Month' not in title)
    if 'Year' in text or '12 Months' in text:
        return 'year'
    if '3 Months' in text:
        return '3 months'
    if 'Month' in text:
        return 'month'
    return None


def order_email(order: Mapping[str, Any]) -> str:
    return str(order.get('email') or (order.get('customer') or {}).get('email') or '').strip().casefold()


def _time(value: object) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat(str(value or ''))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def old_enough(order: Mapping[str, Any], now: datetime) -> bool:
    """The order is at least ``MIN_ORDER_AGE_SECONDS`` old. An unreadable creation time counts as too new."""
    created = _time(order.get('createdAt'))
    return created is not None and (now - created).total_seconds() >= MIN_ORDER_AGE_SECONDS


def _order_key(name: object) -> str:
    return str(name or '').strip().lstrip('#')


def plan_orders(orders: Sequence[Mapping[str, Any]], email: str) -> list[Mapping[str, Any]]:
    """This email's orders with a plan line created since Support's job start (switch_on.py ``cache``), newest first.
    Shopify's search matches loosely; only the exact order email counts."""
    wanted = (email or '').strip().casefold()
    if not wanted:
        return []
    found = []
    for order in orders:
        created = _time(order.get('createdAt'))
        if order_email(order) != wanted or created is None or created < SUPPORT_JOB_SINCE:
            continue
        if _order_key(order.get('name')) and any(is_plan_line(line) for line in _lines(order)):
            found.append((created, order))
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [order for _, order in found]


def _surname(value: object) -> set[str]:
    """daily.py ``norm``: ASCII letters and spaces, lowercase, as words."""
    text = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode().lower()
    return set(re.sub(r'[^a-z ]', '', text).split())


def _ships(order: Mapping[str, Any]) -> bool:
    return any(line.get('requiresShipping') and _quantity(line) for line in _lines(order))


def gift_sign(order: Mapping[str, Any]) -> bool:
    """switch_on.py ``gift``: a Gift line, two or more Omis, two or more paid plans, or shipped to another surname."""
    lines = _lines(order)
    if any('Gift' in _title(line) for line in lines):
        return True
    devices = sum(
        _quantity(line)
        for line in lines
        if _title(line).strip().lower() == 'omi' or _title(line).startswith('Omi Gift Bundle')
    )
    if devices >= 2 or sum(_quantity(line) for line in _paid_plan_lines(order)) >= 2:
        return True
    own = _surname((order.get('billingAddress') or {}).get('lastName') or (order.get('customer') or {}).get('lastName'))
    shipped = _surname((order.get('shippingAddress') or {}).get('lastName'))
    return bool(own and shipped and not own & shipped)


def surname_unknown(order: Mapping[str, Any]) -> bool:
    """A shipped order without a readable shipping surname: the server cannot run the job's surname check (a token
    without customer-name access reads it as null), so it does not promise anything."""
    return _ships(order) and not _surname((order.get('shippingAddress') or {}).get('lastName'))


def _is_omi(title: str) -> bool:
    """arrived.py ``omi``: the device itself, not a band, charger, protection plan or Pro term."""
    if 'Gift Bundle' in title:
        return True
    lowered = title.lower()
    return 'omi' in lowered and not re.search('band|charger|protection|1st|month|year', lowered)


def _fulfilled_lines(fulfillment: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    nodes = (fulfillment.get('fulfillmentLineItems') or {}).get('nodes') or []
    return [(node or {}).get('lineItem') or {} for node in nodes]


def delivery(order: Mapping[str, Any], now: datetime) -> str:
    """Whether the Omi arrived, as far as Shopify shows it (arrived.py ``arrived``). Only fulfillments that hold the Omi
    count when the order has one: a band that came first is not the Omi."""
    if not _ships(order):
        return DELIVERED
    parts = [
        part
        for part in order.get('fulfillments') or []
        if isinstance(part, Mapping)
        and part.get('displayStatus') != 'CANCELED'
        and any(line.get('requiresShipping') for line in _fulfilled_lines(part))
    ]
    if any(_is_omi(_title(line)) for line in _lines(order)):
        parts = [part for part in parts if any(_is_omi(_title(line)) for line in _fulfilled_lines(part))]
    if any(part.get('deliveredAt') or part.get('displayStatus') == 'DELIVERED' for part in parts):
        return DELIVERED
    if any(part.get('displayStatus') in ('NOT_DELIVERED', 'FAILURE') for part in parts):
        return NOT_DELIVERED
    shipped = [moment for moment in (_time(part.get('createdAt')) for part in parts) if moment is not None]
    if any((now - moment).total_seconds() > DELIVERED_AFTER_SECONDS for moment in shipped):
        return PRESUMED
    return NOT_DELIVERED


def return_open(order: Mapping[str, Any], now: datetime) -> bool:
    """A return started in the last ``RETURN_OPEN_SECONDS`` that is not finished. An unreadable start counts as recent."""
    for item in (order.get('returns') or {}).get('nodes') or []:
        if not isinstance(item, Mapping) or item.get('status') in _FINISHED_RETURNS:
            continue
        started = _time(item.get('createdAt'))
        if started is None or (now - started).total_seconds() < RETURN_OPEN_SECONDS:
            return True
    return False


def _discount_coupons(subscription: Mapping[str, Any]) -> list[object]:
    coupons = []
    for discount in [subscription.get('discount'), *(subscription.get('discounts') or [])]:
        if not isinstance(discount, Mapping):
            continue
        coupon = discount.get('coupon') or (discount.get('source') or {}).get('coupon')
        coupons.append(coupon.get('id') if isinstance(coupon, Mapping) else coupon)
    return coupons


def judge(
    orders: Sequence[Mapping[str, Any]], subscriptions: Sequence[Mapping[str, Any]], email: str, now: datetime
) -> Verdict:
    """Whether Support's job would switch a Shopify plan of this verified email on, as far as the server can see."""
    held = set()
    code_used = has_plan = False
    for subscription in subscriptions:
        metadata = subscription.get('metadata') or {}
        if not isinstance(metadata, Mapping):
            metadata = {}
        has_plan = has_plan or subscription.get('status') in LIVE_STATUSES
        if _order_key(metadata.get('shopify_order')):
            held.add(_order_key(metadata.get('shopify_order')))
        elif any(metadata.get(key) for key in _CODE_MARKERS) or any(
            is_shopify_plan_coupon(coupon) for coupon in _discount_coupons(subscription)
        ):
            code_used = True
    found = plan_orders(orders, email)
    open_orders = [order for order in found if _order_key(order.get('name')) not in held]
    if not open_orders:
        return Verdict('code_used' if found else 'no_paid_plan')
    order = open_orders[0]
    paid = _paid_plan_lines(order)
    status = order.get('displayFinancialStatus')
    if not paid or sum(_money(line.get('discountedTotalSet')) for line in paid) <= 0:
        return Verdict('no_paid_plan')
    if order.get('cancelledAt') or status != 'PAID' or _money(order.get('totalRefundedSet')) > 0:
        return Verdict('not_paid')
    if order.get('disputes'):
        return Verdict('disputed')
    if JOB_HOLD_TAG in (order.get('tags') or []):
        return Verdict('job_hold')
    if return_open(order, now):
        return Verdict('return_open')
    if not old_enough(order, now):
        return Verdict('too_new')
    if any('Free Month' in _title(line) and _quantity(line) for line in _lines(order)):
        return Verdict('free_month')  # the job leaves these to a person (switch_on.py "also has a free month")
    plan_term = term([_title(line) for line in paid])
    if plan_term is None:
        return Verdict('term_unknown')
    if len(open_orders) > 1 or gift_sign(order):
        return Verdict('gift')  # several Pro orders on one email: switch_on.py ``gift``
    if surname_unknown(order):
        return Verdict('surname_unknown')
    if has_plan:
        return Verdict('has_plan')
    if code_used:
        return Verdict('code_used')
    return Verdict('unused', str(order.get('name')), plan_term, delivery(order, now), _time(order.get('createdAt')))


def ask_detail(order_name: str, plan_term: str, omi_delivery: str) -> str:
    """Support's sentence: what was paid, not to pay again, and when Support's job switches it on. A time is promised
    only where the job keeps it."""
    paid = (
        f'You already paid for {_TERM_WORDS[plan_term]} of Omi Pro with order #{_order_key(order_name)}, '
        "so please don't pay again. "
    )
    if omi_delivery == DELIVERED:
        return (
            paid + "We'll switch it on for you, usually within an hour. If it isn't on by then, write to help@omi.me."
        )
    if omi_delivery == PRESUMED:
        return paid + "We'll switch it on for you, or write to you if something is missing."
    return (
        paid
        + "We'll switch it on for you after your Omi is delivered. "
        + "If it isn't on a day after delivery, write to help@omi.me."
    )
