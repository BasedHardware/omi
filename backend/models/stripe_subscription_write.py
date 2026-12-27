"""Billing snapshot that must still match before linking a Stripe customer and plan."""

from typing import NamedTuple

from models.users import Subscription

HANDOVER_FIELD = 'stripe_handover_candidate'


class StripeHandover(NamedTuple):
    """Compare even an absent hint. A remember-only write never changes access."""

    expected: dict | None
    remember: dict | None = None


class StripeSubscriptionWrite(NamedTuple):
    previous: Subscription | None
    customer: str | None
    previous_customer: str | None
    handover: StripeHandover | None = None
