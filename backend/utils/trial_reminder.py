"""Trial-ending reminder and checkout trial terms.

Readers who start a free trial are charged the full plan price when it ends. Support saw
customers surprised by that first charge, and the in-app trial offer promises a reminder
before anything is charged. Stripe sends `customer.subscription.trial_will_end` three days
before a trial ends; this module decides whether that event earns a reminder push and
what it says. Pure functions over Stripe dicts, so the webhook stays thin.

A trial with one fixed-amount, one-time coupon (the cancel flow's US$199 first year) is still
reminded, with the discounted first charge and the list price after it. Any other discount
makes the next charge something we would have to guess, so that reminder names no amount: only
when the trial ends and where to cancel.
"""

import logging
import math
from typing import Any, Callable, Mapping, Optional

from utils import local_currency
from utils.storefront_copy import format_money
from utils.subscription import get_plan_type_from_price_id, is_paid_plan

logger = logging.getLogger(__name__)

TRIAL_ENDING_NOTIFICATION_TITLE = 'Your Omi Pro free trial ends soon'


def _when(trial_end: int, now: int) -> str:
    days = math.ceil((trial_end - now) / 86400)
    if days <= 1:
        return 'in less than a day' if days <= 0 else 'tomorrow'
    return f'in {days} days'


def recurring_terms(
    amount_minor: int, currency: str, interval: str, money: Optional[Callable[[int, str], str]] = None
) -> str:
    """`US$269.91 a year` / `US$29.99 a month`."""
    return f"{(money or format_money)(amount_minor, currency)} a {'year' if interval == 'year' else 'month'}"


def _coupon(discount: Any, retrieve_coupon: Optional[Callable[[str], Any]]) -> Optional[Mapping[str, Any]]:
    """The discount's coupon. Webhooks (API 2024-04-10) carry it expanded; a bare id is read from Stripe."""
    coupon = discount.get('coupon')
    if isinstance(coupon, str):
        if retrieve_coupon is None:
            return None
        try:
            coupon = retrieve_coupon(coupon)
        except Exception as exc:
            logger.warning('trial reminder coupon lookup failed: %s', type(exc).__name__)
            return None
    return coupon if isinstance(coupon, Mapping) else None


def _one_time_amount_off(
    subscription: Mapping[str, Any], items: list, retrieve_coupon: Optional[Callable[[str], Any]]
) -> Optional[tuple[int, str]]:
    """(amount_off, currency) when the only discount is a fixed amount off the next charge, once.

    None for any other shape, including a discount whose coupon cannot be read: then the reminder names no amount.
    """
    discount = subscription.get('discount')
    if not isinstance(discount, Mapping) or any(item.get('discounts') for item in items):
        return None
    ids = {d if isinstance(d, str) else (d or {}).get('id') for d in subscription.get('discounts') or []}
    if ids - {discount.get('id')}:
        return None
    coupon = _coupon(discount, retrieve_coupon)
    if coupon is None:
        return None
    amount_off = coupon.get('amount_off')
    currency = coupon.get('currency')
    if coupon.get('duration') != 'once' or coupon.get('percent_off') is not None:
        return None
    if not isinstance(amount_off, int) or amount_off <= 0 or not isinstance(currency, str):
        return None
    return amount_off, currency.lower()


def _billed(price: Mapping[str, Any], subscription: Mapping[str, Any], retrieve_price: Optional[Callable[[str], Any]]):
    """(amount, currency, formatter) Stripe bills, or None when it cannot be read (no reminder)."""
    currency = subscription.get('currency')
    try:
        amount = local_currency.billed_option_amount(price, currency, retrieve_price)
    except local_currency.OptionLookupFailed:
        return None
    if amount is None:
        return price.get('unit_amount'), price.get('currency'), None
    return amount, currency, local_currency.display_money


def trial_ending_reminder_body(
    uid: str,
    subscription: Mapping[str, Any],
    now: int,
    retrieve_price: Optional[Callable[[str], Any]] = None,
    retrieve_coupon: Optional[Callable[[str], Any]] = None,
) -> Optional[str]:
    """Push body for a trial that will convert to a paid charge, or None when no reminder applies.

    No reminder when the trial is already set to cancel, belongs to another account, is not a
    paid Omi plan, or bills an amount that cannot be read. A discount other than one fixed amount off
    once in the billed currency (a percentage, an included-year code) is reminded without an amount.
    """
    if subscription.get('status') != 'trialing':
        return None
    if subscription.get('cancel_at_period_end') or subscription.get('cancel_at'):
        return None
    if subscription.get('collection_method', 'charge_automatically') != 'charge_automatically':
        return None
    owner = (subscription.get('metadata') or {}).get('uid')
    if owner and owner != uid:
        return None
    trial_end = subscription.get('trial_end')
    if not isinstance(trial_end, int) or trial_end <= now:
        return None
    items = (subscription.get('items') or {}).get('data') or []
    if len(items) != 1:
        return None
    discounted = bool(subscription.get('discount') or subscription.get('discounts') or items[0].get('discounts'))
    one_time = _one_time_amount_off(subscription, items, retrieve_coupon) if discounted else None
    price = items[0].get('price') or {}
    price_id = price.get('id')
    if not isinstance(price_id, str):
        return None
    try:
        if not is_paid_plan(get_plan_type_from_price_id(price_id)):
            return None
    except ValueError:
        return None
    # True for a free first year too, so it neither promises a charge nor says that cancelling saves money.
    no_amount = (
        f"It ends {_when(trial_end, now)}, then your Pro plan starts. "
        "If you don't want it, cancel before then in Settings."
    )
    if discounted and one_time is None:
        return no_amount
    billed = _billed(price, subscription, retrieve_price)
    if billed is None:
        return None
    amount, currency, money = billed
    interval = (price.get('recurring') or {}).get('interval')
    quantity = items[0].get('quantity') or 1
    if not isinstance(amount, int) or amount <= 0 or not currency or interval not in ('month', 'year'):
        return None
    total = amount * quantity
    if one_time is not None:
        amount_off, coupon_currency = one_time
        if coupon_currency != currency.lower() or amount_off >= total:
            return no_amount
        first = (money or format_money)(total - amount_off, currency)
        period = 'year' if interval == 'year' else 'month'
        terms = f'{first} for the first {period} and {recurring_terms(total, currency, interval, money)} after that'
    else:
        terms = recurring_terms(total, currency, interval, money)
    return (
        f'It ends {_when(trial_end, now)}, then your card is charged {terms}. '
        'To pay nothing, cancel before then in Settings.'
    )


def checkout_trial_terms(
    trial_days: int,
    amount_minor: Optional[int],
    currency: str,
    interval: Optional[str],
    money: Optional[Callable[[int, str], str]] = None,
) -> str:
    """The line shown above Stripe Checkout's button for a free-trial session."""
    if not isinstance(amount_minor, int) or amount_minor <= 0 or interval not in ('month', 'year'):
        return (
            f'No charge today. When your {trial_days}-day free trial ends, your card is charged '
            'unless you cancel before then in the Omi app.'
        )
    return (
        f'No charge today. When your {trial_days}-day free trial ends, your card is charged '
        f'{recurring_terms(amount_minor, currency, interval, money)}, less any code you apply, until you cancel. '
        'Cancel in the Omi app before the trial ends and you pay nothing.'
    )


__all__ = [
    'TRIAL_ENDING_NOTIFICATION_TITLE',
    'checkout_trial_terms',
    'recurring_terms',
    'trial_ending_reminder_body',
]
