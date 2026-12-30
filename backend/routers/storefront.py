"""Versioned first-party plans sheet. Old payment and user APIs remain unchanged."""

from datetime import datetime, timezone
import math
import os
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
import stripe

import config.plan_catalog as catalog
from database import redis_db, users as users_db
from database.app_review_config import should_hide_subscription_ui
from models.users import Subscription
from models.storefront import StorefrontResponse, StorefrontUsage
from utils.other import endpoints as auth
from utils import local_currency, storefront_flags, subscription as subscription_utils
from utils.served_cancel_flag import with_served_cancel_flag
from utils.billing_currency import subscription_currency
from utils.observability.fallback import record_fallback
from utils.storefront import build_single_plan_storefront, build_storefront, load_ladder
from utils.storefront_copy import present_usage

router = APIRouter()


def _degraded(from_mode: str, to_mode: str) -> None:
    record_fallback(
        component='other', from_mode=from_mode, to_mode=to_mode, reason='provider_error', outcome='degraded'
    )


def _retrieve_price(price_id: str) -> dict[str, Any]:
    try:
        cache_key = f'stripe_price:{price_id}'
        price_data = redis_db.get_generic_cache(cache_key)
        if not price_data:
            price_data = stripe.Price.retrieve(price_id).to_dict_recursive()
            redis_db.set_generic_cache(cache_key, price_data, ttl=3600 * 24)
        binding = catalog.configured_ladder_prices().get(price_id)
        if binding:
            catalog.validate_ladder_price(price_id, price_data, allow_archived=True)
        return price_data
    except Exception:
        _degraded('storefront_price', 'hidden_price')
        raise


def _subscription_billing_currency(subscription: Subscription) -> str | None:
    """The Stripe subscription's currency once its Price carries any non-USD option.

    Independent of the switch and the table, so a rollback cannot show a subscriber the base
    price. A subscription's currency never changes, so it is cached.
    """
    subscription_id = subscription.stripe_subscription_id
    price_id = subscription.current_price_id
    if not subscription_id or not subscription_id.startswith('sub_') or not price_id:
        return None
    try:
        if not local_currency.foreign_options(local_currency.cached_price_with_options(price_id)):
            return None
        key = f'stripe_subscription_currency:{subscription_id}'
        cached = redis_db.get_generic_cache(key)
        if isinstance(cached, str) and cached:
            return cached
        currency = subscription_currency(stripe.Subscription.retrieve(subscription_id).to_dict())
        redis_db.set_generic_cache(key, currency, ttl=3600 * 24 * 30)
        return currency
    except Exception:
        _degraded('storefront_currency', 'hidden_price')
        return local_currency.UNKNOWN_CURRENCY


def _usage(uid: str, subscription: Subscription, locale: str | None = None) -> StorefrontUsage:
    plan_id = subscription.plan.value

    def rendered(kind: str, percent: float | None = None, reset_at: int | None = None) -> StorefrontUsage:
        return StorefrontUsage(
            **present_usage(plan_id=plan_id, kind=kind, percent=percent, reset_at=reset_at, locale=locale)
        )

    try:
        # W3 may provide a display-ready projection on the shared facade. Do not
        # guess units or denominators; only accept percentage/reset fields.
        projection = getattr(subscription_utils, 'get_usage_units', None)
        ladder_subscriber = subscription.plan.value not in {
            'unlimited',
            'unlimited_v2',
        } and subscription.current_price_id in (
            set(catalog.LADDER_V1_STRIPE_PRICES) | set(catalog.configured_ladder_prices())
        )
        if callable(projection) and (subscription.plan.value == 'basic' or ladder_subscriber):
            snapshot = projection(uid)
            percent = snapshot.get('budget_percent') if isinstance(snapshot, dict) else None
            reset = snapshot.get('reset_at') if isinstance(snapshot, dict) else None
            if (
                isinstance(percent, (int, float))
                and not isinstance(percent, bool)
                and math.isfinite(percent)
                and percent >= 0
                and type(reset) is int
                and reset > 0
            ):
                return rendered('usage_budget', float(percent), reset)
        if ladder_subscriber:
            return rendered('unavailable')
        # Existing legacy speech allowance; explicitly labelled so clients never
        # mistake it for the new shared-unit budget.
        limit = subscription_utils.transcription_allowance_seconds(subscription.plan)
        if limit is None or limit <= 0:
            return rendered('unavailable')
        usage = subscription_utils.get_monthly_usage_for_subscription(uid)
        used = usage.get('transcription_seconds')
        if type(used) is not int or used < 0:
            return rendered('unavailable')
        now = datetime.now(timezone.utc)
        reset = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=timezone.utc)
        return rendered('transcription', used * 100 / limit, int(reset.timestamp()))
    except Exception:
        _degraded('storefront_usage', 'unavailable_usage')
        return rendered('unavailable')


