"""Shopify and late-shipping codes whose Stripe product also covers annual Pro."""

from collections.abc import Mapping
from typing import Any

import stripe

from config.prepaid_year import SHORT_MONTHS
from config.plan_catalog import PlanType, RECOGNIZED_STRIPE_PRODUCT_PLAN_TYPES, resolve_stripe_price_plan

# Other 100% repeating coupons (e.g. creator codes) have their own terms.
MONTHLY_ONLY = frozenset(
    {
        *SHORT_MONTHS,
        'omi_shopify_pro_month_20261217',
        'omi_late_ship_month_20261217',
        'omi_shopify_pro_3month_20261217',
    }
)
WRONG_PLAN = 'This code is for the monthly Omi Pro plan.'


def _field(obj: Any, name: str) -> Any:
    return obj.get(name) if isinstance(obj, Mapping) else getattr(obj, name, None)


def requires_monthly_pro(promotion_or_discount: Any) -> bool:
    # Stripe returns either a coupon id or an expanded coupon. Newer API versions
    # nest it under promotion (PromotionCode) or source (Discount).
    coupon = _field(promotion_or_discount, 'coupon')
    if not coupon:
        source = _field(promotion_or_discount, 'promotion') or _field(promotion_or_discount, 'source')
        coupon = _field(source, 'coupon')
    return (coupon if isinstance(coupon, str) else _field(coupon, 'id')) in MONTHLY_ONLY


def is_monthly(price: Any) -> bool:
    recurring = _field(price, 'recurring')
    return _field(recurring, 'interval') == 'month' and _field(recurring, 'interval_count') == 1


def is_pro(price: Any) -> bool:
    product = _field(price, 'product')
    product_id = product if isinstance(product, str) else _field(product, 'id')
    if product_id in RECOGNIZED_STRIPE_PRODUCT_PLAN_TYPES:
        return RECOGNIZED_STRIPE_PRODUCT_PLAN_TYPES[product_id] == PlanType.unlimited_v2
    try:
        return resolve_stripe_price_plan(_field(price, 'id')) == PlanType.unlimited_v2
    except ValueError:
        return False


def is_monthly_pro(price: Any) -> bool:
    return is_monthly(price) and is_pro(price)


def has_monthly_coupon(subscription: dict) -> bool:
    discount = subscription.get('discount')
    if discount and requires_monthly_pro(discount):
        return True
    discounts = subscription.get('discounts') or []
    if not discount and any(isinstance(d, str) for d in discounts):
        discounts = stripe.Subscription.retrieve(subscription['id'], expand=['discounts']).get('discounts') or []
    return any(requires_monthly_pro(d) for d in discounts)
