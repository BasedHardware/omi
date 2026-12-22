"""Stop only the Omi Pro trial recorded at prepaid admission, after the entitlement commits."""

import logging
import time
from contextlib import nullcontext

import stripe

from config import prepaid_code_redeem, rollout_cohorts
from database import auth, users
from utils import cancel_grace, monthly_coupon, subscription_mutation
from utils.stripe import TERMINAL_SUBSCRIPTION_STATUSES

logger = logging.getLogger(__name__)


class PlanConflict(Exception):
    """The account cannot safely replace a billing plan with prepaid access."""


def enabled(uid: str) -> bool:
    return rollout_cohorts.in_rollout_cohort(uid, 'prepaid-trial-overlap')


def claim_lock(uid: str):
    # Auto-claim, a gift link and a different code can race on the same account.
    return subscription_mutation.exclusive(f'prepaid-{uid}') if enabled(uid) else nullcontext()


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
    if not enabled(uid):
        return None
    customer = users.get_stripe_customer_id(uid)
    if not customer:
        return None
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
    if trial and not _verified(uid):
        raise PlanConflict
    return trial


def stop_renewal(uid: str, trial: dict, receipt: str) -> None:
    """The caller has revalidated the entitlement. Keep it even if Stripe needs recovery."""
    sid = trial['id']
    try:
        with subscription_mutation.exclusive(sid):
            if not _verified(uid) or users.get_stripe_customer_id(uid) != trial['customer']:
                raise PlanConflict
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
    except Exception as error:
        logger.error(
            'prepaid_trial_recovery uid=%s trial=%s receipt=%s trial_end=%s error=%s',
            uid,
            sid,
            receipt,
            trial['trial_end'],
            type(error).__name__,
        )
