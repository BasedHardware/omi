"""End the subscriptions of marketplace apps that were rejected, deleted or unpublished for good.

``run_forever`` is a timer of the backend process, started in main.py. It carries out the orders in
``database.app_subscription_stops``. A subscription ends at the period its owner already paid for; one with
a failed payment ends at once, because Stripe would otherwise go on trying to collect.

An app that comes back takes its stops back: a subscription that has not ended yet goes on and is charged at
its normal next date, never earlier. Every stop made here is marked in Stripe in the same call, so a
cancellation by the person is never undone. Each person gets at most one running subscription back. What has
ended stays ended.

A pass that could not read or write everything is tried again with growing pauses and logged as an error
each time. A clean pass is repeated a day later, for a checkout or another pass that was still open.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

import stripe

import database.app_subscription_stops as stops_db
from database.apps import get_app_by_id_db
from utils import stripe as stripe_utils
from utils.executors import run_blocking, stripe_executor
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 300
RECHECK_AFTER = timedelta(days=1)
FIRST_RETRY = timedelta(minutes=5)
LONGEST_RETRY = timedelta(hours=6)
# Subscription metadata: this timer, not the person, set it to end.
STOP_MARK = 'ended_with_app'
_FAILED_PAYMENT_STATUSES = frozenset({'past_due', 'unpaid'})


class StopIncomplete(Exception):
    """Some subscriptions of the app could not be confirmed as ending."""


def _escaped(value: str) -> str:
    return value.replace('\\', '\\\\').replace("'", "\\'")


def billing_app_subscriptions(uid: str) -> list[Any]:
    """Every app subscription of this person that Stripe has not ended. A failed read raises."""
    if not stripe.api_key:
        return []
    query = f"metadata['uid']:'{_escaped(uid)}'"
    return [
        subscription
        for subscription in stripe.Subscription.search(query=query, limit=100).auto_paging_iter()
        if (subscription.get('metadata') or {}).get('app_id')
        and subscription.get('status') in stripe_utils.CANCELABLE_SUBSCRIPTION_STATUSES
    ]


def _live_subscriptions(order: Mapping[str, Any]) -> list[Any]:
    """The app's subscriptions that Stripe has not ended. Any failed Stripe read raises."""
    app_id = order['app_id']
    found: dict[str, Any] = {}
    # The price list is current; search can lag but also finds a product the app no longer names.
    if order.get('product_id'):
        for price in stripe.Price.list(product=order['product_id'], limit=100).auto_paging_iter():
            for subscription in stripe.Subscription.list(price=price['id'], limit=100).auto_paging_iter():
                found[subscription['id']] = subscription
    query = f"metadata['app_id']:'{_escaped(app_id)}'"
    for subscription in stripe.Subscription.search(query=query, limit=100).auto_paging_iter():
        found.setdefault(subscription['id'], subscription)
    return [
        subscription
        for subscription in found.values()
        # The label is the only proof of ownership: a product id alone never ends a subscription.
        if (subscription.get('metadata') or {}).get('app_id') == app_id
        and subscription.get('status') in stripe_utils.CANCELABLE_SUBSCRIPTION_STATUSES
    ]


def _stop(subscription: Mapping[str, Any]) -> None:
    if subscription['status'] not in _FAILED_PAYMENT_STATUSES:
        ending = stripe.Subscription.modify(subscription['id'], cancel_at_period_end=True, metadata={STOP_MARK: '1'})
        if not stripe_utils.cancellation_confirmed(ending):
            raise stripe_utils.CancellationUnconfirmed
        return
    ended = stripe.Subscription.cancel(subscription['id'], invoice_now=False, prorate=False)
    if ended.get('status') not in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
        raise stripe_utils.CancellationUnconfirmed


def _to_resume(subscriptions: list[Any]) -> list[Any]:
    """The marked stops to take back: one per person, and none for a person who pays for the app already."""

    def person(subscription: Mapping[str, Any]) -> str:
        return subscription['metadata'].get('uid') or subscription['customer']

    served = {person(s) for s in subscriptions if not stripe_utils.cancellation_confirmed(s)}
    chosen = []
    for subscription in sorted(subscriptions, key=lambda s: s['current_period_end'], reverse=True):
        if (
            subscription['metadata'].get(STOP_MARK)
            and subscription['cancel_at_period_end']
            and subscription['status'] not in _FAILED_PAYMENT_STATUSES
            and person(subscription) not in served
        ):
            served.add(person(subscription))
            chosen.append(subscription)
    return chosen


def _resume(subscription: Mapping[str, Any]) -> None:
    going_on = stripe.Subscription.modify(subscription['id'], cancel_at_period_end=False, metadata={STOP_MARK: ''})
    if stripe_utils.cancellation_confirmed(going_on):
        raise StopIncomplete


def carry_out(order: Mapping[str, Any], now: datetime) -> str:
    """One pass over one order. Returns its outcome; raises when anything is left unconfirmed."""
    app = get_app_by_id_db(order['app_id']) if order['reason'] != stops_db.DELETED else None
    if app and app.get('approved') and not app.get('private'):
        outcome, change, targets = 'offered_again', _resume, _to_resume(_live_subscriptions(order))
    elif order.get('reoffered_at'):
        # Back, and now under review for an edit. A new rejection or hiding would have replaced this order.
        stops_db.finish(order, 'not_offered', now)
        return 'not_offered'
    else:
        outcome, change = 'stopped', _stop
        targets = [s for s in _live_subscriptions(order) if not stripe_utils.cancellation_confirmed(s)]
    failed = 0
    for subscription in targets:
        try:
            change(subscription)
        except (stripe.StripeError, stripe_utils.CancellationUnconfirmed, StopIncomplete) as error:
            failed += 1
            logger.warning('app subscription change refused app_id=%s: %s', order['app_id'], type(error).__name__)
    if failed:
        raise StopIncomplete
    recheck_at = order['due_at'] + RECHECK_AFTER
    if now < recheck_at:
        stops_db.retry_later(order, recheck_at, None)
        return 'recheck'
    stops_db.finish(order, outcome, now)
    return outcome


def _retry_pause(attempts: int) -> timedelta:
    return min(FIRST_RETRY * 2 ** min(attempts, 10), LONGEST_RETRY)


def run_due(now: datetime) -> dict[str, int]:
    """Carry out every due order; one failing app never holds up the others."""
    counts: dict[str, int] = {}
    if not stripe.api_key:
        return counts
    for order in stops_db.due_orders(now):
        try:
            outcome = carry_out(order, now)
        except Exception as error:  # noqa: BLE001 - every failure is recorded on the order and tried again
            outcome = 'failed'
            attempts = int(order.get('attempts') or 0)
            logger.error(
                'app subscription stop failed app_id=%s attempts=%s error_type=%s',
                order['app_id'],
                attempts + 1,
                type(error).__name__,
            )
            record_fallback(
                component='app_subscription_stop',
                from_mode='stop',
                to_mode='retry',
                reason='provider_error',
                outcome='degraded',
                log=logger,
            )
            stops_db.retry_later(order, now + _retry_pause(attempts), type(error).__name__)
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


async def run_forever(interval_seconds: int = INTERVAL_SECONDS) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await run_blocking(stripe_executor, run_due, datetime.now(timezone.utc))
        except Exception as error:  # noqa: BLE001 - the timer outlives a pass that could not start
            logger.error('app subscription stop pass failed error_type=%s', type(error).__name__)
