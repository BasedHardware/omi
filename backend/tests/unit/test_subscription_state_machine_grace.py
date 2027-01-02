"""Grace-paid candidates, checkout replacement and expired stored rows in the pure state machine."""

import pytest

from models.users import PlanType, Subscription
from utils.subscription_state_machine import ResolvedStripeEvent, transition


@pytest.mark.parametrize('grace_paid', [True, False])
def test_only_a_grace_paid_candidate_yields_to_a_different_live_paid_subscription(grace_paid):
    candidate = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-old', current_period_end=200)
    live = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-live', current_period_end=300)
    event = ResolvedStripeEvent(
        'customer.subscription.updated',
        'sub-old',
        candidate,
        100,
        active_paid=live,
        billing_owner_confirmed=True,
        grace_paid=grace_paid,
    )
    decision = transition(None, event)
    assert decision.outcome == ('adopted' if grace_paid else 'projected')
    assert decision.adopted_active_paid is grace_paid
    assert decision.next_state == (live if grace_paid else candidate)
    # An adopted live state must not rebind the customer or emit telemetry for the old event.
    assert ('set_customer' in decision.effects) is not grace_paid
    assert ('billing_telemetry' in decision.effects) is not grace_paid


def test_checkout_for_a_second_subscription_only_cancels_the_old_one():
    current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-old', current_period_end=200)
    decision = transition(current, ResolvedStripeEvent('checkout.session.completed', 'sub-new', None, 100))
    assert decision.outcome == 'replacement_checkout'
    assert decision.effects == ('cancel_old_subscription',)


def test_expired_current_row_is_not_preserved_against_a_downgrade():
    current = Subscription(plan=PlanType.plus, stripe_subscription_id='sub-old', current_period_end=50)
    candidate = Subscription(plan=PlanType.basic, stripe_subscription_id='sub-event')
    decision = transition(current, ResolvedStripeEvent('customer.subscription.deleted', 'sub-event', candidate, 100))
    assert decision.outcome == 'projected'
    assert decision.next_state == candidate
