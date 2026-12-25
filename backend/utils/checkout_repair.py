"""Grant a first card purchase on app open when its webhook is late or lost.

A first-time buyer has no stored Stripe customer until a webhook lands, so the other app-open repairs have nothing to
start from. The checkouts they started are listed on their account (``database.stripe_checkout``): read those
sessions, newest first, and store the plan the webhook would store. Reads Stripe only; it never charges, cancels or
acknowledges.

One lookup at a time per account and session, at most one a minute while the session is open. A session that expired,
or whose purchase was cancelled, refunded or disputed, is closed for good. One that completed but cannot be granted
(another owner, an unknown price, a declined charge) is asked about once a day. BILLING_UID_SUBSCRIPTION_HEAL=false
turns it off with the other lookup.
"""

import asyncio
import logging
import time
from typing import Any, Callable, Mapping

import stripe

from database import stripe_checkout, users as users_db
from database.firestore_read_scope import request_read_budget
from models.stripe_subscription_write import StripeSubscriptionWrite, open_checkouts
from models.users import PlanType, Subscription
from utils import stripe_uid_heal
from utils.billing_reads import read_billing_db, read_billing_stripe, stripe_read
from utils.observability.fallback import record_fallback
from utils.other.list_budget import ListReadBudget
from utils.subscription_state_machine import subscription_write_data

logger = logging.getLogger(__name__)

OPEN_SECONDS = 60
BUDGET_SECONDS = 6.0
EXPAND = ['invoice.charge', 'subscription.latest_invoice.charge']
Resolve = Callable[[str, list[Any]], tuple[Subscription, Any] | None]


def _verdict(uid: str, session: Any, reserved: str | None, resolve: Resolve) -> Subscription | str:
    """The plan this session bought, or ``open``, ``closed`` or ``hold`` (see the module docstring)."""
    if session.get('status') != 'complete':
        return 'closed' if session.get('status') == 'expired' else 'open'
    sub = session.get('subscription')
    if not stripe_uid_heal.owned(session, uid, reserved) or not isinstance(sub, Mapping):
        return 'hold'
    metadata = sub.get('metadata') or {}
    if metadata.get('uid') != uid or metadata.get('app_id') or sub.get('customer') != session.get('customer'):
        return 'hold'
    if (
        sub.get('status') in ('canceled', 'incomplete_expired')
        or stripe_uid_heal.returned(session.get('invoice'))
        or stripe_uid_heal.returned(sub.get('latest_invoice'))
    ):
        return 'closed'
    if sub.get('status') not in stripe_uid_heal.LIVE_STATUSES or session.get('payment_status') == 'unpaid':
        return 'hold'
    found = resolve(uid, [sub])
    return found[0] if found and (found[0].current_period_end or 0) > time.time() else 'hold'


async def _repair(uid: str, resolve: Resolve) -> Subscription | None:
    for session_id in await read_billing_db(stripe_checkout.pending_sessions, uid):
        if await read_billing_db(stripe_uid_heal.claim, uid, session_id, seconds=OPEN_SECONDS):
            granted = await _look_up(uid, session_id, resolve)
            if granted:
                return granted
    return None


async def _look_up(uid: str, session_id: str, resolve: Resolve) -> Subscription | None:
    for _ in range(2):
        stored, user = await read_billing_db(
            users_db.get_existing_user_subscription_and_fields,
            uid,
            ('stripe_customer_id', stripe_checkout.INTENT_FIELD, stripe_checkout.OPEN_FIELD),
        )
        intent = user.get(stripe_checkout.INTENT_FIELD) or {}
        paid = stored and stored.plan != PlanType.basic and (stored.current_period_end or 0) > time.time()
        if user.get('stripe_customer_id') or paid:
            return stored  # a webhook or another open got here first
        if session_id not in open_checkouts(user) or (stored and stored.provider):
            return None
        session: Any = {}
        try:
            session = await read_billing_stripe(
                stripe_read,
                stripe.checkout.Session.retrieve,
                'checkout.sessions',
                'retrieve',
                session_id,
                expand=EXPAND,
            )
            reserved = intent.get('customer') if intent.get('session') == session_id else None
            bought = _verdict(uid, session, reserved, resolve)
        except stripe.InvalidRequestError as error:
            # Stripe does not know this session: asking every minute cannot help.
            logger.warning('checkout_repair refused by Stripe: %s', error.code)
            _record('unavailable', 'degraded')
            bought = 'hold'
        if bought == 'closed':
            await read_billing_db(stripe_checkout.close_session, uid, session_id)
        elif bought == 'hold':
            await read_billing_db(stripe_uid_heal.claim, uid, session_id, renew=True)
        if not isinstance(bought, Subscription):
            return None
        if stored and stored.stripe_subscription_id == bought.stripe_subscription_id:
            return None  # its own webhook named it already: the stored-subscription repair decides
        saved = await read_billing_db(
            users_db.update_user_subscription,
            uid,
            subscription_write_data(bought, session['subscription']),
            stripe_write=StripeSubscriptionWrite(stored, session['customer'], None, session_id),
        )
        if saved == 'applied':
            logger.info('checkout_repair granted a first purchase uid=%s', uid)
            _record('local_heal', 'recovered')
            return bought
    return None


def _record(reason: str, outcome: str) -> None:
    record_fallback(
        component='webhook',
        from_mode='checkout_webhook',
        to_mode='checkout_session',
        reason=reason,
        outcome=outcome,
        log=logger,
    )


async def repair(uid: str, resolve: Resolve) -> Subscription | None:
    """The stored plan once it holds this purchase, else None. Never fails the screen that asked.

    The lookup runs on a budget of its own: a slow Stripe must not use up the plan read's."""
    outer = request_read_budget.get()
    seconds = BUDGET_SECONDS if outer is None else min(BUDGET_SECONDS, outer.remaining_seconds / 2)
    token = request_read_budget.set(ListReadBudget(deadline_monotonic=time.monotonic() + seconds))
    try:
        async with asyncio.timeout(max(0, seconds)):
            return await _repair(uid, resolve)
    except Exception as error:
        logger.warning('checkout_repair skipped: %s', type(error).__name__)
        _record('unavailable', 'degraded')
        return None
    finally:
        request_read_budget.reset(token)
