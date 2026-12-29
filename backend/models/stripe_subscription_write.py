"""Billing snapshot that must still match before linking a Stripe customer and plan."""

from typing import NamedTuple

from models.users import Subscription


class StripeSubscriptionWrite(NamedTuple):
    previous: Subscription | None
    customer: str | None
    previous_customer: str | None
