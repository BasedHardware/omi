"""Tell the client that a declined charge can still be paid (read-only Stripe).

The webhook projects past_due to Basic unless dunning grace keeps the plan.
Use the subscription request's Stripe snapshot to report a PaymentIssue
only for past_due (or unpaid on Basic), when the user did not choose to
cancel and the latest renewal invoice is open with money due.
Two kinds: ``renewal_declined`` (a paid period's renewal or a plan switch
scheduled for that date failed) and
``trial_charge_declined`` (the first charge after a free trial failed). It never
writes, never charges and never returns a payment URL: the client opens a
Stripe-hosted page through POST /v1/payments/customer-portal. A declined yearly
renewal also carries the plan's monthly price as ``monthly_switch``
(utils/monthly_switch.py), applied by POST /v1/payments/payment-issue/monthly-switch;
a declined first trial charge never does, except for an account in the ``auto_monthly`` arm of the
yearly-decline-step-down test (utils/auto_monthly.py), whose issue also carries ``auto_monthly``.
"""

import logging
from typing import Any, Mapping, Optional

import stripe

from utils.billing_reads import stripe_read

from models.users import PaymentIssue, PlanType, Subscription
from utils import auto_monthly, monthly_switch
from utils.observability.fallback import record_fallback
from utils.subscription import get_plan_type_from_price_id, is_paid_plan

# The trial push copy lives with its quiet-hours rule in a module the notifications job can import
# without Stripe (utils/payment_recovery_push.py).
from utils.payment_recovery_push import TRIAL_DECLINE_NOTIFICATION_BODY, TRIAL_DECLINE_NOTIFICATION_TITLE

logger = logging.getLogger(__name__)

RECOVERABLE_STATUSES = frozenset({'past_due', 'unpaid'})
RENEWAL_DECLINED = 'renewal_declined'
TRIAL_CHARGE_DECLINED = 'trial_charge_declined'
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


def payment_recovery_issue(
    uid: str,
    subscription: Mapping[str, Any],
    previous_attributes: Optional[Mapping[str, Any]],
    invoice: Optional[Mapping[str, Any]],
) -> Optional[PaymentIssue]:
    """The first lapse's payable first-party issue (either kind), or None. Fails closed."""
    if not uid or not payment_recovery_transition(subscription, previous_attributes):
        return None
    if (subscription.get('metadata') or {}).get('app_id'):
        return None
    return payment_issue_from_stripe(uid, subscription, invoice)


def can_notify(issue: PaymentIssue, invoice: Optional[Mapping[str, Any]]) -> bool:
    # A trial decline grants grace even after Stripe stops retrying. Only the push needs a retry.
    return issue.kind != TRIAL_CHARGE_DECLINED or (issue.status == 'past_due' and _trial_retry_coming(invoice))


def _trial_retry_coming(invoice: Optional[Mapping[str, Any]]) -> bool:
    """Stripe will retry the declined first charge.

    Stripe dates the first retry in its own invoice.updated a few seconds after the past_due
    subscription event, so the webhook sees the first failed attempt with no date yet.
    """
    if not invoice:
        return False
    if invoice.get('next_payment_attempt'):
        return True
    return (
        invoice.get('attempt_count') == 1
        and invoice.get('status') == 'open'
        and invoice.get('collection_method') == 'charge_automatically'
    )


def push_switched_on(issue: PaymentIssue, renewal_enabled: bool, trial_mode: str) -> bool:
    """The kind's own switch: PAYMENT_RECOVERY_NOTIFICATION_ENABLED for renewals, TRIAL_DECLINE_PUSH_MODE for trials."""
    return trial_mode != 'off' if issue.kind == TRIAL_CHARGE_DECLINED else renewal_enabled


def notification_copy(issue: PaymentIssue) -> tuple[str, str]:
    if issue.kind == TRIAL_CHARGE_DECLINED:
        return TRIAL_DECLINE_NOTIFICATION_TITLE, TRIAL_DECLINE_NOTIFICATION_BODY
    return PAYMENT_RECOVERY_NOTIFICATION_TITLE, PAYMENT_RECOVERY_NOTIFICATION_BODY


def renewal_invoice(subscription: Mapping[str, Any], invoice: Mapping[str, Any]) -> bool:
    """A normal renewal, or the first charge of a plan switch scheduled for the renewal date.

    Stripe labels the switch charge ``subscription_update``, like an immediate plan change;
    only a scheduled switch has a schedule attached.
    """
    reason = invoice.get('billing_reason')
    return reason == 'subscription_cycle' or (reason == 'subscription_update' and bool(subscription.get('schedule')))


def trial_charge_period(subscription: Mapping[str, Any]) -> bool:
    """The first billed period after a trial, including item-level period dates."""
    items = (subscription.get('items') or {}).get('data') or []
    trial_end = subscription.get('trial_end')
    period_start = subscription.get('current_period_start') or (items[0].get('current_period_start') if items else None)
    return bool(trial_end and period_start and period_start <= trial_end)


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
    if not invoice or invoice.get('status') != 'open' or not invoice.get('attempted'):
        return None
    if not renewal_invoice(subscription, invoice):
        return None
    if (invoice.get('amount_remaining') or 0) <= 0:
        return None
    # The first period after a free trial starts at trial_end. Keep its open invoice
    # payable as a trial decline even after Stripe stops retrying it.
    if trial_charge_period(subscription):
        trial_start, start_date = subscription.get('trial_start'), subscription.get('start_date')
        # A trial added to a subscription that already ran is not a first charge: say nothing, as before.
        if not trial_start or not start_date or trial_start - start_date > 86400:
            return None
        return PaymentIssue(status=status, plan=plan, kind=TRIAL_CHARGE_DECLINED)
    return PaymentIssue(status=status, plan=plan)


def needs_payment_issue_lookup(
    stored: Optional[Subscription], stripe_subscription: Optional[Mapping[str, Any]]
) -> bool:
    if not stored or not stripe_subscription:
        return False
    status = stripe_subscription.get('status')
    if status not in RECOVERABLE_STATUSES or (stored.plan != PlanType.basic and status != 'past_due'):
        return False
    subscription_id = stored.stripe_subscription_id
    # Organization grants store a one-time PaymentIntent here, not a subscription.
    return bool(
        subscription_id and not subscription_id.startswith('pi_') and stripe_subscription.get('id') == subscription_id
    )


def payment_issue_for(
    uid: str, stored: Optional[Subscription], stripe_subscription: Optional[Mapping[str, Any]]
) -> Optional[PaymentIssue]:
    """The user's payable failed renewal or declined first trial charge, or None.

    Reuse reconciliation or billed identity. Never retry a failed subscription read here.
    """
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
    if issue is None:
        return None
    # Nothing is read for the test unless its rule enrolls this uid.
    issue.auto_monthly = auto_monthly.row_state(uid, stripe_subscription, invoice, issue)
    in_arm = issue.auto_monthly is not None and issue.auto_monthly.arm == auto_monthly.AUTO_MONTHLY
    if issue.kind == RENEWAL_DECLINED or in_arm:
        issue.monthly_switch = monthly_switch.offer(stripe_subscription, invoice)
    return issue
