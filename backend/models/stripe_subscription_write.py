"""Billing snapshot that must still match before linking a Stripe customer and plan."""

from typing import Any, NamedTuple

from models.users import Subscription


def open_checkouts(user: dict[str, Any]) -> list[str]:
    """The checkouts this person started and nothing has settled, oldest first.

    A row from before the list names one session at most, in the checkout guard's own state."""
    kept = user.get('stripe_open_checkouts')
    if kept is None:
        kept = [(user.get('stripe_checkout_intent') or {}).get('session')]
    return [session for session in kept if session]


class StripeSubscriptionWrite(NamedTuple):
    previous: Subscription | None
    customer: str | None
    previous_customer: str | None
    # The checkout session this write was read from, when it repairs a purchase.
    checkout: str | None = None

    def overtaken(self, user: dict[str, Any]) -> bool:
        """A checkout or another event may have committed during provider reads."""
        if user.get('stripe_customer_id') != self.previous_customer:
            return True
        return bool(self.checkout) and self.checkout not in open_checkouts(user)
