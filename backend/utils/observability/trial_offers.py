"""Optional Omi paywall observations. These never authorize a payment or grant access."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Callable, Literal, ParamSpec
from uuid import uuid4

import stripe
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from config.plan_catalog import resolve_stripe_price_plan
from database import trial_offers as records
from utils.executors import db_executor, submit_with_context
from utils.observability.fallback import record_fallback

P = ParamSpec('P')


# Security review and an approved retention window are prerequisites to enablement.
def retention() -> timedelta | None:
    days = os.getenv('TRIAL_OFFER_RETENTION_DAYS', '')
    if os.getenv('TRIAL_OFFER_RECORDS_ENABLED') == 'true' and re.fullmatch('[1-9][0-9]{0,3}', days):
        return timedelta(days=int(days))
    return None


Copy = Annotated[str, StringConstraints(min_length=1, max_length=512, pattern=r'^[^@\x00-\x1f]+$')]


class TrialReport(BaseModel):
    """Untrusted device report. Only these displayed fields can reach the payment store."""

    model_config = ConfigDict(extra='forbid', strict=True)
    version: Literal[1]
    device_reported_tap_at: str = Field(pattern=r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3,6}Z$')
    language: str = Field(pattern=r'^[a-z]{2,3}(-[A-Za-z0-9]{2,8}){0,2}$')
    build: str = Field(pattern=r'^[0-9]{1,10}$')
    plan: str = Field(pattern=r'^[a-z0-9_]{1,32}$')
    interval: Literal['month', 'year']
    trial_days: int = Field(ge=1, le=365)
    currency: str = Field(pattern=r'^[a-z]{3}$')
    amount_minor: int = Field(gt=0, le=10**12)


class HostedOffer(TrialReport):
    # SDK configuration evidence only. It doesn't tell us the text on screen.
    variant: Literal['superwall']
    configuration_build: str = Field(pattern=r'^[a-zA-Z0-9._:-]{1,128}$')
    paywall: str = Field(pattern=r'^[a-zA-Z0-9._:-]{1,128}$')
    experiment: int = Field(ge=0, le=2**63 - 1)
    assignment: int = Field(ge=0, le=2**63 - 1)


class DisplayedOffer(TrialReport):
    variant: Literal['trial', 'control', 'yearly_only', 'monthly_fallback', 'upsell', 'long_trial', 'play_plans']
    price_terms: Copy
    action: Copy
    renewal_terms: Copy | None = None
    first_charge: Copy | None = None
    billing_note: Copy | None = None
    monthly_equivalent: Copy | None = None


def miss(stage: str) -> None:
    record_fallback(
        component='webhook',
        from_mode=f'trial_offer_{stage}',
        to_mode='skip_record',
        reason='unavailable',
        outcome='degraded',
    )


def _background(fn: Callable[P, None], *args: P.args, **kwargs: P.kwargs) -> None:
    def write():
        try:
            fn(*args, **kwargs)
        except Exception:
            miss('write')

    try:
        submit_with_context(db_executor, write)
    except Exception:
        miss('queue')


def receive(raw: object, uid: str, *, hosted: bool = False) -> dict[str, Any] | None:
    if retention() is None:
        return None
    try:
        received_at = datetime.now(timezone.utc)
        offer = HostedOffer.model_validate(raw) if hosted else DisplayedOffer.model_validate(raw)
        datetime.fromisoformat(offer.device_reported_tap_at)
        if isinstance(offer, DisplayedOffer) and offer.variant != 'monthly_fallback' and not offer.renewal_terms:
            raise ValueError
        fields = offer.model_dump(exclude_none=True)
        if uid and any(uid in value for value in fields.values() if isinstance(value, str)):
            raise ValueError
        # A schema revision is not a revision of the words. Keep identical copy stable across taps.
        content = offer.model_dump(exclude={'device_reported_tap_at', 'build'}, exclude_none=True)
        serialized = json.dumps(content, sort_keys=True, separators=(',', ':')).encode()
        kind = 'config' if hosted else 'copy'
        return {
            **fields,
            'offer_version': f'{kind}-{hashlib.sha256(serialized).hexdigest()}',
            'server_received_at': received_at,
        }
    except Exception:
        miss('input')
        return None


def _digest(provider: str, identifier: str) -> str:
    return hashlib.sha256(f'{provider}:{identifier}'.encode()).hexdigest()


def attach(
    offer: dict[str, Any], params: dict[str, Any], amount: int | None, interval: str | None
) -> dict[str, Any] | None:
    """Only the three whitelisted values cross into subscription metadata."""
    if retention() is None:
        return None
    try:
        price_id = params['line_items'][0]['price']
        subscription = params['subscription_data']
        if (
            offer['trial_days'] != subscription['trial_period_days']
            or offer['plan'] != resolve_stripe_price_plan(price_id).value
            or offer['interval'] != interval
            or offer['amount_minor'] != amount
            or offer['currency'] != params['currency']
        ):
            raise ValueError
        pending = {
            'offer': offer,
            'stripe_submit_message': params['custom_text']['submit']['message'],
            'price_id': price_id,
        }
        subscription['metadata'].update(
            omi_trial_offer_version=offer['offer_version'],
            omi_trial_device_reported_tap_at=offer['device_reported_tap_at'],
            omi_trial_offer_key=uuid4().hex,
        )
        return pending
    except Exception:
        miss('terms')
        return None


def stage(pending: dict[str, Any] | None, session: stripe.checkout.Session, params: dict[str, Any]) -> None:
    if pending is None:
        return
    try:
        if session.status != 'open' or not session.id:
            raise ValueError
        key = params['subscription_data']['metadata']['omi_trial_offer_key']
        expires_at = datetime.fromtimestamp(session.expires_at, timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise ValueError
        _background(
            records.stage, _digest('checkout', session.id), {**pending, 'record_key': key, 'expires_at': expires_at}
        )
    except Exception:
        miss('stage')


def _stripe_key(sub: Any) -> str | None:
    key = (sub.get('metadata') or {}).get('omi_trial_offer_key')
    return key if isinstance(key, str) and re.fullmatch('[a-f0-9]{32}', key) else None


def _discount_terms(discount: Any) -> dict[str, Any]:
    # Never retain issuer metadata, coupon names, redemption codes or customer references.
    coupon = discount.get('coupon') or (discount.get('source') or {}).get('coupon')
    if isinstance(coupon, str):
        coupon = stripe.Coupon.retrieve(coupon)
    return {
        'start': discount.get('start'),
        'end': discount.get('end'),
        **{
            field: coupon.get(field)
            for field in ('duration', 'duration_in_months', 'percent_off', 'amount_off', 'currency')
            if coupon
        },
    }


def _complete(session: dict[str, Any], created: object, window: timedelta) -> None:
    if (
        session.get('mode') != 'subscription'
        or session.get('status') != 'complete'
        or session.get('payment_status') not in ('paid', 'no_payment_required')
        or (session.get('metadata') or {}).get('app_id')
        or not session.get('subscription')
        or not session.get('customer')
        or not session.get('id')
    ):
        return
    checkout_key = _digest('checkout', session['id'])
    row = records.pending(checkout_key)
    if not row:  # Unobserved, expired, or already completed.
        return
    if not isinstance(created, int) or not 0 < created <= row['expires_at'].timestamp():
        raise ValueError
    sub = stripe.Subscription.retrieve(session['subscription'], expand=['discounts'])
    key = _stripe_key(sub)
    if not key or key != row['record_key']:
        raise ValueError
    payment_key = _digest('stripe', session['subscription'])
    offer = row['offer']
    (item,) = sub['items']['data']
    price = item['price']
    if (
        sub['id'] != session['subscription']
        or sub['customer'] != session['customer']
        or sub['status'] != 'trialing'
        or price['id'] != row['price_id']
        or not sub.get('trial_start')
        or not sub.get('trial_end')
        or price['recurring']['interval'] != offer['interval']
        or sub['currency'] != session['currency']
        or sub['currency'] != offer['currency']
        or sub['metadata']['omi_trial_device_reported_tap_at'] != offer['device_reported_tap_at']
        or sub['metadata']['omi_trial_offer_version'] != offer['offer_version']
    ):
        raise ValueError
    # The trial's Checkout total can be zero even with a promotion. Let Stripe
    # price the next invoice, including discounts applied on its hosted page.
    preview = stripe.Invoice.create_preview(subscription=sub['id'])
    if preview['currency'] != sub['currency']:
        raise ValueError
    discounts = sub.get('discounts') or ([sub['discount']] if sub.get('discount') else [])
    terms: dict[str, Any] = {
        'price_id': price['id'],
        'currency': sub['currency'],
        'interval': price['recurring']['interval'],
        'trial_start': sub['trial_start'],
        'trial_end': sub['trial_end'],
        'checkout_event_created': created,
        'discounts': [_discount_terms(discount) for discount in discounts],
        'checkout_total': session['amount_total'],
        'checkout_discount': (session.get('total_details') or {}).get('amount_discount'),
        'next_invoice_preview': {
            'subtotal': preview['subtotal'],
            'discounts': [discount['amount'] for discount in (preview['total_discount_amounts'] or [])],
            'total': preview['total'],
            'amount_due': preview['amount_due'],
            'created': preview['created'],
        },
    }
    records.confirm(
        key,
        payment_key,
        datetime.fromtimestamp(sub['current_period_end'], timezone.utc) + window,
        checkout_key=checkout_key,
        terms=terms,
    )


def wants(event: dict[str, Any]) -> bool:
    return retention() is not None and event.get('type') in (
        'checkout.session.completed',
        'checkout.session.expired',
        'customer.subscription.updated',
        'customer.subscription.deleted',
    )


def verified_stripe_event(event: dict[str, Any]) -> None:
    """After signature verification and ordinary webhook handling, including ledger replays."""
    try:
        window = retention()
        if window is None:
            return
        obj = event['data']['object']
        if event['type'] == 'checkout.session.completed':
            _complete(obj, event['created'], window)
        elif (
            event['type'] == 'checkout.session.expired'
            and obj.get('status') == 'expired'
            and obj.get('mode') == 'subscription'
        ):
            records.expire(_digest('checkout', obj['id']))
        elif event['type'] in ('customer.subscription.updated', 'customer.subscription.deleted'):
            key = _stripe_key(obj)
            if key:
                records.confirm(
                    key,
                    _digest('stripe', obj['id']),
                    datetime.fromtimestamp(obj['current_period_end'], timezone.utc) + window,
                )
    except Exception:
        miss('stripe')


def verified_store(
    provider: Literal['play', 'app_store'],
    transaction_key: str,
    period_end: int,
    offer: dict[str, Any] | None = None,
) -> None:
    """Trusted verification callers only. A period refresh carries no new display report."""
    try:
        window = retention()
        if window is None or not transaction_key:
            return
        key = _digest(provider, transaction_key)
        _background(
            records.confirm,
            key,
            key,
            datetime.fromtimestamp(period_end, timezone.utc) + window,
            provider=provider,
            store_offer=offer,
        )
    except Exception:
        miss('store')
