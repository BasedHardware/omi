"""One discounted renewal for a paid Omi Pro subscriber. All amounts come from Stripe."""

import hashlib
import json
import logging
import time
from calendar import monthrange
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import stripe
from redis.exceptions import RedisError

from config import plan_catalog, prepaid_code_redeem
from utils import auto_monthly_rule, cancel_flow_offer, offer_redemption, yearly_switch_price_test

logger = logging.getLogger(__name__)

_APPLIED = 'paid_renewal'
_RECEIPT = 'omi_paid_renewal_receipt'


@dataclass(frozen=True)
class Quote:
    quote_id: str
    plan: str
    amount: int
    regular: int
    currency: str
    due: int
    renews: int
    today: int = 0


def coupon_spec(plan: str, regular: int) -> dict[str, Any]:
    """Internal coupons are provisioned separately. A request can never create a coupon or a promotion code."""
    if type(regular) is int and regular > 100:
        if plan == 'month':
            return {
                'id': f'omi-cancel-month-100-usd-{regular}',
                'duration': 'once',
                'amount_off': regular - 100,
                'currency': 'usd',
            }
        if plan == 'year':
            return {'id': 'omi-cancel-year-half-usd', 'duration': 'once', 'percent_off': 50}
    raise ValueError('unsupported_price')


def _owner(uid: str, sub: dict[str, Any], customer: dict[str, Any]) -> None:
    if (
        not uid
        or not isinstance(sub.get('metadata'), dict)
        or sub['metadata'].get('uid') != uid
        or sub['metadata'].get('app_id')
        or customer['metadata'].get('uid', uid) != uid
        or sub['customer'] != customer['id']
    ):
        raise ValueError('wrong_owner')


def _price(sub: dict[str, Any], customer: dict[str, Any]) -> dict[str, Any]:
    meta, claims = sub['metadata'], customer['metadata']
    if (
        sub['status'] != 'active'
        or (sub.get('trial_end') or 0) > time.time()
        or sub['current_period_end'] <= time.time()
        or not sub['latest_invoice']
        or sub['cancel_at_period_end'] is not False
        or sub['cancel_at'] is not None
        or sub.get('canceled_at')
        or sub.get('schedule')
        or sub.get('pending_update')
        or sub.get('pause_collection')
        or sub.get('pending_invoice_item_interval')
        or sub.get('billing_thresholds')
        or sub['collection_method'] != 'charge_automatically'
        or sub['currency'] != 'usd'
        or sub['automatic_tax']['enabled'] is not False
        or sub['default_tax_rates']
        or sub['discounts']
        or sub.get('discount')
        or customer['discount']
        or customer.get('discounts')
        or customer['balance'] != 0
        or customer['delinquent'] is not False
        or prepaid_code_redeem.is_prepaid_subscription(sub)
        or meta.get(auto_monthly_rule.MOVED_KEY)
        or meta.get('omi_yearly_switch')
        or meta.get(yearly_switch_price_test.ARM_METADATA_KEY)
        or meta.get(offer_redemption.STAY_APPLIED)
        or meta.get(offer_redemption.CANCEL_APPLIED)
        or claims.get(offer_redemption.STAY_CLAIM)
    ):
        raise ValueError('ineligible')
    # A failed subscription write can be resumed only for the same paid quote, never a legacy claim.
    claimed = claims.get(offer_redemption.CANCEL_CLAIM)
    pending = claims.get(offer_redemption.PAID_RENEWAL_CLAIM)
    if (claimed or pending) and (claimed != sub['id'] or not pending):
        raise ValueError('already_used')

    (item,) = sub['items']['data']
    price = item['price']
    recurring = price['recurring']
    if (
        sub['items']['has_more'] is not False
        or item['quantity'] != 1
        or item.get('discounts')
        or item.get('tax_rates')
        or item.get('billing_thresholds')
        or price['currency'] != 'usd'
        or price['billing_scheme'] != 'per_unit'
        or price.get('transform_quantity')
        or plan_catalog.RECOGNIZED_STRIPE_PRODUCT_PLAN_TYPES.get(
            price.get('product'), plan_catalog.PlanType.unlimited_v2
        )
        != plan_catalog.PlanType.unlimited_v2
        or recurring['usage_type'] != 'licensed'
        or recurring['interval_count'] != 1
        or plan_catalog.resolve_stripe_price_plan(price['id']) != plan_catalog.PlanType.unlimited_v2
        or plan_catalog.RECOGNIZED_STRIPE_PRICE_INTERVALS.get(price['id'], recurring['interval'])
        != recurring['interval']
    ):
        raise ValueError('unsupported_price')
    plan_catalog.validate_ladder_price(price['id'], price, allow_archived=True)
    return price


