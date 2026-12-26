"""Billing snapshot that must still match before linking a Stripe customer and plan."""

from contextvars import ContextVar
from typing import NamedTuple

from config.prepaid_code_redeem import is_prepaid_subscription
from models.users import Subscription


class StripeSubscriptionWrite(NamedTuple):
    previous: Subscription | None
    customer: str | None
    previous_customer: str | None


# The verified event has interval, discounts and customer. The public Subscription drops them.
subscription_event = ContextVar('subscription_event', default=None)


def monthly_plus_customer(subscription: dict) -> str | None:
    obj = subscription_event.get()
    if not obj or subscription.get('plan') != 'plus':
        return None
    try:
        (item,) = obj['items']['data']
        recurring = item['price']['recurring']
        if (
            obj['status'] == 'active'
            and obj['id'] == subscription['stripe_subscription_id']
            and obj['current_period_start'] == subscription['current_period_start']
            and obj['current_period_end'] == subscription['current_period_end']
            and recurring['interval'] == 'month'
            and recurring['interval_count'] == 1
            and ('discount' in obj or 'discounts' in obj)
            and not obj.get('discount')
            and not obj.get('discounts')
            and not is_prepaid_subscription(obj)
            and obj['customer'].startswith('cus_')
        ):
            return obj['customer']
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return None
