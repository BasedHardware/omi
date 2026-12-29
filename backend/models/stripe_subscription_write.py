"""Billing snapshot that must still match before linking a Stripe customer and plan."""

from typing import NamedTuple

from models.users import Subscription

HANDOVER_FIELD = 'stripe_handover_candidate'


class StripeHandover(NamedTuple):
    """Compare even an absent hint. A bounded hold may only retain the existing plan."""

    expected: dict | None
    remember: dict | None = None
    hold_end: int | None = None

    def remaining(self, adopted_customer: str | None) -> dict | None:
        """Keep discovery coordinates for any third customer, without transferring proof or a hold."""
        if not self.expected or not adopted_customer:
            return None
        others = [
            {'id': h['id'], 'customer': h['customer'], 'created': h['created']}
            for h in self.expected.get('candidates', [])
            if h['customer'] != adopted_customer
        ]
        return {'candidates': others} if others else None


class StripeSubscriptionWrite(NamedTuple):
    previous: Subscription | None
    customer: str | None
    previous_customer: str | None
    handover: StripeHandover | None = None
