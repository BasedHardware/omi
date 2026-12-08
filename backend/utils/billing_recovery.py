"""Tell the client that a declined charge can still be paid (read-only Stripe).

The webhook deliberately projects a past_due subscription to Basic
(utils/subscription_state_machine.py), so the stored plan alone cannot say why a
payer is on Free. This module reads Stripe for that one case and reports a
PaymentIssue only when the stored subscription is past_due or unpaid, the user
did not choose to cancel, and its latest cycle invoice is open with money due.
Two kinds: ``renewal_declined`` (a paid period's renewal failed) and
``trial_charge_declined`` (the first charge after a free trial failed; shown only
while the subscription is past_due and Stripe still schedules a retry). It never
writes, never charges and never returns a payment URL: the client opens a
Stripe-hosted page through POST /v1/payments/customer-portal. A declined yearly
renewal also carries the plan's monthly price as ``monthly_switch``
(utils/monthly_switch.py), applied by POST /v1/payments/payment-issue/monthly-switch;
a declined first trial charge never does.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Mapping, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import stripe

from models.users import PaymentIssue, PlanType, Subscription
from utils import monthly_switch
from utils.observability.fallback import record_fallback
from utils.subscription import get_plan_type_from_price_id, is_paid_plan

logger = logging.getLogger(__name__)

RECOVERABLE_STATUSES = frozenset({'past_due', 'unpaid'})
RENEWAL_DECLINED = 'renewal_declined'
TRIAL_CHARGE_DECLINED = 'trial_charge_declined'
PAYMENT_RECOVERY_NOTIFICATION_TITLE = 'Payment declined'
PAYMENT_RECOVERY_NOTIFICATION_BODY = 'Update your payment method to restore your subscription benefits.'
TRIAL_DECLINE_NOTIFICATION_TITLE = 'Your card was declined'
TRIAL_DECLINE_NOTIFICATION_BODY = 'Your Omi plan did not start. Update your card to turn it on.'
# Shared by the webhook push and the deferred one (utils/other/trial_decline_deferred_push.py).
PAYMENT_RECOVERY_NOTIFICATION_SOURCE = 'stripe_subscription_recovery'
PAYMENT_RECOVERY_NOTIFICATION_DATA = {'type': 'payment_issue', 'navigate_to': '/conversations'}
# The trial-decline push is never sent from 22:00 to 08:00 in the owner's stored time zone.
QUIET_HOURS_START, QUIET_HOURS_END = 22, 8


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


def payment_recovery_notification_issue(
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


def push_switched_on(issue: PaymentIssue, renewal_enabled: bool, trial_mode: str) -> bool:
    """The kind's own switch: PAYMENT_RECOVERY_NOTIFICATION_ENABLED for renewals, TRIAL_DECLINE_PUSH_MODE for trials."""
    return trial_mode != 'off' if issue.kind == TRIAL_CHARGE_DECLINED else renewal_enabled


def notification_copy(issue: PaymentIssue) -> tuple[str, str]:
    if issue.kind == TRIAL_CHARGE_DECLINED:
        return TRIAL_DECLINE_NOTIFICATION_TITLE, TRIAL_DECLINE_NOTIFICATION_BODY
    return PAYMENT_RECOVERY_NOTIFICATION_TITLE, PAYMENT_RECOVERY_NOTIFICATION_BODY


def local_hour(time_zone: Any, now: Optional[datetime] = None) -> Optional[int]:
    """The hour in the stored IANA zone, or None when the zone is missing or unknown."""
    if not isinstance(time_zone, str) or not time_zone:
        return None
    try:
        zone = ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None
    return (now or datetime.now(timezone.utc)).astimezone(zone).hour


def in_quiet_hours(hour: Optional[int]) -> bool:
    """22:00 to 08:00 local. An unknown zone counts as quiet: a night push is worse than none."""
    return hour is None or hour >= QUIET_HOURS_START or hour < QUIET_HOURS_END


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
    if invoice.get('billing_reason') != 'subscription_cycle':
        return None
    if (invoice.get('amount_remaining') or 0) <= 0:
        return None
    # The first period after a free trial starts at trial_end: its declined invoice is the
    # trial's first charge, not a renewal. It is shown only while Stripe still retries it, so a
    # subscription left past_due or unpaid after the last retry never shows it.
    trial_end = subscription.get('trial_end')
    period_start = subscription.get('current_period_start') or items[0].get('current_period_start')
    if trial_end and period_start and period_start <= trial_end:
        trial_start, start_date = subscription.get('trial_start'), subscription.get('start_date')
        # A trial added to a subscription that already ran is not a first charge: say nothing, as before.
        if not trial_start or not start_date or trial_start - start_date > 86400:
            return None
        if status != 'past_due' or not invoice.get('next_payment_attempt'):
            return None
        return PaymentIssue(status=status, plan=plan, kind=TRIAL_CHARGE_DECLINED)
    return PaymentIssue(status=status, plan=plan)


def payment_issue_for(
    uid: str, stored: Optional[Subscription], stripe_subscription: Optional[Mapping[str, Any]]
) -> Optional[PaymentIssue]:
    """The user's payable failed renewal or declined first trial charge, or None.

    Reuses reconciliation's subscription snapshot and only reads its invoice for
    a stored Basic plan. A failed reconciliation lookup never triggers a retry here.
    """
    if not stored or stored.plan != PlanType.basic:
        return None
    subscription_id = stored.stripe_subscription_id
    # Organization grants store a one-time PaymentIntent here, not a subscription.
    if not subscription_id or subscription_id.startswith('pi_'):
        return None
    if not stripe_subscription or stripe_subscription.get('id') != subscription_id:
        return None
    if stripe_subscription.get('status') not in RECOVERABLE_STATUSES:
        return None
    try:
        invoice_id = stripe_subscription.get('latest_invoice')
        invoice = (
            stripe.Invoice.retrieve(invoice_id).to_dict()  # type: ignore[reportDeprecated]  # stripe public serialization API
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
    if issue is not None and issue.kind == RENEWAL_DECLINED:
        issue.monthly_switch = monthly_switch.offer(stripe_subscription, invoice)
    return issue
