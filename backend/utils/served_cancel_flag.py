"""Owns the cancel_at_period_end value clients are served (#27543).

A stored scheduled cancellation can outlive its meaning: a plan-only support correction leaves it on
Basic, and a paid period can end without the flag being cleared. Both clients refuse every price while
they see it, so served responses must carry it only while a paid cancellation is still pending.
Stored rows are never modified here. On by default; BILLING_SERVED_CANCEL_FLAG_FIX=false is the kill switch.
"""

from typing import Any, Mapping, Optional

from config import subscription_end
from config.refactor_modes import default_on
from models.users import PlanType, Subscription
from utils.subscription import is_pending_cancellation


def with_served_cancel_flag(subscription: Subscription, now: Optional[int] = None) -> Subscription:
    if not default_on('BILLING_SERVED_CANCEL_FLAG_FIX') or not subscription.cancel_at_period_end:
        return subscription
    if subscription.plan != PlanType.basic and is_pending_cancellation(subscription, now):
        return subscription
    return subscription.model_copy(update={'cancel_at_period_end': False})


def with_fixed_end(subscription: Subscription, stripe_sub: Mapping[str, Any]) -> Subscription:
    """Serve a plan with a fixed end (Stripe ``cancel_at``) as one that ends on its own. Without this, clients say it
    renews on that date, or that a trial will be charged. ``prepaid``, not ``cancel_at_period_end``: there is no
    cancel to undo."""
    end = subscription_end.ends_without_renewal(stripe_sub)
    if end is None or subscription.plan == PlanType.basic:
        return subscription
    return subscription.model_copy(
        update={'prepaid': True, 'current_period_end': end, 'trial_start': None, 'trial_end': None}
    )