def _check_payment(sub: dict[str, Any]) -> None:
    """Require a captured payment for this period and a complete, clean history for the customer."""
    paid = False

    def charges(**params: Any) -> dict[str, Any]:
        nonlocal paid
        page = stripe.Charge.list(**params)
        rows: list[dict[str, Any]] = page.get('data', [])
        for charge in rows:
            if (
                charge.get('invoice') == sub['latest_invoice']
                and charge['status'] == 'succeeded'
                and charge['paid'] is True
                and charge['captured'] is True
                and charge['currency'] == 'usd'
                and charge['amount_captured'] > 0
            ):
                paid = True
        return page

    if cancel_flow_offer.charge_history_refusal(sub['customer'], charges) or not paid:
        raise ValueError('payment_history')


def _period_end(start: int, anchor: int, plan: str) -> int:
    """A full period, including the original billing day after a short month or leap year."""
    date = datetime.fromtimestamp(start, timezone.utc)
    day = datetime.fromtimestamp(anchor, timezone.utc).day
    year, month = divmod(date.month - 1 + (12 if plan == 'year' else 1), 12)
    year += date.year
    return int(date.replace(year=year, month=month + 1, day=min(day, monthrange(year, month + 1)[1])).timestamp())


def _quote_id(sub: dict[str, Any], quote: Quote) -> str:
    # Bind the saved receipt and the live preview to the same owner, price and terms. Stripe preview IDs change.
    price_id = sub['items']['data'][0]['price']['id']
    terms = [sub['metadata']['uid'], sub['customer'], sub['id'], price_id, asdict(replace(quote, quote_id=''))]
    return hashlib.sha256(json.dumps(terms, separators=(',', ':'), sort_keys=True).encode()).hexdigest()


def _preview(sub: dict[str, Any], customer: dict[str, Any]) -> Quote:
    price = _price(sub, customer)
    plan, regular = price['recurring']['interval'], price['unit_amount']
    spec = coupon_spec(plan, regular)
    _check_payment(sub)
    coupon = stripe.Coupon.retrieve(spec['id'])
    if (
        coupon['valid'] is not True
        or any(coupon.get(key) != value for key, value in spec.items())
        or coupon.get('redeem_by')
        or coupon.get('max_redemptions')
        or coupon.get('applies_to')
        or (coupon.get('percent_off') if plan == 'month' else coupon.get('amount_off'))
    ):
        raise ValueError('invalid_coupon')
    invoice = stripe.Invoice.create_preview(
        customer=customer['id'], subscription=sub['id'], discounts=[{'coupon': spec['id']}]
    )
    (line,) = invoice['lines']['data']
    (discount,) = invoice['total_discount_amounts']
    amount = invoice['amount_due']
    due, renews = line['period']['start'], line['period']['end']
    if (
        invoice['customer'] != customer['id']
        or invoice['subscription'] != sub['id']
        or invoice['billing_reason'] != 'upcoming'
        or invoice['collection_method'] != 'charge_automatically'
        or invoice['currency'] != 'usd'
        or invoice['subtotal'] != regular
        or invoice['total'] != amount
        or invoice['starting_balance'] != 0
        or invoice['ending_balance'] != 0
        or invoice['automatic_tax']['enabled'] is not False
        or invoice['total_tax_amounts']
        or invoice['tax'] not in (0, None)
        or invoice['default_tax_rates']
        or invoice['lines']['has_more'] is not False
        or invoice['discounts'] != [discount['discount']]
        or discount['amount'] != regular - amount
        or line['type'] != 'subscription'
        or line['subscription'] != sub['id']
        or line['subscription_item'] != sub['items']['data'][0]['id']
        or line['price']['id'] != price['id']
        or line['quantity'] != 1
        or line['amount'] != regular
        or line['currency'] != 'usd'
        or line['proration'] is not False
        or line['tax_rates']
        or line['tax_amounts']
        or due != sub['current_period_end']
        or due <= time.time()
        or renews != _period_end(due, sub['billing_cycle_anchor'], plan)
        or type(amount) is not int
        or (amount != 100 if plan == 'month' else abs(2 * amount - regular) > 1)
    ):
        raise ValueError('unsafe_invoice')
    terms = Quote('', plan, amount, regular, invoice['currency'], due, renews)
    quote_id = _quote_id(sub, terms)
    if customer['metadata'].get(offer_redemption.PAID_RENEWAL_CLAIM, quote_id) != quote_id:
        raise ValueError('already_used')
    return replace(terms, quote_id=quote_id)


