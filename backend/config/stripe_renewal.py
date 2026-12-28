"""Evidence for one ordinary, paid Stripe renewal. No customer discovery or billing mutations."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping
from typing import Any, TypeGuard, cast

from config.plan_catalog import PAID_PLAN_IDS, resolve_stripe_price_plan
from config.rollout_cohorts import valid_uid

Row = Mapping[str, Any]
HOUR = 3600
CAP = 72 * HOUR
OFFSETS = (120, 600, 1800, 2 * HOUR, *range(6 * HOUR, CAP + 1, 6 * HOUR))
SWITCH = 'stripe_renewal_outage'


def binding() -> tuple[str, str] | None:
    queue = os.getenv('STRIPE_RENEWAL_TASKS_QUEUE', '').strip()
    url = os.getenv('STRIPE_RENEWAL_TASKS_HANDLER_URL', '').strip()
    if queue and url.startswith('https://') and url.endswith('/v2/internal/stripe/renewal'):
        return queue, url
    return None


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def identifier(value: object, prefix: str) -> TypeGuard[str]:
    return isinstance(value, str) and bool(re.fullmatch(prefix + r'_[a-zA-Z0-9]{1,240}', value))


def mapping(value: object) -> Row:
    return cast(Row, value) if isinstance(value, Mapping) else {}


def _single(page: Any) -> Row:
    if not isinstance(page, Mapping) or page.get('has_more') is not False:
        return {}
    rows = page.get('data')
    if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], Mapping):
        return mapping(rows[0])
    return {}


def _ordinary(obj: Row) -> bool:
    tags = obj.get('metadata') or {}
    return (
        isinstance(tags, Mapping)
        and not any(
            tags.get(key)
            for key in (
                'app_id',
                'prepaid_code_redemption',
                'redeemed_promotion_code_id',
                'prepaid',
                'promo',
                'grant',
                'grace',
            )
        )
        and not obj.get('discount')
        and not obj.get('discounts')
    )


def recurring_price(sub: Row, uid: str) -> str | None:
    """A positive, current auto-renew assertion is required, including an explicit false cancel flag."""
    item = _single(sub.get('items'))
    price = item.get('price') or {}
    if (
        valid_uid(uid)
        and _ordinary(sub)
        and (sub.get('metadata') or {}).get('uid') == uid
        and identifier(sub.get('id'), 'sub')
        and identifier(sub.get('customer'), 'cus')
        and sub.get('status') == 'active'
        and sub.get('cancel_at_period_end') is False
        and sub.get('collection_method') == 'charge_automatically'
        and not any(
            sub.get(k)
            for k in (
                'cancel_at',
                'canceled_at',
                'ended_at',
                'pause_collection',
                'schedule',
                'pending_update',
                'trial_start',
                'trial_end',
            )
        )
        and _ordinary(item)
        and item.get('quantity') == 1
        and isinstance(price, Mapping)
        and identifier(price.get('id'), 'price')
        and mapping(price.get('recurring')).get('interval') in ('month', 'year')
    ):
        return price['id']
    return None


def _settled(charge: Row, invoice: Row) -> bool:
    return (
        charge.get('invoice') == invoice['id']
        and charge.get('customer') == invoice['customer']
        and charge.get('paid') is True
        and charge.get('captured') is True
        and charge.get('status') == 'succeeded'
        and charge.get('amount_captured') == invoice.get('amount_paid')
        and charge.get('refunded') is False
        and charge.get('amount_refunded') == 0
        and charge.get('disputed') is False
    )


def paid_invoice(invoice: Row, now: int) -> dict[str, Any] | None:
    """A signed or directly fetched invoice must pay the single recurring line in full."""
    details = mapping(invoice.get('subscription_details'))
    tags = mapping(details.get('metadata'))
    uid = tags.get('uid')
    line = _single(invoice.get('lines'))
    period = mapping(line.get('period'))
    start, end = period.get('start'), period.get('end')
    price = mapping(line.get('price')).get('id')
    amount = invoice.get('amount_paid')
    charge = invoice.get('charge')
    charge_id = charge.get('id') if isinstance(charge, Mapping) else charge
    if not (
        isinstance(uid, str)
        and valid_uid(uid)
        and identifier(invoice.get('subscription'), 'sub')
        and identifier(invoice.get('customer'), 'cus')
        and identifier(invoice.get('id'), 'in')
        and identifier(charge_id, 'ch')
        and (not isinstance(charge, Mapping) or _settled(charge, invoice))
        and identifier(price, 'price')
        and invoice.get('billing_reason') == 'subscription_cycle'
        and invoice.get('collection_method') == 'charge_automatically'
        and invoice.get('status') == 'paid'
        and invoice.get('paid') is True
        and invoice.get('paid_out_of_band') is False
        and type(amount) is int
        and amount > 0
        and invoice.get('amount_due') == amount
        and invoice.get('amount_remaining') == 0
        and invoice.get('post_payment_credit_notes_amount') == 0
        and not invoice.get('total_discount_amounts')
        and _ordinary(invoice)
        and _ordinary(details)
        and _ordinary(line)
        and line.get('type') == 'subscription'
        and line.get('proration') is False
        and line.get('subscription') == invoice['subscription']
        and type(line.get('amount')) is int
        and line['amount'] > 0
        and type(start) is int
        and type(end) is int
        and 0 < start <= now < end <= start + 367 * 86400
    ):
        return None
    try:
        plan = resolve_stripe_price_plan(price).value
    except ValueError:
        return None
    if plan not in PAID_PLAN_IDS:
        return None
    return dict(
        owner=digest(uid),
        customer=digest(invoice['customer']),
        subscription=digest(invoice['subscription']),
        invoice=digest(invoice['id']),
        charge=digest(charge_id),
        price=price,
        plan=plan,
        start=start,
        end=end,
    )


def verified_period(uid: str, sid: str, sub: Row, now: int) -> dict[str, Any] | None:
    """Only the expanded live invoice and charge can establish proof for a future lapse."""
    invoice = sub.get('latest_invoice')
    if not isinstance(invoice, Mapping):
        return None
    period = paid_invoice(invoice, now)
    charge = invoice.get('charge')
    if (
        period
        and recurring_price(sub, uid) == period['price']
        and period['owner'] == digest(uid)
        and sub['id'] == sid == invoice['subscription']
        and sub['customer'] == invoice['customer']
        and sub.get('current_period_start') == period['start']
        and sub.get('current_period_end') == period['end']
        and isinstance(charge, Mapping)
    ):
        return period
    return None


def pending_renewal(uid: str, sid: str, sub: Row, prior: Row, now: int) -> str | None:
    """Recognize only the same active plan awaiting its first collection attempt."""
    invoice = mapping(sub.get('latest_invoice'))
    line = _single(invoice.get('lines'))
    dates = mapping(line.get('period'))
    amount = invoice.get('amount_due')
    end = sub.get('current_period_end')
    if (
        recurring_price(sub, uid) == prior['price']
        and sub.get('id') == sid
        and digest(sub['customer']) == prior['customer']
        and type(end) is int
        and now < end <= prior['end'] + 367 * 86400
        and sub.get('current_period_start') == prior['end']
        and identifier(invoice.get('id'), 'in')
        and digest(invoice['id']) != prior['invoice']
        and invoice.get('customer') == sub['customer']
        and invoice.get('subscription') == sid
        and invoice.get('billing_reason') == 'subscription_cycle'
        and invoice.get('collection_method') == 'charge_automatically'
        and mapping(mapping(invoice.get('subscription_details')).get('metadata')).get('uid') == uid
        and invoice.get('status') in ('draft', 'open')
        and invoice.get('attempted') is False
        and invoice.get('attempt_count') == 0
        and invoice.get('paid') is False
        and invoice.get('paid_out_of_band') is False
        and not invoice.get('charge')
        and not invoice.get('last_finalization_error')
        and type(amount) is int
        and amount > 0
        and invoice.get('amount_paid') == 0
        and invoice.get('amount_remaining') == amount
        and invoice.get('post_payment_credit_notes_amount') == 0
        and not invoice.get('total_discount_amounts')
        and _ordinary(invoice)
        and _ordinary(line)
        and line.get('subscription') == sid
        and line.get('type') == 'subscription'
        and line.get('proration') is False
        and mapping(line.get('price')).get('id') == prior['price']
        and dates.get('start') == prior['end']
        and dates.get('end') == end
    ):
        return digest(invoice['id'])
    return None


def matches(user: Row, uid: str, sid: str, period: Row) -> bool:
    """Never promote Basic or transfer an earlier owner's evidence to a different row."""
    row = user.get('subscription') or {}
    fence = user.get('stripe_renewal_state') or {}
    customer = user.get('stripe_customer_id')
    return (
        identifier(customer, 'cus')
        and period.get('customer') == digest(customer)
        and period.get('owner') == digest(uid)
        and period.get('subscription') == digest(sid)
        and not user.get('subscription_promo')
        and row.get('stripe_subscription_id') == sid
        and row.get('status') == 'active'
        and row.get('plan') in PAID_PLAN_IDS
        and row['plan'] == period.get('plan')
        and row.get('current_price_id') in (None, period.get('price'))
        and row.get('current_period_start') == period.get('start')
        and row.get('current_period_end') == period.get('end')
        and row.get('cancel_at_period_end') is False
        and not any(
            row.get(k)
            for k in (
                'provider',
                'prepaid',
                'trial_start',
                'trial_end',
                'cancel_at',
                'grace',
                'pause_collection',
                'grant',
                'promo',
                'cancel_requested_at',
            )
        )
        and (not fence or (fence.get('subscription_id') == sid and fence.get('cancel_at_period_end') is False))
    )
