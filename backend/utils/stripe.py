import os
import re
import time
from collections.abc import Mapping
from typing import Any, Callable, Dict, Optional, cast
from urllib.parse import urljoin

import pycountry
import stripe

from config import prepaid_year
from database import redis_db
from database.checkout_intents import AccountChanged
from utils.checkout_guard import AlreadySubscribed, create as guarded_checkout
from utils import local_currency, subscription_schedule_discounts
from utils.trial_reminder import checkout_trial_terms
import logging

logger = logging.getLogger(__name__)

stripe.api_key = os.getenv('STRIPE_API_KEY')
endpoint_secret = os.getenv('STRIPE_WEBHOOK_SECRET')
connect_secret = os.getenv('STRIPE_CONNECT_WEBHOOK_SECRET')
base_url = os.getenv('BASE_API_URL')
if base_url and not base_url.startswith(('http://', 'https://')):
    base_url = 'https://' + base_url

# Checkout's own price line must render the same currency string the app shows.
# The app formats every purchase amount as an explicit, locale-independent
# "US$269.91" (app/lib/utils/billing_price.dart). Stripe renders the same USD
# amount differently per session locale: 'en' -> "$269.91", 'de' -> "269,91 $",
# 'en-GB' -> "US$269.91". With 'auto' the cart followed the buyer's browser
# language, so a reviewer comparing the offer page against the cart saw a
# currency difference; Google Play rejected Android 1.0.587 (code 1560) for
# exactly that ("Currency differences with prominent display price"). Pinning
# the locale makes the cart deterministic and identical to the app. Verified
# against live Checkout renders for en, en-GB and de on 2026-11-16.
CHECKOUT_LOCALE = 'en-GB'


def create_product(name: str, description: str, image: str):
    """Create a new product in Stripe."""
    product = stripe.Product.create(
        name=name,
        description=description,
        images=[image] if image and len(image) > 0 else [],
        tax_code="txcd_10103000",  # saas
    )
    return product


def create_app_monthly_recurring_price(product_id: str, amount_in_cents: int, currency: str = 'usd'):
    """Create a price for the given product."""
    price = stripe.Price.create(
        unit_amount=amount_in_cents, currency=currency, product=product_id, recurring={'interval': 'month'}
    )
    return price


PROMOTION_ISSUANCE_METADATA_KEYS = (
    'attribution_schema',
    'attribution_source',
    'shopify_shop',
    'shopify_order_id',
    'bundle_order_line_item_id',
    'bundle_redemption_role',
)
PROMOTION_ATTRIBUTION_METADATA_KEYS = PROMOTION_ISSUANCE_METADATA_KEYS + ('bundle_promotion_code_id',)
_REQUIRED_ISSUANCE_METADATA_KEYS = tuple(
    key for key in PROMOTION_ISSUANCE_METADATA_KEYS if key != 'bundle_order_line_item_id'
)

_PROMOTION_ID = re.compile(r'^promo_[A-Za-z0-9_-]{1,246}$')
_SHOPIFY_SHOP = re.compile(r'^[A-Za-z0-9][A-Za-z0-9.-]{0,254}$')
_SHOPIFY_ORDER_ID = re.compile(r'^(?:[0-9]{1,32}|gid://shopify/Order/[0-9]{1,32})$')
_SHOPIFY_LINE_ITEM_ID = re.compile(r'^(?:[0-9]{1,32}|gid://shopify/LineItem/[0-9]{1,32})$')


