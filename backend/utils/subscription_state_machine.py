"""Pure legacy Stripe entitlement decisions; IO belongs to payment.py.

The adapter resolves prices, fetches replacement subscriptions and supplies the
clock. Last-delivery-wins, trialing access and past_due→Basic are preserved.
The one exception to past_due→Basic is the STRIPE_DUNNING_GRACE_ENABLED rollout
(default off): for an eligible uid the adapter projects a payable past_due renewal as paid and
marks it grace_paid, so it stays downgrade-shaped here. One delivery-order
rule: a downgrade-shaped event for a subscription that Stripe now lists as
active paid is a late delivery, and the live state wins (#27851).
"""

from dataclasses import dataclass
from typing import Mapping, Any

from config import prepaid_code_redeem, prepaid_year
from config.plan_catalog import PAID_PLAN_TYPES
from models.users import PlanType, PlanLimits, Subscription, SubscriptionStatus

SUBSCRIPTION_EVENTS = frozenset(
    {
        'customer.subscription.created',
        'customer.subscription.updated',
        'customer.subscription.deleted',
    }
)


def project_subscription(
    obj: Mapping[str, Any], plan: PlanType | None, limits: PlanLimits | dict[str, Any]
) -> Subscription | None:
    """Project a snapshot using a price binding resolved by the IO adapter.

    Inactive snapshots never require a price binding. current_price_id remains
    unset, matching the original webhook (read-path adoption may set it).
    """
    paid_status = obj['status'] in ('active', 'trialing')
    effective_plan = plan if paid_status else PlanType.basic
    if effective_plan is None:
        return None
    # A prepaid no-card subscription ends at its prepaid term and never renews; so does a cancelled Shopify
    # prepaid year, at the year's end (during its trial Stripe's own period still ends at trial end).
    prepaid_end = prepaid_code_redeem.prepaid_end(obj) if paid_status else None
    fixed_end = prepaid_end or (prepaid_year.kept_end(obj) if paid_status else None)
    return Subscription(
        plan=effective_plan,
        status=SubscriptionStatus.active,
        current_period_end=fixed_end or obj.get('current_period_end'),
        current_period_start=obj.get('current_period_start'),
        stripe_subscription_id=obj['id'],
        prepaid=True if prepaid_end is not None else None,
        cancel_at_period_end=(
            (fixed_end is not None or obj.get('cancel_at_period_end', False)) if paid_status else False
        ),
        limits=PlanLimits.model_validate(limits),
    )


def subscription_write_data(
    subscription: Subscription,
    stripe_sub: dict,
    previous_attributes: Mapping | None = None,
) -> dict:
    """Add private, provider-authoritative first-week payment context to a write."""
    result = subscription.model_dump()
    status = stripe_sub.get('status')
    if isinstance(status, str):
        result['_first_week_payment_status'] = status
        if status == 'active':
            result['_first_week_paid_since'] = stripe_sub.get('current_period_start') or stripe_sub.get('trial_end')
            if isinstance(previous_attributes, Mapping) and previous_attributes.get('status') == 'trialing':
                result['_first_week_trial_conversion'] = True
    return result


def preserves_current_paid_subscription(
    current: Subscription | None, event_subscription_id: str | None, now: int
) -> bool:
    """The original stale different-id downgrade guard, with an explicit clock."""
    return bool(
        current
        and event_subscription_id
        and current.stripe_subscription_id != event_subscription_id
        and current.status == SubscriptionStatus.active
        and current.plan in PAID_PLAN_TYPES
        and current.current_period_end
        and current.current_period_end >= now
    )


@dataclass(frozen=True)
class ResolvedStripeEvent:
    """Stripe event plus IO-resolved projection and optional adoption candidate."""

    event_type: str
    subscription_id: str | None
    candidate: Subscription | None
    now: int
    active_paid: Subscription | None = None
    billing_owner_confirmed: bool = False
    schedule_status: str | None = None
    # Candidate projects a paid plan only via a grace: the early-terminal grace
    # (a canceled snapshot paid through its period end) or the past_due dunning
    # grace. Stale-downgrade protection must still see it as downgrade-shaped.
    grace_paid: bool = False
    # Stripe events arrive out of order: when active_paid is the event's own
    # subscription, the event is older than the live state. Adopt it too.
    adopt_live_same_subscription: bool = False


@dataclass(frozen=True)
class Transition:
    next_state: Subscription | None
    effects: tuple[str, ...] = ()
    outcome: str = 'ignored'
    adopted_active_paid: bool = False


def transition(current: Subscription | None, event: ResolvedStripeEvent) -> Transition:
    """(current entitlement, resolved Stripe event) → (next entitlement, effects).

    Effects preserve the lifecycle handler's exact ordering. The adapter
    supplies a replacement candidate only after the stored-row preservation
    check fails. No IO, mutation or telemetry happens here.
    """
    if event.event_type == 'checkout.session.completed':
        if current and current.stripe_subscription_id and current.plan in PAID_PLAN_TYPES:
            if current.stripe_subscription_id == event.subscription_id:
                return Transition(current, outcome='duplicate_checkout')
            return Transition(current, ('cancel_old_subscription',), 'replacement_checkout')
        return Transition(current, outcome='new_checkout')
    if event.event_type in {
        'subscription_schedule.completed',
        'subscription_schedule.updated',
        'subscription_schedule.canceled',
    }:
        if event.candidate is None or event.schedule_status not in {'completed', 'canceled'}:
            return Transition(current)
        candidate = event.candidate
        if event.schedule_status == 'canceled':
            candidate = candidate.model_copy(update={'cancel_at_period_end': True})
        effects = ('persist_subscription', 'invalidate_credits', 'clear_trial_cache')
        if event.schedule_status == 'completed' and candidate.plan in PAID_PLAN_TYPES:
            effects += ('clear_fair_use',)
        return Transition(candidate, effects, 'projected')
    if event.event_type not in SUBSCRIPTION_EVENTS or event.candidate is None:
        return Transition(current)
    candidate = event.candidate
    adopted = False
    # A grace candidate (canceled but paid through period end) keeps paid access,
    # yet a newer stored paid sub or a different active paid sub still wins: the
    # event may belong to an old subscription redelivered after a replacement.
    if candidate.plan not in PAID_PLAN_TYPES or event.grace_paid:
        if preserves_current_paid_subscription(current, event.subscription_id, event.now):
            return Transition(current, outcome='preserved_current')
        if event.active_paid and (
            event.active_paid.stripe_subscription_id != event.subscription_id or event.adopt_live_same_subscription
        ):
            candidate = event.active_paid
            adopted = True
    paid = candidate.status == SubscriptionStatus.active and candidate.plan in PAID_PLAN_TYPES
    effects = ()
    if paid:
        if not adopted:
            effects += ('set_customer',)
        effects += ('unlock_conversations', 'unlock_memories', 'unlock_actions')
    effects += ('persist_subscription',)
    if not adopted and event.billing_owner_confirmed:
        effects += ('billing_telemetry',)
    effects += ('invalidate_credits', 'clear_trial_cache')
    if paid:
        effects += ('clear_fair_use',)
    return Transition(candidate, effects, 'adopted' if adopted else 'projected', adopted)


def schedule_transition(event: Mapping[str, Any], candidate: Subscription, now: int) -> Transition:
    """Resolve the shared schedule projection with an adapter-supplied clock."""
    return transition(
        None,
        ResolvedStripeEvent(
            event['type'],
            candidate.stripe_subscription_id,
            candidate,
            now,
            schedule_status=event['data']['object'].get('status'),
        ),
    )