@router.get('/v2/payments/plans', response_model=StorefrontResponse, tags=['payments'])
def get_storefront(
    source: Optional[str] = Query(None, description='Paywall Opened source vocabulary (#21337)'),
    trigger: Optional[Literal['proactive_agent', 'screen_context', 'usage_budget', 'mcp_daily_cap']] = Query(None),
    locale: Optional[str] = Query(None, description='BCP 47 tag. Unknown locales fall back to en.'),
    uid: str = Depends(auth.with_rate_limit(auth.get_current_user_uid_no_byok_validation, 'storefront:plans')),
    x_app_platform: Optional[str] = Header(None, alias='X-App-Platform'),
    x_app_version: Optional[str] = Header(None, alias='X-App-Version'),
    x_storefront_region: Optional[str] = Header(None, alias=local_currency.REGION_HEADER),
):
    if not storefront_flags.enabled():
        raise HTTPException(status_code=404, detail='Storefront is not enabled')
    if should_hide_subscription_ui(uid, x_app_platform, x_app_version):
        return StorefrontResponse(catalog_revision=catalog.CATALOG_REVISION, show_subscription_ui=False)
    # Never provision a default record from a presentation endpoint.
    subscription = users_db.get_user_valid_subscription(uid, provision=False)
    if subscription is None:
        subscription = subscription_utils.get_default_basic_subscription()
    subscription = with_served_cancel_flag(subscription)
    # Omi Pro is the only plan sold: a buyer with no current paid subscription
    # gets a single-tier Omi Pro sheet on every platform (the ladder sheet has
    # no Omi Pro card). NEW_BUYER_SINGLE_PLAN_ENABLED=false restores the ladder.
    usage = _usage(uid, subscription, locale)
    single_plan = subscription_utils.new_buyer_single_plan_applies(subscription.plan)
    # A buyer with no paid plan sees the price in their approved local currency; anything
    # else keeps today's USD sheet (utils.local_currency). Default off.
    if subscription.plan.value == 'basic' and single_plan:
        price_ids = [
            price_id
            for price_id in (
                os.getenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID'),
                os.getenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID'),
            )
            if price_id
        ]
        try:
            offer = local_currency.new_buyer_offer(
                x_app_platform, x_storefront_region, lambda: users_db.get_stripe_customer_id(uid), price_ids
            )
        except Exception:
            _degraded('storefront_currency', 'base_currency')
            offer = local_currency.BuyerOffer()
        if offer.currency and offer.rows:
            localized = build_single_plan_storefront(
                catalog_revision=catalog.CATALOG_REVISION,
                subscription=subscription,
                usage=usage,
                retrieve_price=lambda price_id: (offer.rows or {})[price_id],
                trigger=trigger,
                locale=locale,
                local_offer=offer,
            )
            if localized is not None:
                return localized
    if single_plan:
        return build_single_plan_storefront(  # type: ignore[return-value]  # None only with a local currency
            catalog_revision=catalog.CATALOG_REVISION,
            subscription=subscription,
            usage=usage,
            retrieve_price=_retrieve_price,
            trigger=trigger,
            locale=locale,
        )
    # W3's generated declaration is absent until #21351 merges. No env prices
    # can accidentally become ladder-v1 just because they exist.
    configured = catalog.configured_ladder_prices()
    bindings = list(set(catalog.LADDER_V1_STRIPE_PRICES) | set(configured))
    recognized = [
        {
            'price_id': price_id,
            'plan_id': plan.value,
            'interval': catalog.RECOGNIZED_STRIPE_PRICE_INTERVALS[price_id],
            'entitlement_version': getattr(catalog, 'RECOGNIZED_STRIPE_ENTITLEMENT_VERSIONS', {}).get(
                price_id, 'legacy'
            ),
        }
        for price_id, plan in catalog.RECOGNIZED_STRIPE_PRICE_PLAN_TYPES.items()
    ]
    recognized.extend(configured.values())
    from config import ladder_v1 as policy
    from utils.ladder_v1 import account

    entitlement = account(uid, subscription)
    if (
        not policy.enabled('LADDER_V1_PRO_GATES_ENABLED')
        or entitlement is None
        or entitlement['plan_id'] in ('operator', 'architect')
    ):
        usage.pro_gates = []
    if trigger == 'mcp_daily_cap' and policy.mcp_daily_caps_enabled() and entitlement is not None:
        from database.ladder_v1 import daily_cap_reached

        try:
            usage.mcp_cap_reached = daily_cap_reached(
                uid, catalog.ENTITLEMENT_VERSIONS['ladder_v1']['mcp_daily_caps'][entitlement['plan_id']]
            )
        except Exception:
            _degraded('storefront_daily_cap', 'unavailable_usage')
    billed_currency = _subscription_billing_currency(subscription)
    return build_storefront(
        catalog_revision=catalog.CATALOG_REVISION,
        ladder=load_ladder(),
        bindings=bindings,
        recognized=recognized,
        subscription=subscription,
        retrieve_price=_retrieve_price,
        purchasable=subscription_utils.is_purchasable_price_id,
        usage=usage,
        source=source,
        trigger=trigger,
        locale=locale,
        **({'subscription_currency': billed_currency} if billed_currency else {}),
    )