def _object_dict(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if hasattr(value, 'to_dict'):
        converted = value.to_dict()
        if isinstance(converted, Mapping):
            return converted
    return {}


def _validated_issuance_metadata(metadata: Any, *, strict_optional_line: bool = False) -> Optional[Dict[str, str]]:
    """Return the complete issuer contract, or None for missing/invalid metadata."""
    if not isinstance(metadata, Mapping) or not any(key in metadata for key in PROMOTION_ISSUANCE_METADATA_KEYS):
        return None
    values = {key: metadata.get(key) for key in PROMOTION_ISSUANCE_METADATA_KEYS}
    if any(not isinstance(value, str) for value in values.values() if value is not None):
        return None
    if values['attribution_schema'] != '1' or values['attribution_source'] != 'shopify_bundle_code':
        return None
    if values['bundle_redemption_role'] not in ('self', 'gift', 'unknown'):
        return None
    if not _SHOPIFY_SHOP.fullmatch(values['shopify_shop'] or ''):
        return None
    if not _SHOPIFY_ORDER_ID.fullmatch(values['shopify_order_id'] or ''):
        return None
    line_item_id = values['bundle_order_line_item_id']
    if (line_item_id is not None or (strict_optional_line and 'bundle_order_line_item_id' in metadata)) and not (
        _SHOPIFY_LINE_ITEM_ID.fullmatch(line_item_id or '')
    ):
        return None
    return {key: value for key, value in values.items() if value is not None}


def promotion_code_attribution(promotion_code: Any) -> Dict[str, str]:
    """Validate optional, issuer-written Shopify provenance from a resolved PromotionCode.

    No client fields, shared-coupon inference, or partially valid attribution are accepted. Invalid
    or conflicting issuance metadata deliberately produces no attribution and never blocks billing.
    """
    promo = _object_dict(promotion_code)
    enabled = os.getenv('CONVERSION_BUNDLE_ATTRIBUTION_ENABLED', 'on').strip().lower() not in (
        'off',
        'false',
        '0',
        'no',
    )
    promo_id = promo.get('id')
    if not isinstance(promo_id, str) or not _PROMOTION_ID.fullmatch(promo_id):
        return {}
    # Only codes contractually constrained to one redemption are issuers of order
    # evidence. A shared or reusable PromotionCode is not unique order provenance.
    if isinstance(promo.get('max_redemptions'), bool) or promo.get('max_redemptions') != 1:
        return {}
    if enabled and not isinstance(promo.get('max_redemptions'), int):
        return {}
    issuance = _validated_issuance_metadata(promo.get('metadata'), strict_optional_line=enabled)
    if issuance is None:
        return {}

    promotion = promo.get('promotion')
    coupon = promo.get('coupon') or (promotion.get('coupon') if isinstance(promotion, Mapping) else None)
    coupon_metadata = coupon.get('metadata') if isinstance(coupon, Mapping) else None
    if isinstance(coupon_metadata, Mapping) and any(key in coupon_metadata for key in PROMOTION_ISSUANCE_METADATA_KEYS):
        # A Coupon only vetoes; it never supplies provenance. Partial assertions
        # must agree individually, while a full contract also agrees on line presence.
        if enabled and not all(key in coupon_metadata for key in _REQUIRED_ISSUANCE_METADATA_KEYS):
            agrees = all(
                isinstance(coupon_metadata[key], str) and key in issuance and coupon_metadata[key] == issuance[key]
                for key in PROMOTION_ISSUANCE_METADATA_KEYS
                if key in coupon_metadata
            )
        else:
            agrees = _validated_issuance_metadata(coupon_metadata, strict_optional_line=enabled) == issuance
        if not agrees:
            logger.warning('Ignoring conflicting promotion attribution metadata')
            return {}
    return {**issuance, 'bundle_promotion_code_id': promo_id}


def checkout_promotion_code_ids(session: Any) -> list[str]:
    """Extract only Stripe server-provided PromotionCode IDs from a completed Session."""
    session_dict = _object_dict(session)
    breakdown = (session_dict.get('total_details') or {}).get('breakdown') or {}
    discounts = breakdown.get('discounts') or []
    if not isinstance(discounts, list):
        return []
    promotion_ids = []
    for entry in discounts:
        discount = entry.get('discount') if isinstance(entry, Mapping) else None
        promotion = discount.get('promotion_code') if isinstance(discount, Mapping) else None
        if isinstance(promotion, str):
            promotion_id = promotion
        else:
            promotion_id = _object_dict(promotion).get('id')
        if (
            isinstance(promotion_id, str)
            and _PROMOTION_ID.fullmatch(promotion_id)
            and promotion_id not in promotion_ids
        ):
            promotion_ids.append(promotion_id)
    return promotion_ids


def subscription_promotion_code_ids(subscription: Any) -> list[str]:
    """Extract PromotionCode references from expanded Subscription discounts only."""
    subscription_dict = _object_dict(subscription)
    discounts = subscription_dict.get('discounts') or []
    legacy_discount = subscription_dict.get('discount')
    if legacy_discount:
        discounts = [*discounts, legacy_discount]
    promotion_ids = []
    for discount in discounts:
        promotion = discount.get('promotion_code') if isinstance(discount, Mapping) else None
        if isinstance(promotion, str):
            promotion_id = promotion
        else:
            promotion_id = _object_dict(promotion).get('id')
        if (
            isinstance(promotion_id, str)
            and _PROMOTION_ID.fullmatch(promotion_id)
            and promotion_id not in promotion_ids
        ):
            promotion_ids.append(promotion_id)
    return promotion_ids


def merge_promotion_attribution(
    metadata: Optional[Mapping[str, Any]], attribution: Optional[Mapping[str, str]]
) -> Dict[str, Any]:
    """Merge deterministic provenance without ever replacing a conflicting historical order."""
    merged = dict(metadata or {})
    attribution = attribution or {}
    if any(key in merged and merged[key] != value for key, value in attribution.items()):
        logger.warning('Preserving conflicting existing subscription attribution')
        return merged
    merged.update(attribution)
    return merged


def create_subscription_checkout_session(
    uid: str,
    price_id: str,
    idempotency_key: Optional[str] = None,
    customer_id: Optional[str] = None,
    promotion_code_id: Optional[str] = None,
    trial_period_days: Optional[int] = None,
    promotion_attribution: Optional[Mapping[str, str]] = None,
    local_currency_code: Optional[str] = None,
    coupon_id: Optional[str] = None,
    superwall_metadata: Optional[Mapping[str, str]] = None,
    checkout_platform: Optional[str] = None,
):
    """Create a Stripe Checkout session for a subscription.

    `superwall_metadata` marks a subscription sold by a Superwall paywall (utils.superwall_revenue);
    it only adds metadata keys and can never replace `uid` or `sub_type`.

    `coupon_id` applies a server-chosen coupon (the new-owner price) and, like a promotion code,
    hides Checkout's promotion-code field.

    `trial_period_days` starts the subscription with a free trial; Checkout still collects the
    card, and Stripe charges the first period when the trial ends unless the subscriber cancels.

    `local_currency_code` charges the Price's `currency_options` entry instead of its base
    currency (chosen by utils.local_currency.new_buyer_offer); a Price without it raises ValueError.
    """
    try:
        success_url = urljoin(base_url, 'v1/payments/success?session_id={CHECKOUT_SESSION_ID}')  # type: ignore[reportArgumentType]  # base_url validated at runtime
        cancel_url = urljoin(base_url, 'v1/payments/cancel')  # type: ignore[reportArgumentType]  # base_url validated at runtime

        # Pin the selected price's original currency as well as disabling FX.
        # Multi-currency Prices can otherwise select a presentment currency by IP.
        # Existing non-USD management/reactivation stays outside new Checkout.
        local_amount = None
        if local_currency_code:
            price = local_currency.retrieve_with_options(price_id)
            local_amount = local_currency.option_amount(price, local_currency_code)
            if local_amount is None:
                raise ValueError('local_currency_unavailable')
            currency = local_currency_code
        else:
            price = stripe.Price.retrieve(price_id)
            currency = price.currency.lower()

        # Only the narrow, server-derived allowlist can cross this boundary. Authentication
        # and plan ownership always win over attribution supplied by another internal caller.
        attribution = {
            key: promotion_attribution[key]
            for key in PROMOTION_ATTRIBUTION_METADATA_KEYS
            if promotion_attribution and key in promotion_attribution
        }
        metadata = {**attribution, **(superwall_metadata or {}), 'uid': uid, 'sub_type': 'unlimited'}

        metadata.pop('omi_checkout_platform', None)
        if checkout_platform in ('ios', 'android', 'web', 'macos', 'windows', 'linux'):
            metadata['omi_checkout_platform'] = checkout_platform

        # session creation parameters
        session_params: Dict[str, Any] = {
            'client_reference_id': uid,
            'payment_method_types': ['card'],
            'line_items': [
                {
                    'price': price_id,
                    'quantity': 1,
                },
            ],
            'mode': 'subscription',
            'currency': currency,
            # Pinned, not 'auto': the cart must render the same currency string
            # the app shows (see CHECKOUT_LOCALE). Language follows the pin.
            'locale': CHECKOUT_LOCALE if local_amount is None else local_currency.checkout_locale(currency),
            'success_url': success_url,
            'cancel_url': cancel_url,
            'metadata': dict(metadata),
            'subscription_data': {'metadata': dict(metadata)},
            # Charge in the price's own currency, the one every paywall shows. With the
            # account's Adaptive Pricing on, a non-US buyer who saw a USD price card was
            # charged a converted local-currency amount; Google Play rejected Android
            # release 1504 for that mismatch. It also keeps a promotion code's
            # minimum_amount evaluated against the USD-authored price (issue #23299).
            'adaptive_pricing': {'enabled': False},
        }

        submit_lines = []
        if trial_period_days:
            session_params['subscription_data']['trial_period_days'] = trial_period_days
            # The first charge is the most-disputed moment: say when and how much, above the button.
            recurring = getattr(price, 'recurring', None)
            submit_lines.append(
                checkout_trial_terms(
                    trial_period_days,
                    getattr(price, 'unit_amount', None) if local_amount is None else local_amount,
                    currency,
                    recurring.get('interval') if recurring else None,
                    money=None if local_amount is None else local_currency.display_money,
                )
            )
        if currency == 'usd':
            # Stripe owns its currency glyphs. Keep USD explicit even where its
            # hosted template uses a dollar glyph rather than the app's US$.
            submit_lines.append('All amounts are in USD (US dollars).')
        elif local_amount is not None:
            submit_lines.append(f'All amounts are in {currency.upper()}.')
        if submit_lines:
            session_params['custom_text'] = {'submit': {'message': ' '.join(submit_lines)}}

        if coupon_id:
            session_params['discounts'] = [{'coupon': coupon_id}]
        elif promotion_code_id:
            session_params['discounts'] = [{'promotion_code': promotion_code_id}]
        else:
            session_params['allow_promotion_codes'] = True

        if customer_id:
            session_params['customer'] = customer_id
            session_params['customer_update'] = {'name': 'auto', 'address': 'auto'}

        if idempotency_key:
            return stripe.checkout.Session.create(idempotency_key=idempotency_key, **session_params)
        return guarded_checkout(uid, session_params)
    except (AlreadySubscribed, AccountChanged):
        raise
    except stripe.error.InvalidRequestError:  # type: ignore[reportAttributeAccessIssue,reportUnknownMemberType]  # stripe.error exposed dynamically at runtime
        raise
    except ValueError as e:
        if str(e) == 'local_currency_unavailable':
            raise
        logger.error("Error creating checkout session: %s", type(e).__name__)
        return None
    except Exception as e:
        logger.error("Error creating checkout session: %s", type(e).__name__)
        return None


class CancellationUnconfirmed(Exception):
    """Stripe did not prove that this subscription has stopped renewing."""


def cancellation_confirmed(subscription) -> bool:
    status = subscription.get('status')
    return bool(status) and (
        status in TERMINAL_SUBSCRIPTION_STATUSES
        or subscription.get('cancel_at_period_end') is True
        or prepaid_year.kept_end(subscription) is not None
    )


def _ends_within_paid_time(subscription) -> bool:
    """A fixed end (a refund, a Support correction) inside the paid period, or inside a prepaid year that runs past it."""
    cancel_at, period_end = subscription.get('cancel_at'), subscription.get('current_period_end')
    if not isinstance(cancel_at, int) or not isinstance(period_end, int):
        return False
    return cancel_at <= max(period_end, prepaid_year.year_end(subscription) or 0)


def cancel_subscription(subscription_id: str, keep_until: Optional[int] = None) -> stripe.Subscription:
    """Schedule cancellation or reread Stripe when the subscription ends during the update.

    ``keep_until`` (``prepaid_year.cancel_end``) ends a prepaid year at the year's end instead of the period end.
    A subscription that already ends within its paid time keeps that end: Stripe would move it to the period's
    end, which bills the added time or cuts a prepaid year short. No proration, so an end set after the read is never billed either.
    """
    if keep_until is None:
        live = stripe.Subscription.retrieve(subscription_id)
        if _ends_within_paid_time(live):
            return live
    params: Dict[str, Any] = {'cancel_at': keep_until} if keep_until else {'cancel_at_period_end': True}
    params['proration_behavior'] = 'none'
    try:
        subscription = stripe.Subscription.modify(subscription_id, **params)
    except stripe.InvalidRequestError as error:
        if (error.user_message or '').rstrip('.') == (
            'A canceled subscription can only update its cancellation_details and metadata'
        ):
            subscription = stripe.Subscription.retrieve(subscription_id)
        else:
            raise
    if not cancellation_confirmed(subscription):
        raise CancellationUnconfirmed
    return subscription


def _schedule_id(schedule) -> str:
    return schedule if isinstance(schedule, str) else schedule['id']


def _extract_discount_coupon_id(discount: Mapping) -> Optional[str]:
    reference = discount.get('discount')
    if reference:
        # Stripe can return an unexpanded di_* ID. Never discard a phase of unknown value.
        coupon_id = (
            subscription_schedule_discounts.discount_coupon_id(reference) if isinstance(reference, Mapping) else None
        )
        if not coupon_id:
            raise CancellationUnconfirmed
        return coupon_id
    promo = discount.get('promotion_code')
    return subscription_schedule_discounts.discount_coupon_id(discount) or (
        subscription_schedule_discounts.discount_coupon_id(promo) if isinstance(promo, Mapping) else None
    )


def _prepaid_year_targets(phase: Mapping) -> set[Optional[str]]:
    """Return the prepaid item price IDs, with None for a phase-wide coupon."""
    targets: set[Optional[str]] = set()
    if subscription_schedule_discounts.discount_coupon_id(phase) in prepaid_year.COUPON_IDS:
        targets.add(None)
    for target in (phase, *(phase.get('items') or [])):
        for discount in target.get('discounts') or []:
            if isinstance(discount, Mapping) and _extract_discount_coupon_id(discount) in prepaid_year.COUPON_IDS:
                price = target.get('price')
                targets.add(price.get('id') if isinstance(price, Mapping) else price)
                break
    return targets


_SCHEDULE_EXPAND = [
    'phases.discounts.coupon',
    'phases.discounts.promotion_code.coupon',
    'phases.discounts.discount',
    'phases.items.discounts.coupon',
    # Stripe limits expansions to four levels. The promotion code carries the coupon ID.
    'phases.items.discounts.promotion_code',
    'phases.items.discounts.discount',
]


def _read_schedule(schedule_id: str) -> Mapping:
    return stripe.SubscriptionSchedule.retrieve(schedule_id, expand=_SCHEDULE_EXPAND)


def has_prepaid_year(subscription: Mapping, now: int) -> bool:
    """Check for paid time before checkout can immediately cancel a replaced subscription."""
    if (prepaid_year.year_end(subscription) or 0) > now:
        return True
    schedule = subscription.get('schedule')
    if not schedule:
        return False
    attached = _read_schedule(_schedule_id(schedule))
    phases = subscription_schedule_discounts.active_schedule_phases(attached)
    if not phases:
        raise CancellationUnconfirmed
    return any(phase['end_date'] > now and _prepaid_year_targets(phase) for phase in phases)


def _cancel_schedule(
    schedule_id: str,
    schedule: Mapping,
    subscription: Mapping,
    keep_until: Optional[int],
    now: int,
    *,
    before_write: Callable[[], None] | None = None,
) -> tuple[Optional[str], Optional[int]]:
    """Set the final phase and cancellation together so a lost response never detaches a renewing plan."""
    phases = subscription_schedule_discounts.active_schedule_phases(schedule)
    if not phases or phases[0]['start_date'] > now:
        raise CancellationUnconfirmed

    # Skip billable phases. A later purchase starts immediately after the preceding entitlement.
    retained = phases[:1]
    current_prepaid = _prepaid_year_targets(phases[0])
    if len(phases) == 1 or not _prepaid_year_targets(phases[1]):
        # Subscription discounts can be bare IDs even while the schedule proves a paid year.
        if keep_until is not None or not current_prepaid:
            retained[0]['end_date'] = keep_until or subscription['current_period_end']
    removed = []
    for phase in phases[1:]:
        if not _prepaid_year_targets(phase):
            removed.append(phase)
            continue
        if removed:
            start = retained[-1]['end_date']
            # The coupon covers 12 calendar months, including any leap day in the new interval.
            end_date = prepaid_year.anniversary(start)
            if phase.get('trial_end') == phase['end_date']:
                phase['trial_end'] = end_date
            elif phase.get('trial_end'):
                phase['trial_end'] += start - phase['start_date']
            phase['start_date'] = start
            phase['end_date'] = end_date
        retained.append(phase)
    end = retained[-1].get('end_date')
    if not end or end <= now or (keep_until is not None and end < keep_until):
        raise CancellationUnconfirmed

    params: Dict[str, Any] = {'end_behavior': 'cancel'}
    prepaid_phases = retained if current_prepaid else retained[1:]
    if prepaid_phases:
        params['expand'] = _SCHEDULE_EXPAND
    if removed or end != schedule['phases'][-1].get('end_date'):
        params['proration_behavior'] = 'none'
        params['phases'] = [
            subscription_schedule_discounts.serialize_schedule_phase(phase, is_first=i == 0, now=now)
            for i, phase in enumerate(retained)
        ]
    if before_write:
        before_write()
    try:
        updated = stripe.SubscriptionSchedule.modify(schedule_id, **params)
    except stripe.InvalidRequestError:
        raise
    except stripe.StripeError:
        # A lost response may still mean success. Only acknowledge a confirmed cancellation.
        try:
            updated = _read_schedule(schedule_id)
        except stripe.StripeError as error:
            raise CancellationUnconfirmed from error

    result = updated.get('phases') or []
    if updated.get('end_behavior') != 'cancel' or not result or result[-1].get('end_date') != end:
        raise CancellationUnconfirmed
    for phase in prepaid_phases:
        expected = _prepaid_year_targets(phase)
        if not any(
            p.get('start_date') == phase['start_date']
            and p.get('end_date') == phase['end_date']
            and expected <= _prepaid_year_targets(p)
            for p in result
        ):
            raise CancellationUnconfirmed
    forfeited = (
        schedule_id if any(subscription_schedule_discounts.phase_has_discount(phase) for phase in removed) else None
    )
    return forfeited, end if prepaid_phases or keep_until is not None else None


def cancel_scheduled_subscription(
    subscription_id: str,
    subscription: Mapping,
    keep_until: Optional[int],
    now: int,
    *,
    before_write: Callable[[], None] | None = None,
) -> tuple[Mapping, Optional[str], Optional[int]]:
    """Return the subscription, any forfeited promotion's schedule ID and the verified prepaid end."""
    schedule_id = _schedule_id(subscription['schedule'])
    # Releasing an unread schedule can forfeit a prepaid year. Keeping it can bill a paid phase.
    try:
        attached = _read_schedule(schedule_id)
    except stripe.StripeError:
        try:
            attached = _read_schedule(schedule_id)
        except stripe.StripeError as error:
            raise CancellationUnconfirmed from error

    try:
        forfeited, prepaid_end = _cancel_schedule(
            schedule_id, attached, subscription, keep_until, now, before_write=before_write
        )
    except stripe.InvalidRequestError:
        live = stripe.Subscription.retrieve(subscription_id)
        if live.get('status') in TERMINAL_SUBSCRIPTION_STATUSES:
            return live, None, None
        raise
    return subscription, forfeited, prepaid_end


def keep_prepaid_year(subscription_id: str, now: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Recheck external period-end cancellations before preserving a 100%-off prepaid year schedule or year."""
    live = stripe.Subscription.retrieve(subscription_id)
    now = int(time.time()) if now is None else now
    if live.get('schedule'):
        if not prepaid_year.scheduled_cancel(live):
            return None
        schedule_id = _schedule_id(live['schedule'])
        attached = _read_schedule(schedule_id)
        if not any(
            _prepaid_year_targets(phase)
            for phase in subscription_schedule_discounts.active_schedule_phases(attached)
            if phase['start_date'] > now or phase['end_date'] > (live.get('current_period_end') or now)
        ):
            return None
        _cancel_schedule(schedule_id, attached, live, prepaid_year.cancel_end(live, now), now)
        return stripe.Subscription.retrieve(subscription_id)
    if not prepaid_year.cut_short(live, now):
        return None
    kept = cancel_subscription(subscription_id, keep_until=prepaid_year.cancel_end(live, now))
    logger.info(f"Prepaid year cancel moved to the year's end: {subscription_id}")
    return kept.to_dict() if hasattr(kept, 'to_dict') else dict(kept)


# Stripe statuses in which a subscription can no longer bill the customer. Stripe rejects
# `cancel_at_period_end` on these ("A canceled subscription can only update its
# cancellation_details and metadata"), so callers that only need the goal state — the
# subscription is not billing — must ask Stripe rather than treat that 400 as a failure.
TERMINAL_SUBSCRIPTION_STATUSES = frozenset({'canceled', 'incomplete_expired'})


def cancel_subscription_for_account_deletion(subscription_id: str) -> None:
    """Cancel now for erasure; absent/terminal subscriptions already satisfy it.

    Transport/rate-limit/server errors propagate so the deletion task can retry.
    """
    try:
        subscription = stripe.Subscription.retrieve(subscription_id)
        if subscription.get('status') in TERMINAL_SUBSCRIPTION_STATUSES:
            return
        canceled = subscription.delete()
        if canceled.get('status') not in TERMINAL_SUBSCRIPTION_STATUSES:
            raise RuntimeError('Stripe immediate cancellation did not reach a terminal status')
    except stripe.InvalidRequestError as error:
        if error.code == 'resource_missing' or 'no such subscription' in str(error).lower():
            return
        # A concurrent cancellation can win between retrieve and delete. Verify
        # the goal state rather than accepting an arbitrary Stripe 400.
        try:
            subscription = stripe.Subscription.retrieve(subscription_id)
        except stripe.InvalidRequestError as read_error:
            if read_error.code == 'resource_missing' or 'no such subscription' in str(read_error).lower():
                return
            raise
        if subscription.get('status') not in TERMINAL_SUBSCRIPTION_STATUSES:
            raise error


def is_subscription_terminal(subscription_id: str) -> bool:
    """Whether Stripe currently reports the subscription in a terminal, non-billing state.

    Fails closed: an unreadable subscription or any non-terminal status returns False, so a
    caller never mistakes a transport error for a subscription that is already canceled. A
    subscription that does not exist at all (Stripe ``resource_missing``) is terminal: nothing
    can bill through an id Stripe does not know.
    """
    try:
        subscription = stripe.Subscription.retrieve(subscription_id)
    except stripe.InvalidRequestError as e:
        if getattr(e, 'code', None) == 'resource_missing' or getattr(e, 'http_status', None) == 404:
            # A subscription id Stripe has never heard of (a stale or synthetic id stored on the
            # user) cannot bill anyone, so the billing goal state is already met. Treating it as a
            # failure left account-deletion wipes retrying forever behind the auth fence.
            logger.warning(f"Subscription {subscription_id} does not exist in Stripe; treating as terminal")
            return True
        logger.error(f"Error retrieving subscription: {e}")
        return False
    except Exception as e:
        logger.error(f"Error retrieving subscription: {e}")
        return False
    return subscription.get('status') in TERMINAL_SUBSCRIPTION_STATUSES


def find_billable_subscription_ids(uid: str) -> list[str]:
    """Every non-terminal plan and marketplace-app subscription stamped with this account.

    The user document stores one plan subscription, so a second one is only found here.
    """
    if not stripe.api_key:
        return []
    subscriptions = stripe.Subscription.search(query=f"metadata['uid']:'{_search_escape(uid)}'")
    return [
        subscription.id
        for subscription in subscriptions.auto_paging_iter()
        if subscription.get('status') not in TERMINAL_SUBSCRIPTION_STATUSES
    ]


def find_bought_app_ids(uid: str) -> set[str]:
    """Every marketplace app this account ever subscribed to, including ended subscriptions and removed apps."""
    if not stripe.api_key:
        return set()
    subscriptions = stripe.Subscription.search(query=f"metadata['uid']:'{_search_escape(uid)}'", limit=100)
    app_ids = ((subscription.get('metadata') or {}).get('app_id') for subscription in subscriptions.auto_paging_iter())
    return {app_id for app_id in app_ids if app_id}


# incomplete/paused never billed and may reject cancel_at_period_end, so they are not cancel targets.
CANCELABLE_SUBSCRIPTION_STATUSES = frozenset({'active', 'trialing', 'past_due', 'unpaid'})


def plan_cancellation_ids(uid: str, customer_ids: set[str]) -> tuple[set[str], bool]:
    """Keep IDs from successful pages even when another page or source fails."""
    ids: set[str] = set()
    complete = True
    for customer in [None, *sorted(customer_ids)]:
        try:
            if customer is None:
                page = stripe.Subscription.search(query=f"metadata['uid']:'{_search_escape(uid)}'", limit=100)
            else:
                page = stripe.Subscription.list(customer=customer, status='all', limit=100)
            for sub in page.auto_paging_iter():
                if sub.get('status') in CANCELABLE_SUBSCRIPTION_STATUSES:
                    ids.add(sub['id'])
        except stripe.StripeError:
            complete = False
    return ids, complete


def find_app_subscription_ids(app_id: str, uid: str) -> list[str]:
    """Every billing subscription for this uid+app_id (payment links create one customer per purchase)."""
    if not stripe.api_key:
        return []
    query = f"metadata['uid']:'{_search_escape(uid)}' AND metadata['app_id']:'{_search_escape(app_id)}'"
    return [
        subscription.id
        for subscription in stripe.Subscription.search(query=query, limit=100).auto_paging_iter()
        if subscription.get('status') in CANCELABLE_SUBSCRIPTION_STATUSES
    ]


def app_subscription_is_cancelable(subscription_id: str) -> bool:
    """Read Stripe's current status for a subscription recorded at checkout."""
    try:
        subscription = stripe.Subscription.retrieve(subscription_id)
    except stripe.InvalidRequestError as error:
        if error.code == 'resource_missing' or error.http_status == 404:
            return False
        raise
    return subscription.get('status') in CANCELABLE_SUBSCRIPTION_STATUSES


def _search_escape(value: str) -> str:
    return value.replace('\\', '\\\\').replace("'", "\\'")


def find_app_subscription_by_customer_id(
    customer_id: str, app_id: str, uid: str, status_filter: str = 'all'
) -> Optional[Dict[str, Any]]:
    """Find app subscription using customer ID (fast path)."""
    try:
        subscriptions = stripe.Subscription.list(customer=customer_id, status=cast(Any, status_filter), limit=5)
        latest_subscription = None

        for sub in subscriptions.data:
            sub_dict = sub.to_dict()  # type: ignore[reportDeprecated, reportUnknownVariableType]  # legacy stripe to_dict
            if sub_dict.get('metadata', {}).get('app_id') == app_id and sub_dict.get('metadata', {}).get('uid') == uid:
                if latest_subscription is None or sub_dict.get('created', 0) > latest_subscription.get('created', 0):
                    latest_subscription = sub_dict

        return latest_subscription
    except Exception as e:
        logger.error(f"Error finding app subscription by customer ID {customer_id}: {e}")
        return None


def find_app_subscription_by_metadata(app_id: str, uid: str, status_filter: str = 'all') -> Optional[Dict[str, Any]]:
    """Find app subscription by searching metadata (slow path)."""
    try:
        subscriptions = stripe.Subscription.list(limit=100, status=cast(Any, status_filter))
        latest_subscription = None

        for sub in subscriptions.data:
            sub_dict = sub.to_dict()  # type: ignore[reportDeprecated, reportUnknownVariableType]  # legacy stripe to_dict
            if sub_dict.get('metadata', {}).get('app_id') == app_id and sub_dict.get('metadata', {}).get('uid') == uid:
                if latest_subscription is None or sub_dict.get('created', 0) > latest_subscription.get('created', 0):
                    latest_subscription = sub_dict

        return latest_subscription
    except Exception as e:
        logger.error(f"Error finding app subscription by metadata: {e}")
        return None


def modify_subscription(subscription_id: str, **kwargs: Any) -> Any:
    """Modify a Stripe subscription with given parameters. Raises on failure."""
    try:
        return stripe.Subscription.modify(subscription_id, **kwargs)
    except Exception as e:
        logger.error(f"Error modifying subscription {subscription_id}: {e}")
        raise


def create_app_payment_link(price_id: str, app_id: str, stripe_acc_id: str):
    """Create a payment link for the specified price."""
    payment_link = stripe.PaymentLink.create(
        line_items=[
            {
                'price': price_id,
                'quantity': 1,
            }
        ],
        transfer_data={
            'destination': stripe_acc_id,
        },
        subscription_data={'metadata': {'app_id': app_id}},
        metadata={'app_id': app_id},
    )
    return payment_link


def parse_event(payload: Any, sig_header: Any) -> Any:
    """Parse the Stripe event."""
    return stripe.Webhook.construct_event(payload, sig_header, endpoint_secret)  # type: ignore[reportUnknownMemberType]  # stripe Webhook.construct_event partially typed


def parse_connect_event(payload: Any, sig_header: Any) -> Any:
    """Parse the Stripe Connect event."""
    return stripe.Webhook.construct_event(payload, sig_header, connect_secret)  # type: ignore[reportUnknownMemberType]  # stripe Webhook.construct_event partially typed


def create_connect_account(uid: str, country: str):
    account = stripe.Account.create(
        controller={
            "stripe_dashboard": {
                "type": "express",
            },
            "fees": {"payer": "application"},
            "losses": {"payments": "application"},
        },
        country=country,
        tos_acceptance={"service_agreement": "full" if country == "US" else "recipient"},
        capabilities={"transfers": {"requested": True}},
        metadata={
            "uid": uid,
        },
        settings={
            "payouts": {
                "schedule": {"interval": "monthly", "monthly_anchor": 2},
            },
        },
    )

    # Generate the onboarding URL with dynamic return and refresh URLs
    account_links = stripe.AccountLink.create(
        account=account.id,
        refresh_url=urljoin(base_url, f"/v1/stripe/refresh/{account.id}"),  # type: ignore[reportArgumentType]  # base_url validated at runtime
        return_url=urljoin(base_url, f"/v1/stripe/return/{account.id}"),  # type: ignore[reportArgumentType]  # base_url validated at runtime
        type="account_onboarding",
    )

    return {"account_id": account.id, "url": account_links.url}


def refresh_connect_account_link(account_id: str):
    account_link = stripe.AccountLink.create(
        account=account_id,
        refresh_url=urljoin(base_url, f"/v1/stripe/refresh/{account_id}"),  # type: ignore[reportArgumentType]  # base_url validated at runtime
        return_url=urljoin(base_url, f"/v1/stripe/return/{account_id}"),  # type: ignore[reportArgumentType]  # base_url validated at runtime
        type="account_onboarding",
    )
    return {"account_id": account_id, "url": account_link.url}


def is_onboarding_complete(account_id: str):
    account = stripe.Account.retrieve(account_id)  # type: ignore[reportUnknownMemberType]  # stripe Account.retrieve partially typed
    return account.charges_enabled and account.payouts_enabled and account.details_submitted


# Stripe does not have any official API to get a list of supported countries for connect
def get_supported_countries():
    if countries := redis_db.get_generic_cache('stripe_supported_countries'):
        return countries
    country_codes: list[str] = []
    starting_after: str | None = None
    while True:
        kwargs: Dict[str, Any] = {"limit": 100}
        if starting_after:
            kwargs["starting_after"] = starting_after
        page = stripe.CountrySpec.list(**kwargs)
        country_codes.extend(c['id'] for c in page.data)
        if not page.has_more or not page.data:
            break
        starting_after = page.data[-1]['id']
    # Gibraltar is not supported by us since it does not allow transfers
    country_codes = [c for c in country_codes if c != "GI"]
    if "US" not in country_codes:
        country_codes.append("US")
    country_codes = sorted(set(country_codes))
    countries = [
        {"id": code, "name": country.name}
        for code in country_codes
        if (country := pycountry.countries.get(alpha_2=code)) is not None
    ]
    # cache in redis for 7 days since it does not change that often. Maybe cache it for 30 days?
    redis_db.set_generic_cache('stripe_supported_countries', countries, 604800)
    return countries


def cancel_and_refund_checkout_subscription(subscription_id: str) -> dict:
    """End a just-created subscription now and refund its first charge (Play already bills this user).

    Returns what was done. Raises on Stripe errors so the webhook is retried.
    """
    subscription = stripe.Subscription.retrieve(subscription_id, expand=['latest_invoice'])
    refunded = None
    invoice = subscription.get('latest_invoice') or {}
    if isinstance(invoice, str):
        invoice = stripe.Invoice.retrieve(invoice)
    if (invoice.get('amount_paid') or 0) > 0:
        payment_intent = invoice.get('payment_intent')
        charge = invoice.get('charge')
        if payment_intent:
            refunded = stripe.Refund.create(
                payment_intent=payment_intent if isinstance(payment_intent, str) else payment_intent['id'],
                idempotency_key=f'play-conflict-refund-{subscription_id}',
            ).get('id')
        elif charge:
            refunded = stripe.Refund.create(
                charge=charge if isinstance(charge, str) else charge['id'],
                idempotency_key=f'play-conflict-refund-{subscription_id}',
            ).get('id')
        else:
            raise RuntimeError('Paid invoice has no payment to refund')
    if subscription.get('status') not in TERMINAL_SUBSCRIPTION_STATUSES:
        stripe.Subscription.cancel(subscription_id)
    return {'subscription_id': subscription_id, 'refund_id': refunded, 'amount_paid': invoice.get('amount_paid') or 0}
