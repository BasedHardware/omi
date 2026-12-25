"""End the subscriptions of marketplace apps that were rejected, deleted or unpublished for good.

``run_forever`` is a timer of the backend process, started in main.py. It carries out the orders in
``database.app_subscription_stops``. A subscription ends at the period its owner already paid for; one with
a failed payment ends at once, because Stripe would otherwise go on trying to collect. A stop is never
undone: approving the app again charges nobody, and whoever wants the app back subscribes again.

A pass that could not read or write everything is tried again with growing pauses and logged as an error
each time. A clean pass is repeated a day later, for a checkout that was still open during the first one.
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


def _still_charging(order: Mapping[str, Any]) -> list[Any]:
    """The app's subscriptions that will charge again. Any failed Stripe read raises."""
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
    until = order.get('reoffered_at')
    return [
        subscription
        for subscription in found.values()
        # The label is the only proof of ownership: a product id alone never ends a subscription.
        if (subscription.get('metadata') or {}).get('app_id') == app_id
        and subscription.get('status') in stripe_utils.CANCELABLE_SUBSCRIPTION_STATUSES
        and not stripe_utils.cancellation_confirmed(subscription)
        and (until is None or subscription['created'] <= until.timestamp())
    ]


def _stop(subscription: Mapping[str, Any]) -> None:
    if subscription['status'] not in _FAILED_PAYMENT_STATUSES:
        stripe_utils.cancel_subscription(subscription['id'])
        return
    ended = stripe.Subscription.cancel(subscription['id'], invoice_now=False, prorate=False)
    if ended.get('status') not in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
        raise stripe_utils.CancellationUnconfirmed


def carry_out(order: Mapping[str, Any], now: datetime) -> str:
    """One pass over one order. Returns its outcome; raises when anything is left unconfirmed."""
    if order['reason'] == stops_db.UNPUBLISHED:
        app = get_app_by_id_db(order['app_id'])
        if app and app.get('approved') and not app.get('private'):
            stops_db.finish(order, 'offered_again', now)
            return 'offered_again'
    failed = 0
    for subscription in _still_charging(order):
        try:
            _stop(subscription)
        except (stripe.StripeError, stripe_utils.CancellationUnconfirmed) as error:
            failed += 1
            logger.warning('app subscription stop refused app_id=%s: %s', order['app_id'], type(error).__name__)
    if failed:
        raise StopIncomplete
    recheck_at = order['due_at'] + RECHECK_AFTER
    if now < recheck_at:
        stops_db.retry_later(order, recheck_at, None)
        return 'recheck'
    stops_db.finish(order, 'stopped', now)
    return 'stopped'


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
