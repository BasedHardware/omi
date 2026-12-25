"""What may stand next to a prepaid code or free month: no paid or payable checkout, and only the Omi Pro trial
recorded at admission, which stops renewing after the entitlement commits."""

import logging
import time
from collections.abc import Iterator, Mapping
from typing import Any

import stripe

from config import prepaid_code_redeem
from config.subscription_promo import PROMO_FIELD
from database import auth, stripe_checkout, users
from models.stripe_subscription_write import open_checkouts
from utils import cancel_grace, monthly_coupon, stripe_uid_heal, subscription_mutation
from utils.billing_reads import stripe_read
from utils.stripe import TERMINAL_SUBSCRIPTION_STATUSES

logger = logging.getLogger(__name__)


class PlanConflict(Exception):
    """The account cannot safely replace a billing plan with prepaid access."""


def buyer(uid: str) -> dict[str, Any]:
    """A fresh read of the Stripe customer, the remembered checkouts and any free month. Hold the account lock."""
    fields = ('stripe_customer_id', stripe_checkout.INTENT_FIELD, stripe_checkout.OPEN_FIELD, PROMO_FIELD)
    return users.get_existing_user_subscription_and_fields(uid, fields)[1]


def _checkouts(user: dict[str, Any], wait: bool) -> Iterator[Any]:
    service = 'checkout.sessions'
    for sid in reversed(open_checkouts(user)):
        try:
            yield stripe_read(stripe.checkout.Session.retrieve, service, 'retrieve', sid, expand=['subscription'])
        except stripe.InvalidRequestError as error:
            if error.code != 'resource_missing':
                raise
    customer = user.get('stripe_customer_id')
    if customer and wait:  # only first purchases are remembered by ID
        page = stripe_read(stripe.checkout.Session.list, service, 'list', customer=customer, status='open', limit=100)
        yield from page.data


def require_settled(uid: str, user: dict[str, Any], *, wait: bool = True) -> None:
    """Refuse next to a checkout that was paid (PlanConflict) or is not settled yet (Unavailable). Only reads Stripe.

    ``wait`` also refuses one that is still open. What the linked customer bought is left to the caller, who reads
    that customer's subscriptions."""
    try:
        for session in _checkouts(user, wait):
            state, bought = session.get('status'), session.get('subscription')
            if not stripe_uid_heal.owned(session, uid, None) or state == 'expired' or (state == 'open' and not wait):
                continue
            status = bought.get('status') if state == 'complete' and isinstance(bought, Mapping) else None
            if status in TERMINAL_SUBSCRIPTION_STATUSES:
                continue
            if status and session.get('customer') == user.get('stripe_customer_id'):
                continue
            if status in stripe_uid_heal.LIVE_STATUSES:
                raise PlanConflict
            raise subscription_mutation.Unavailable(subscription_mutation.RETRY)
    except stripe.StripeError as error:
        raise subscription_mutation.Unavailable(subscription_mutation.RETRY) from error


def _verified(uid: str) -> bool:
    reader = auth.get_user_from_uid(uid) or {}
    return reader.get('uid') == uid and reader.get('email_verified') is True and not reader.get('disabled')


def _target(uid: str, customer: str, sub: dict) -> dict:
    metadata = sub.get('metadata') or {}
    items = (sub.get('items') or {}).get('data') or []
    end = sub.get('trial_end')
    if (
        not sub.get('id')
        or sub.get('customer') != customer
        or metadata.get('uid') != uid
        or metadata.get('app_id')
        or metadata.get(cancel_grace.PREPAID_DAYS)
        or metadata.get(cancel_grace.SHOPIFY_ORDER)
        or metadata.get('sub_type') != 'unlimited'
        or sub.get('status') != 'trialing'
        or type(end) is not int
        or end <= time.time()
        or sub.get('current_period_end') != end
        or len(items) != 1
        or not monthly_coupon.is_pro(items[0].get('price'))
        or prepaid_code_redeem.is_prepaid_subscription(sub)
        or sub.get('schedule')
        or sub.get('discount')
        or sub.get('discounts')
        or (sub.get('cancel_at') and sub['cancel_at'] > end)
    ):
        raise PlanConflict
    return {'id': sub['id'], 'customer': customer, 'trial_end': end}


def matches(uid: str, trial: dict, sub: dict) -> bool:
    try:
        return _target(uid, trial['customer'], sub) == trial
    except PlanConflict:
        return False


def find(uid: str) -> dict | None:
    """A stored active row may represent a trial. Require one unambiguous live Stripe plan."""
    customer = users.get_stripe_customer_id(uid)
    trial = find_for_customer(uid, customer) if customer else None
    if trial:
        verify_owner(uid, trial)
    return trial


def find_for_customer(uid: str, customer: str) -> dict | None:
    trial = None
    for sub in stripe.Subscription.list(customer=customer, status='all', limit=100).auto_paging_iter():
        metadata = sub.get('metadata') or {}
        if sub.get('status') in TERMINAL_SUBSCRIPTION_STATUSES or metadata.get('app_id'):
            continue
        if metadata.get('uid') not in (None, uid):
            continue
        if trial:
            raise PlanConflict
        trial = _target(uid, customer, sub)
    return trial


def verify_owner(uid: str, trial: dict) -> None:
    if (
        not subscription_mutation.trial_overlap_enabled(uid)
        or not _verified(uid)
        or users.get_stripe_customer_id(uid) != trial['customer']
    ):
        raise PlanConflict


def stop_renewal(uid: str, trial: dict, receipt: str) -> None:
    """The caller has revalidated the entitlement. Keep it even if Stripe needs recovery."""
    sid = trial['id']
    try:
        with subscription_mutation.exclusive(sid):
            verify_owner(uid, trial)
            stop_locked(uid, trial, receipt)
    except Exception as error:
        logger.error(
            'prepaid_trial_recovery uid=%s trial=%s receipt=%s trial_end=%s error=%s',
            uid,
            sid,
            receipt,
            trial['trial_end'],
            type(error).__name__,
        )


def stop_locked(uid: str, trial: dict, receipt: str) -> None:
    """Stripe-only step after acquiring both locks and checking the account binding."""
    sid = trial['id']
    live = stripe.Subscription.retrieve(sid)
    if live.get('status') in TERMINAL_SUBSCRIPTION_STATUSES:
        return
    if _target(uid, trial['customer'], live) != trial:
        raise PlanConflict
    if live.get('cancel_at_period_end') or live.get('cancel_at'):
        return
    # Pin the original trial boundary. A relative period-end write could instead
    # stop a later paid period if Stripe advances the clock during the request.
    updated = stripe.Subscription.modify(
        sid,
        cancel_at=trial['trial_end'],
        proration_behavior='none',
        idempotency_key=f"prepaid-trial-{sid}-{trial['trial_end']}",
    )
    if updated.get('cancel_at') != trial['trial_end'] or not matches(uid, trial, updated):
        raise PlanConflict
    logger.info('prepaid_trial_stopped uid=%s trial=%s receipt=%s', uid, sid, receipt)