def quote(uid: str, subscription_id: str) -> Optional[Quote]:
    try:
        sub, customer = offer_redemption.retrieve_subscription(subscription_id)
        _owner(uid, sub, customer)
        return _preview(sub, customer)
    except (ValueError, LookupError, TypeError, OverflowError, AttributeError, stripe.StripeError) as exc:
        logger.info('Paid renewal unavailable: %s', type(exc).__name__)
        return None


def _receipt(sub: dict[str, Any], customer: dict[str, Any], quote_id: str) -> Quote:
    claims = customer['metadata']
    if (
        sub['metadata'].get(offer_redemption.CANCEL_APPLIED) != _APPLIED
        or sub['metadata'].get(offer_redemption.STAY_APPLIED)
        or claims.get(offer_redemption.STAY_CLAIM)
        or claims.get(offer_redemption.CANCEL_CLAIM) != sub['id']
        or claims.get(offer_redemption.PAID_RENEWAL_CLAIM) != quote_id
    ):
        raise ValueError('already_used')
    saved = Quote(**json.loads(sub['metadata'][_RECEIPT]))
    if saved.quote_id != quote_id or _quote_id(sub, saved) != quote_id:
        raise ValueError('changed')
    return saved


def _redeem(uid: str, subscription_id: str, quote_id: str, still_enabled: Callable[[], bool]) -> Quote:
    sub, customer = offer_redemption.retrieve_subscription(subscription_id)
    _owner(uid, sub, customer)
    customer_id = customer['id']
    token = offer_redemption.acquire_lock(customer_id)
    if not token:
        raise ValueError('in_progress')
    try:
        sub, customer = offer_redemption.retrieve_subscription(subscription_id, expected_customer=customer_id)
        _owner(uid, sub, customer)
        if sub['metadata'].get(offer_redemption.CANCEL_APPLIED):
            return _receipt(sub, customer, quote_id)
        terms = _preview(sub, customer)
        if terms.quote_id != quote_id or not still_enabled():
            raise ValueError('changed')
        if not customer['metadata'].get(offer_redemption.CANCEL_CLAIM):
            offer_redemption.hold_lock(customer_id, token)
            offer_redemption.claim(customer_id, subscription_id, offer_redemption.CANCEL_CLAIM, paid_quote_id=quote_id)
        # A portal cancellation can race our lease. Never write any cancellation, price, or billing-cycle fields.
        current, customer = offer_redemption.retrieve_subscription(subscription_id, expected_customer=customer_id)
        _owner(uid, current, customer)
        if (
            _price(current, customer)['id'] != sub['items']['data'][0]['price']['id']
            or current['current_period_end'] != terms.due
            or current['latest_invoice'] != sub['latest_invoice']
            or customer['metadata'].get(offer_redemption.PAID_RENEWAL_CLAIM) != quote_id
            or not still_enabled()
        ):
            raise ValueError('changed')
        offer_redemption.hold_lock(customer_id, token)
        try:
            result = stripe.Subscription.modify(
                subscription_id,
                discounts=[{'coupon': coupon_spec(terms.plan, terms.regular)['id']}],
                proration_behavior='none',
                metadata={offer_redemption.CANCEL_APPLIED: _APPLIED, _RECEIPT: json.dumps(asdict(terms))},
                idempotency_key=f'cancel-flow-offer-apply-{subscription_id}',
            )
        except stripe.StripeError:
            # The write might have reached Stripe. Only its matching receipt proves success.
            result, customer = offer_redemption.retrieve_subscription(subscription_id, expected_customer=customer_id)
        _owner(uid, result, customer)
        return _receipt(result, customer, quote_id)
    finally:
        offer_redemption.release_lock(customer_id, token)


def accept(uid: str, subscription_id: str, quote_id: str, still_enabled: Callable[[], bool]) -> Quote:
    try:
        return _redeem(uid, subscription_id, quote_id, still_enabled)
    except (LookupError, TypeError, OverflowError, AttributeError, RedisError, stripe.StripeError) as exc:
        raise ValueError('unavailable') from exc
