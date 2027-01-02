"""Reconcile a terminal consumer subscription with other customers of the same owner."""

import logging
from typing import Callable

import stripe
from fastapi import HTTPException

from config import prepaid_code_redeem
from config.plan_catalog import PAID_PLAN_TYPES
from database import promotion_redemptions
from models.users import Subscription
from utils import stripe_uid_heal
from utils.executors import db_executor, run_blocking, stripe_executor
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
SEARCH_SETTLE_SECONDS = 300


async def redeems_trial(uid: str, previous: Subscription, customer: str | None, incoming: dict, now: int) -> bool:
    """The no-card redemption creates its own prepaid subscription before stopping the trial."""
    end = prepaid_code_redeem.prepaid_end(incoming)
    metadata = incoming.get('metadata') or {}
    promo_id = metadata.get('redeemed_promotion_code_id')
    if (
        not end
        or end <= now
        or previous.prepaid
        or not customer
        or incoming.get('customer') != customer
        or metadata.get('uid') != uid
        or metadata.get('app_id')
        or incoming.get('status') != 'active'
        or not incoming.get('id')
        or not isinstance(promo_id, str)
        or not promo_id
        or '/' in promo_id
    ):
        return False
    # The claim precedes Subscription.create. Its subscription_id can still be empty
    # when Stripe delivers the event before the create call has returned.
    receipt = await run_blocking(db_executor, promotion_redemptions.get, promo_id) or {}
    trial = receipt.get('overlapping_trial') or {}
    if (
        receipt.get('kind') != 'prepaid_no_card'
        or receipt.get('uid') != uid
        or receipt.get('subscription_id') not in ('', incoming['id'])
        or receipt.get('ends_at') != end
        or trial.get('customer') != customer
        or trial.get('id') != previous.stripe_subscription_id
        or not previous.current_period_end
        or trial.get('trial_end') != previous.current_period_end
    ):
        return False
    live = await run_blocking(stripe_executor, stripe.Subscription.retrieve, incoming['id'])
    tags = live.get('metadata') or {}
    return (
        live.get('id') == incoming['id']
        and live.get('customer') == customer
        and live.get('status') == 'active'
        and tags.get('uid') == uid
        and not tags.get('app_id')
        and tags.get('redeemed_promotion_code_id') == promo_id
        and prepaid_code_redeem.prepaid_end(live) == end
    )


def _search(uid: str, ended_id: str, now: int, project: Callable[[dict], Subscription | None]):
    for candidate in stripe_uid_heal.verified_candidates(uid, ended_id):
        live = candidate.to_dict()
        sub = project(live)
        if sub and sub.plan in PAID_PLAN_TYPES and (sub.current_period_end or 0) > now:
            return sub, live
    return None


def replacement(
    uid: str,
    event: dict,
    now: int,
    losing_access: bool,
    project: Callable[[dict], Subscription | None],
) -> tuple[Subscription, dict] | None:
    """Bound uncertainty by the signed event timestamp, never a sliding retry deadline."""
    ended_id = event['data']['object']['id']
    created = event.get('created')
    settling = isinstance(created, int) and -60 <= now - created < SEARCH_SETTLE_SECONDS
    unavailable = False
    for _ in range(1 if settling or not losing_access else 2):
        try:
            result = _search(uid, ended_id, now, project)
        except stripe.StripeError as exc:
            unavailable = True
            logger.warning('Stripe replacement search failed (%s)', type(exc).__name__)
        else:
            unavailable = False
            if result:
                return result
    if settling and losing_access:
        from utils.observability.billing_ledger import BINDING_EMPTY, BINDING_UNAVAILABLE

        (BINDING_UNAVAILABLE if unavailable else BINDING_EMPTY).inc()
        logger.info('stripe_binding_guard result=retry reason=%s', 'unavailable' if unavailable else 'empty')
        raise HTTPException(status_code=503, detail='Checking replacement subscription')
    if losing_access:
        logger.info("stripe_binding_guard result=no_replacement reason=%s", "unavailable" if unavailable else "empty")
    if unavailable:
        record_fallback(
            component='other',
            from_mode='stripe_uid_heal',
            to_mode='skip_search',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
    return None
