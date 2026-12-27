"""Reconcile a terminal consumer subscription with other customers of the same owner."""

import logging
import time
from typing import Callable

import stripe
from fastapi import HTTPException

from config import prepaid_code_redeem
from config.plan_catalog import PAID_PLAN_TYPES
from database import promotion_redemptions, users as users_db
from models.stripe_subscription_write import StripeHandover, StripeSubscriptionWrite
from models.users import Subscription
from utils import stripe_uid_heal
from utils.executors import db_executor, run_blocking, stripe_executor
from utils.observability import billing_ledger
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
SEARCH_SETTLE_SECONDS = 300
Project = Callable[[dict], Subscription | None]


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


def _active_paid(obj: dict, project: Project) -> Subscription | None:
    now = int(time.time())
    start = obj.get('current_period_start')
    end = obj.get('current_period_end')
    if (
        obj.get('status') != 'active'
        or type(end) is not int
        or end <= now
        or (start is not None and (type(start) is not int or start > now))
    ):
        return None
    items = (obj.get('items') or {}).get('data')
    if not items or not (items[0].get('price') or {}).get('id'):
        return None
    sub = project(obj)
    if sub and sub.plan in PAID_PLAN_TYPES and (sub.current_period_end or 0) > now:
        return sub
    return None


def _other_subscription(obj: dict, bound_id: str, customer: str) -> bool:
    sid, other = obj.get('id'), obj.get('customer')
    return bool(
        isinstance(sid, str) and sid and sid != bound_id and isinstance(other, str) and other and other != customer
    )


def _renewal_hint(uid: str, event: dict, bound_id: str, customer: str, project: Project) -> dict | None:
    """Keep only retrieval coordinates, never a cached entitlement or a webhook payload."""
    obj = event['data']['object']
    metadata = obj.get('metadata') or {}
    if (
        event['type'] == 'customer.subscription.deleted'
        or type(event.get('created')) is not int
        or metadata.get('uid') != uid
        or metadata.get('app_id')
        or not _other_subscription(obj, bound_id, customer)
        or not _active_paid(obj, project)
    ):
        return None
    return dict(
        bound_id=bound_id, bound_customer=customer, id=obj['id'], customer=obj['customer'], created=event['created']
    )


def _verified_handover(uid: str, hint: dict, project: Project) -> tuple[Subscription, dict] | None:
    """Recheck the hint even if Search has not indexed the renewal yet."""
    try:
        candidate = stripe_uid_heal.verified_candidate(uid, hint['id'], hint['customer'])
    except (stripe.StripeError, TimeoutError):
        # A known subscription may still be paying, even after the search settling window.
        billing_ledger.BINDING_UNAVAILABLE.inc()
        logger.info('stripe_handover result=retry reason=unavailable')
        raise HTTPException(503, 'Checking replacement subscription') from None
    if candidate is not None:
        live = candidate.to_dict()
        sub = _active_paid(live, project)
        if sub:
            return sub, live
    logger.info('stripe_handover result=rejected')
    return None


async def other_customer_event(
    uid: str, event: dict, previous: Subscription, customer: str, expected: dict | None, keep: bool, project: Project
) -> dict | None:
    """Keep a live binding until it ends. If it already ended, use only a verified live renewal."""
    bound_id = previous.stripe_subscription_id
    if not bound_id:
        return None
    hint = _renewal_hint(uid, event, bound_id, customer, project)
    if not hint:
        return None
    if (
        keep
        and isinstance(expected, dict)
        and expected.get('bound_id') == bound_id
        and expected.get('bound_customer') == customer
        and type(expected.get('created')) is int
        and expected['created'] >= hint['created']
    ):
        return None
    verified = await run_blocking(stripe_executor, _verified_handover, uid, hint, project)
    if not verified:
        return None
    if not keep:
        return verified[1]
    saved = await run_blocking(
        db_executor,
        users_db.update_user_subscription,
        uid,
        previous.model_dump(),
        stripe_write=StripeSubscriptionWrite(previous, None, customer, StripeHandover(expected, hint)),
    )
    if saved == 'changed':
        billing_ledger.BINDING_CHANGED.inc()
        raise HTTPException(503, 'Subscription changed during reconciliation')
    if saved == 'applied':
        logger.info('stripe_handover result=remembered')
    return None


def _search(
    uid: str, ended_id: str, now: int, project: Project, handover: StripeHandover | None, customer: str | None = None
):
    for candidate in stripe_uid_heal.verified_candidates(uid, ended_id, customer=customer):
        live = candidate.to_dict()
        # Search must not rebind a rejected hint to a different customer.
        hint = handover.expected if handover else None
        if isinstance(hint, dict) and hint.get('id') == live.get('id') and hint.get('customer') != live.get('customer'):
            continue
        sub = _active_paid(live, project) if handover else project(live)
        if sub and sub.plan in PAID_PLAN_TYPES and (sub.current_period_end or 0) > now:
            return sub, live
    return None


def replacement(
    uid: str,
    event: dict,
    now: int,
    losing_access: bool,
    project: Project,
    handover: StripeHandover | None = None,
) -> tuple[Subscription, dict] | None:
    """Only a completed customer lookup can establish absence for an opted-in binding."""
    ended = event['data']['object']
    ended_id = ended['id']
    hint = handover.expected if handover else None
    matched = (
        isinstance(hint, dict)
        and hint.get('bound_id') == ended_id
        and hint.get('bound_customer') == ended.get('customer')
        and _other_subscription(hint, ended_id, ended['customer'])
    )
    incomplete = False
    if handover:
        # An observed customer may now be paying on a different subscription ID.
        customers = [ended['customer']]
        if matched and hint:
            customers.append(hint['customer'])
        for customer in customers:
            try:
                result = _search(uid, ended_id, now, project, handover, customer)
            except (stripe.StripeError, TimeoutError):
                incomplete = True
            else:
                if result:
                    return result
    if matched and hint:
        direct = _verified_handover(uid, hint, project)
        if direct:
            return direct
    created = event.get('created')
    settling = isinstance(created, int) and -60 <= now - created < SEARCH_SETTLE_SECONDS
    unavailable = False
    for _ in range(1 if settling or not losing_access else 2):
        try:
            result = _search(uid, ended_id, now, project, handover)
        except stripe.StripeError as exc:
            unavailable = True
            logger.warning('Stripe replacement search failed (%s)', type(exc).__name__)
        else:
            unavailable = False
            if result:
                return result
    if incomplete or (handover and unavailable) or (settling and losing_access):
        unavailable = unavailable or incomplete
        (billing_ledger.BINDING_UNAVAILABLE if unavailable else billing_ledger.BINDING_EMPTY).inc()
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
