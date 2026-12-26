"""End the subscriptions of marketplace apps that were rejected, deleted or unpublished for good.

``run_forever`` is a timer of the backend process, started in main.py. It carries out the orders in
``database.app_subscription_stops``; one process takes each order. First the app's payment links are switched
off, so nobody buys what is no longer offered. Then a subscription ends at the period its owner already paid
for; one with a failed payment ends at once, because Stripe would otherwise go on trying to collect. A
subscription that already has an end date is left alone.

An app that comes back takes its stops back: a subscription that has not ended yet goes on and is charged at
its normal next date, never earlier. Nobody is charged who may have said no. A subscription stays stopped when
- the stop is not ours: ours carry ``STOP_MARK``, so Support records a "no" by deleting that key in Stripe;
- the person looked for the app's billing since (the subscription list, the app's own page or a cancel
  request), or Stripe holds a reason or comment for the cancellation;
- it cannot be told whose it is, or whether they asked.
Each person gets at most one running subscription back. What has ended stays ended.

What was done and why stays in Stripe, on the subscription: ``STOP_MARK`` and ``BACK_MARK`` in the metadata, or
the cancellation comment of one that ended at once. The order holds the counts.

A pass that could not read or write everything is tried again with growing pauses and logged as an error
each time. A clean pass is repeated a day later, for a checkout that was still open.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import stripe

import database.app_subscription_stops as stops_db
from database.apps import (
    asked_about_app_subscription,
    get_all_paid_app_subscription_ids,
    get_app_by_id_db,
    record_app_subscription_ask,
)
from utils import stripe as stripe_utils
from utils.executors import run_blocking, stripe_executor
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 300
# A pass gives its Stripe thread back after this; the next one goes on where it stopped.
PASS_SECONDS = 45
# A checkout opened just before its link was switched off can be paid for 24 hours.
RECHECK_AFTER = timedelta(hours=25)
FIRST_RETRY = timedelta(minutes=5)
LONGEST_RETRY = timedelta(hours=6)
# Subscription metadata: this timer, not the person, set it to end. '<when the app went away>:<reason>'.
STOP_MARK = 'ended_with_app'
# Subscription metadata: when this timer let it go on.
BACK_MARK = 'went_on_with_app'
# Payment link metadata: this timer switched it off.
LINK_MARK = 'off_with_app'
# The marks and the records of what people asked come from different machines.
_CLOCK_MARGIN = timedelta(minutes=5)
_FAILED_PAYMENT_STATUSES = frozenset({'past_due', 'unpaid'})


class StopIncomplete(Exception):
    """Some subscriptions of the app could not be confirmed in their new state."""


class OutOfTime(Exception):
    """The pass gave its thread back with work left. Not a failure."""


def _escaped(value: str) -> str:
    return value.replace('\\', '\\\\').replace("'", "\\'")


def _missing(error: stripe.InvalidRequestError) -> bool:
    return error.code == 'resource_missing' or error.http_status == 404


def _label(subscription: Mapping[str, Any], name: str) -> Optional[str]:
    return (subscription.get('metadata') or {}).get(name)


def end_date(subscription: Mapping[str, Any]) -> Optional[int]:
    """When this subscription ends by itself, or None while it goes on."""
    if subscription.get('cancel_at'):
        return subscription['cancel_at']
    return subscription['current_period_end'] if stripe_utils.cancellation_confirmed(subscription) else None


def _billing(subscription: Mapping[str, Any]) -> bool:
    return subscription.get('status') in stripe_utils.CANCELABLE_SUBSCRIPTION_STATUSES


def _receipted(uid: str) -> dict[str, tuple[str, Any]]:
    """The subscriptions of this person's checkout receipts, which know the buyer even when Stripe's label does not."""
    found: dict[str, tuple[str, Any]] = {}
    for app_id, subscription_ids in get_all_paid_app_subscription_ids(uid).items():
        for subscription_id in subscription_ids:
            try:
                subscription = stripe.Subscription.retrieve(subscription_id)
            except stripe.InvalidRequestError as error:
                if _missing(error):
                    continue
                raise
            if _label(subscription, 'uid') in (None, uid) and _label(subscription, 'app_id') in (None, app_id):
                found[subscription_id] = app_id, subscription
    return found


def billing_app_subscriptions(uid: str) -> list[tuple[str, Any]]:
    """(app id, subscription) for everything this person pays an app for. A failed read raises.

    Showing somebody that a stop of ours ends their subscription is recorded, and before the state they see is
    read: if the app returns at the same moment, either they see that it goes on or it stays stopped."""
    if not stripe.api_key:
        raise stripe.AuthenticationError('Stripe is not configured')
    found = _receipted(uid)
    query = f"metadata['uid']:'{_escaped(uid)}'"
    for subscription in stripe.Subscription.search(query=query, limit=100).auto_paging_iter():
        app_id = _label(subscription, 'app_id')
        if app_id:
            found.setdefault(subscription['id'], (app_id, subscription))
    rows = {i: row for i, row in found.items() if _billing(row[1])}
    stopped = [i for i, (_, subscription) in rows.items() if _label(subscription, STOP_MARK)]
    for app_id in sorted({rows[i][0] for i in stopped}):
        record_app_subscription_ask(uid, app_id)
    for subscription_id in stopped:
        rows[subscription_id] = rows[subscription_id][0], stripe.Subscription.retrieve(subscription_id)
    return [row for row in rows.values() if _billing(row[1])]


def _live_subscriptions(order: Mapping[str, Any]) -> tuple[list[Any], int]:
    """The app's subscriptions that Stripe has not ended, and how many more its product has without any label.

    Any failed Stripe read raises."""
    app_id = order['app_id']
    found: dict[str, Any] = {}
    # The price list is current; search can lag but also finds a product the app no longer names.
    if order.get('product_id'):
        try:
            for price in stripe.Price.list(product=order['product_id'], limit=100).auto_paging_iter():
                for subscription in stripe.Subscription.list(price=price['id'], limit=100).auto_paging_iter():
                    found[subscription['id']] = subscription
        except stripe.InvalidRequestError as error:
            if not _missing(error):
                raise
            logger.warning('app subscription stop: Stripe does not know the product app_id=%s', app_id)
    query = f"metadata['app_id']:'{_escaped(app_id)}'"
    for subscription in stripe.Subscription.search(query=query, limit=100).auto_paging_iter():
        found.setdefault(subscription['id'], subscription)
    live = [subscription for subscription in found.values() if _billing(subscription)]
    # The label is the only proof of ownership: a product id alone never ends a subscription.
    unlabelled = sum(1 for s in live if not _label(s, 'app_id') and end_date(s) is None)
    return [s for s in live if _label(s, 'app_id') == app_id], unlabelled


def _switch_links(app_id: str, app: Optional[Mapping[str, Any]], on: bool) -> None:
    """Switch off every link that sells the app; when it is back, switch its current one on again."""
    if on:
        link_id = (app or {}).get('payment_link_id')
        links = [stripe.PaymentLink.retrieve(link_id)] if link_id else []
        links = [link for link in links if _label(link, LINK_MARK)]  # never one somebody switched off by hand
    else:
        links = list(stripe.PaymentLink.list(active=True, limit=100).auto_paging_iter())
    for link in links:
        if _label(link, 'app_id') == app_id:
            stripe.PaymentLink.modify(link['id'], active=on, metadata={LINK_MARK: '' if on else '1'})


def _collecting(invoice: Mapping[str, Any]) -> bool:
    return (invoice.get('payment_intent') or {}).get('status') == 'processing'


def _stop(subscription_id: str, order: Mapping[str, Any]) -> Optional[str]:
    mark = f"{int(order['requested_at'].timestamp())}:{order['reason']}"
    # Read again right before the change: a retry may have collected the month, or the person cancelled.
    subscription = stripe.Subscription.retrieve(subscription_id, expand=['latest_invoice.payment_intent'])
    if not _billing(subscription) or end_date(subscription) is not None:
        return None
    invoice = subscription.get('latest_invoice') or {}
    if subscription['status'] not in _FAILED_PAYMENT_STATUSES or invoice.get('status') == 'paid':
        ending = stripe.Subscription.modify(subscription_id, cancel_at_period_end=True, metadata={STOP_MARK: mark})
        if end_date(ending) is None:
            raise StopIncomplete
        return 'stopped'
    if _collecting(invoice):
        raise StopIncomplete  # the bank is still answering; the next pass knows whether the month is paid
    ended = stripe.Subscription.cancel(
        subscription_id,
        invoice_now=False,
        prorate=False,
        cancellation_details={'comment': f'{STOP_MARK}={mark}'},
        expand=['latest_invoice'],
    )
    if ended.get('status') not in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
        raise StopIncomplete
    if (ended.get('latest_invoice') or {}).get('status') == 'paid':
        logger.error('app subscription paid while it was being ended, needs a person: %s', subscription_id)
        return 'ended_now_but_paid'
    return 'ended_now'


def _to_resume(subscriptions: list[Any]) -> list[Any]:
    """Our stops that may be taken back: one per person, and none for a person who has the app's billing otherwise.

    Otherwise means one that runs already, or one they ended themselves."""
    half_done = [s for s in subscriptions if _label(s, STOP_MARK) and end_date(s) is None]
    served = {_label(s, 'uid') for s in subscriptions if not _label(s, STOP_MARK)} | {
        _label(s, 'uid') for s in half_done
    }
    chosen = []
    for subscription in sorted(subscriptions, key=lambda s: s['current_period_end'], reverse=True):
        uid = _label(subscription, 'uid')
        if _label(subscription, STOP_MARK) and end_date(subscription) is not None and uid and uid not in served:
            served.add(uid)
            chosen.append(subscription)
    return half_done + chosen


def _may_have_said_no(subscription: Mapping[str, Any], app_id: str) -> bool:
    uid, mark = _label(subscription, 'uid'), _label(subscription, STOP_MARK) or ''
    if not uid or not mark.split(':')[0].isdigit():
        return True
    details = subscription.get('cancellation_details') or {}
    if details.get('comment') or details.get('feedback'):
        return True
    since = datetime.fromtimestamp(int(mark.split(':')[0]), timezone.utc) - _CLOCK_MARGIN
    return asked_about_app_subscription(uid, app_id, since)


def _resume(subscription_id: str, order: Mapping[str, Any]) -> Optional[str]:
    """Take one stop back. The mark goes last, so a pass that dies half-way is finished by the next one."""
    subscription = stripe.Subscription.retrieve(subscription_id)
    if not _billing(subscription) or not _label(subscription, STOP_MARK):
        return None
    if end_date(subscription) is not None:
        if (
            not subscription.get('cancel_at_period_end')
            or subscription['status'] in _FAILED_PAYMENT_STATUSES
            or _may_have_said_no(subscription, order['app_id'])
        ):
            return 'left_stopped'
        subscription = stripe.Subscription.modify(subscription_id, cancel_at_period_end=False)
        if end_date(subscription) is not None:
            raise StopIncomplete
    # A cancel request that read "already ending" a moment ago was recorded before it read that.
    if _may_have_said_no(subscription, order['app_id']):
        if end_date(stripe.Subscription.modify(subscription_id, cancel_at_period_end=True)) is None:
            raise StopIncomplete
        return 'left_stopped'
    back = str(int(order['requested_at'].timestamp()))
    stripe.Subscription.modify(subscription_id, metadata={STOP_MARK: '', BACK_MARK: back})
    return 'went_on'


def _change(
    change: Callable[[str, Mapping[str, Any]], Optional[str]], subscription_id: str, order: Mapping[str, Any]
) -> Optional[str]:
    """One subscription. One that ended in the meantime needs nothing any more."""
    try:
        return change(subscription_id, order)
    except stripe.InvalidRequestError as error:
        if _missing(error):
            return None
        if stripe.Subscription.retrieve(subscription_id).get('status') in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
            return None
        raise


def carry_out(order: Mapping[str, Any], now: datetime, out_of_time: Callable[[], bool] = lambda: False) -> str:
    """One pass over one order. Returns its outcome; raises when anything is left unconfirmed."""
    app_id, reason = order['app_id'], order['reason']
    app = get_app_by_id_db(app_id) if reason != stops_db.DELETED else None
    offered = bool(app and app.get('approved') and not app.get('private'))
    shown_again = reason == stops_db.UNPUBLISHED and app and not app.get('private') and app.get('status') != 'rejected'
    if not offered and (order.get('reoffered_at') or shown_again):
        # Back, and under review for an edit. A new rejection or hiding would have replaced this order.
        stops_db.finish(order, {'outcome': 'in_review'}, now)
        return 'in_review'
    _switch_links(app_id, app, on=offered)
    subscriptions, unlabelled = _live_subscriptions(order)
    if offered:
        outcome, change, targets = 'offered_again', _resume, _to_resume(subscriptions)
    else:
        outcome, change, targets = 'stopped', _stop, [s for s in subscriptions if end_date(s) is None]
        if unlabelled:
            logger.warning('app subscriptions without a label go on app_id=%s count=%s', app_id, unlabelled)
    changes: dict[str, int] = dict(order.get('changes') or {})
    changes.pop('left_stopped', None)  # every pass meets these again
    record = {'changes': changes, 'unlabelled': unlabelled}
    failed = 0
    for position, subscription in enumerate(targets):
        if position and out_of_time():
            stops_db.try_again(order, {**record, 'next_try_at': now})
            raise OutOfTime
        if not stops_db.is_current(order):
            return 'replaced'
        try:
            result = _change(change, subscription['id'], order)
        except (stripe.StripeError, StopIncomplete) as error:
            failed += 1
            logger.warning('app subscription change refused app_id=%s: %s', app_id, type(error).__name__)
            continue
        if result:
            changes[result] = changes.get(result, 0) + 1
            logger.info('app subscription %s app_id=%s reason=%s: %s', result, app_id, reason, subscription['id'])
    if failed:
        stops_db.try_again(order, record)
        raise StopIncomplete
    if not order.get('first_done_at'):
        again = {'first_done_at': now, 'next_try_at': now + RECHECK_AFTER, 'attempts': 0, 'last_error': None}
        stops_db.try_again(order, {**record, **again})
        return 'recheck'
    stops_db.finish(order, {**record, 'outcome': outcome}, now)
    return outcome


def _retry_pause(attempts: int) -> timedelta:
    return min(FIRST_RETRY * 2 ** min(attempts, 10), LONGEST_RETRY)


def _record_failure(order: Mapping[str, Any], now: datetime, error: Exception) -> None:
    attempts = int(order.get('attempts') or 0)
    name = type(error).__name__
    logger.error(
        'app subscription stop failed app_id=%s attempts=%s error_type=%s', order['app_id'], attempts + 1, name
    )
    record_fallback(
        component='app_subscription_stop',
        from_mode='stop',
        to_mode='retry',
        reason='provider_error',
        outcome='degraded',
        log=logger,
    )
    again = {'next_try_at': now + _retry_pause(attempts), 'attempts': attempts + 1, 'last_error': name}
    stops_db.try_again(order, again)


def run_due(now: datetime) -> dict[str, int]:
    """Carry out every due order; one failing app never holds up the others."""
    counts: dict[str, int] = {}
    give_back_at = time.monotonic() + PASS_SECONDS

    def out_of_time() -> bool:
        return time.monotonic() >= give_back_at

    for order in stops_db.due_orders(now):
        if out_of_time():
            break
        try:
            if not stops_db.claim(order, now):
                continue
            if not stripe.api_key:
                raise stripe.AuthenticationError('Stripe is not configured')
            outcome = carry_out(order, now, out_of_time)
        except OutOfTime:
            outcome = 'out_of_time'
        except Exception as error:  # noqa: BLE001 - every failure is recorded on the order and tried again
            outcome = 'failed'
            try:
                _record_failure(order, now, error)
            except Exception as unrecorded:  # noqa: BLE001 - the claim runs out and the order is due again
                logger.error('app subscription stop failure not recorded: %s', type(unrecorded).__name__)
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


async def run_forever(interval_seconds: int = INTERVAL_SECONDS) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await run_blocking(stripe_executor, run_due, datetime.now(timezone.utc))
        except Exception as error:  # noqa: BLE001 - the timer outlives a pass that could not start
            logger.error('app subscription stop pass failed error_type=%s', type(error).__name__)
