"""Tell the client that a declined renewal can still be paid (read-only Stripe).

The webhook deliberately projects a past_due subscription to Basic
(utils/subscription_state_machine.py), so the stored plan alone cannot say why a
payer is on Free. This module reads Stripe for that one case and reports a
PaymentIssue only when the stored subscription is past_due or unpaid, the user
did not choose to cancel, it is not a trial's first charge, and its latest
renewal invoice is open with money due. It never writes, never charges and never returns
a payment URL: the client opens a Stripe-hosted page through
POST /v1/payments/customer-portal. A declined yearly renewal also carries the plan's
monthly price as ``monthly_switch`` (utils/monthly_switch.py), applied by
POST /v1/payments/payment-issue/monthly-switch.
"""

import logging
from typing import Any, Mapping, Optional

import stripe

from utils.billing_reads import stripe_read

from models.users import PaymentIssue, PlanType, Subscription
from utils import monthly_switch
from utils.observability.fallback import record_fallback
from utils.subscription import get_plan_type_from_price_id, is_paid_plan

logger = logging.getLogger(__name__)

RECOVERABLE_STATUSES = frozenset({'past_due', 'unpaid'})
PAYMENT_RECOVERY_NOTIFICATION_TITLE = 'Payment declined'
PAYMENT_RECOVERY_NOTIFICATION_BODY = 'Update your payment method to restore your subscription benefits.'


def payment_recovery_transition(
    subscription: Mapping[str, Any], previous_attributes: Optional[Mapping[str, Any]]
) -> bool:
    """A verified status transition, not a later recovery-state update."""
    previous_status = (previous_attributes or {}).get('status')
    return bool(
        previous_status
        and previous_status not in RECOVERABLE_STATUSES
        and subscription.get('status') in RECOVERABLE_STATUSES
    )


def payment_recovery_notification_eligible(
    uid: str,
    subscription: Mapping[str, Any],
    previous_attributes: Optional[Mapping[str, Any]],
    invoice: Optional[Mapping[str, Any]],
) -> bool:
    """Fail closed unless a first lapse has a payable first-party renewal."""
    if not uid or not payment_recovery_transition(subscription, previous_attributes):
        return False
    if (subscription.get('metadata') or {}).get('app_id'):
        return False
    return payment_issue_from_stripe(uid, subscription, invoice) is not None


def payment_issue_from_stripe(
    uid: str, subscription: Mapping[str, Any], invoice: Optional[Mapping[str, Any]]
) -> Optional[PaymentIssue]:
    """Pure decision over a retrieved Stripe subscription and its latest invoice."""
    status = subscription.get('status')
    if status not in RECOVERABLE_STATUSES:
        return None
    # Chose to cancel, or is billed by emailed invoice rather than a saved card.
    if subscription.get('cancel_at_period_end') or subscription.get('cancel_at'):
        return None
    if subscription.get('collection_method', 'charge_automatically') != 'charge_automatically':
        return None
    owner = (subscription.get('metadata') or {}).get('uid')
    if owner and owner != uid:
        return None
    items = (subscription.get('items') or {}).get('data') or []
    price_id = (items[0].get('price') or {}).get('id') if items else None
    if not price_id:
        return None
    try:
        plan = get_plan_type_from_price_id(price_id)
    except ValueError:
        return None
    if not is_paid_plan(plan):
        return None
    # A trial whose first charge failed simply ended: that reader never paid for the plan.
    trial_end = subscription.get('trial_end')
    period_start = subscription.get('current_period_start') or items[0].get('current_period_start')
    if trial_end and period_start and period_start <= trial_end:
        return None
    if not invoice or invoice.get('status') != 'open' or not invoice.get('attempted'):
        return None
    if invoice.get('billing_reason') != 'subscription_cycle':
        return None
    if (invoice.get('amount_remaining') or 0) <= 0:
        return None
    return PaymentIssue(status=status, plan=plan)


def needs_payment_issue_lookup(
    stored: Optional[Subscription], stripe_subscription: Optional[Mapping[str, Any]]
) -> bool:
    if not stored or stored.plan != PlanType.basic:
        return False
    subscription_id = stored.stripe_subscription_id
    # Organization grants store a one-time PaymentIntent here, not a subscription.
    return bool(
        subscription_id
        and not subscription_id.startswith('pi_')
        and stripe_subscription
        and stripe_subscription.get('id') == subscription_id
        and stripe_subscription.get('status') in RECOVERABLE_STATUSES
    )


def payment_issue_for(
    uid: str, stored: Optional[Subscription], stripe_subscription: Optional[Mapping[str, Any]]
) -> Optional[PaymentIssue]:
    """Reuse reconciliation's snapshot and only read its invoice for a stored Basic plan."""
    if stripe_subscription is None or not needs_payment_issue_lookup(stored, stripe_subscription):
        return None
    try:
        invoice_id = stripe_subscription.get('latest_invoice')
        invoice = (
            stripe_read(stripe.Invoice.retrieve, 'invoices', 'retrieve', invoice_id).to_dict()  # type: ignore[reportDeprecated]  # stripe public serialization API
            if isinstance(invoice_id, str) and invoice_id
            else None
        )
    except Exception as error:
        # Provider errors can carry account data: log the type only. No row is the safe answer.
        logger.warning('payment issue lookup failed uid=%s error_type=%s', uid, type(error).__name__)
        record_fallback(
            component='other',
            from_mode='stripe_payment_issue',
            to_mode='none',
            reason='unavailable',
            outcome='degraded',
        )
        return None
    issue = payment_issue_from_stripe(uid, stripe_subscription, invoice)
    if issue is not None:
        issue.monthly_switch = monthly_switch.offer(stripe_subscription, invoice)
    return issue
