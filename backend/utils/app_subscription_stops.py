"""End the subscriptions of marketplace apps that were rejected, deleted or unpublished for good.

``run_forever`` is a timer of the backend process, started in main.py. It carries out the orders in
``database.app_subscription_stops``; one process takes each order. First the app's payment links are switched
off, so nobody buys what is no longer offered. Then a subscription ends at the period its owner already paid
for. One whose newest month is not paid, because the payment failed or the renewal has only just begun, ends
at once, even with a scheduled end: Stripe would otherwise go on and collect it.

An app that comes back takes its stops back: a subscription that has not ended yet goes on and is charged at
its normal next date, never earlier. Nobody is charged who may have said no. A subscription stays stopped when
- the stop is not ours: ours carry ``STOP_MARK``, so Support records a "no" by deleting that key in Stripe;
- the person looked for the app's billing since (the subscription list, the app's own page or a cancel
  request), or Stripe holds a reason or comment for the cancellation;
- it was changed in Stripe after our stop, for example cancelled again there;
- a payment for it was refunded, also in part, or disputed;
- it cannot be told whose it is, whether they asked, or what became of the last payment.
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
import uuid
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
# Subscription metadata: this timer, not the person, set it to end.
# '<when the app went away>:<reason>:<unique stop request>'.
STOP_MARK = 'ended_with_app'
# Subscription metadata: this timer has just taken the end back and is not finished with it.
RESUME_MARK = 'going_on_with_app'
# Subscription metadata: when this timer let it go on.
BACK_MARK = 'went_on_with_app'
# Payment link metadata: this timer switched it off.
LINK_MARK = 'off_with_app'
# The marks, the records of what people asked and Stripe's own times come from different machines.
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


def _labelled_subscriptions(order: Mapping[str, Any]) -> tuple[list[Any], int]:
    """The app's subscriptions, ended ones too, and how many more go on at its product without any label.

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
    # The label is the only proof of ownership: a product id alone never ends a subscription.
    unlabelled = sum(1 for s in found.values() if _billing(s) and not _label(s, 'app_id') and end_date(s) is None)
    return [s for s in found.values() if _label(s, 'app_id') == app_id], unlabelled


def _links_to_switch(app: Optional[Mapping[str, Any]], on: bool) -> list[Any]:
    if not on:
        return list(stripe.PaymentLink.list(active=True, limit=100).auto_paging_iter())
    link_id = (app or {}).get('payment_link_id')
    if not link_id:
        return []
    try:
        link = stripe.PaymentLink.retrieve(link_id)
    except stripe.InvalidRequestError as error:
        if not _missing(error):
            raise
        logger.warning('app subscription stop: Stripe does not know the payment link')
        return []
    return [link] if _label(link, LINK_MARK) else []  # never one somebody switched off by hand


def _switch_links(app_id: str, app: Optional[Mapping[str, Any]], on: bool) -> int:
    """Switch off every link that sells the app; when it is back, switch its current one on again.

    Returns how much failed. That keeps the order open, but no payer waits for it."""
    failed = 0
    try:
        for link in _links_to_switch(app, on):
            if _label(link, 'app_id') != app_id:
                continue
            try:
                stripe.PaymentLink.modify(link['id'], active=on, metadata={LINK_MARK: '' if on else '1'})
            except stripe.StripeError as error:
                failed += 1
                logger.warning('app payment link change refused app_id=%s: %s', app_id, type(error).__name__)
    except stripe.StripeError as error:
        failed += 1
        logger.warning('app payment links not read app_id=%s: %s', app_id, type(error).__name__)
    return failed


def _collecting(invoice: Mapping[str, Any]) -> bool:
    return (invoice.get('payment_intent') or {}).get('status') == 'processing'


def _stop(subscription_id: str, order: Mapping[str, Any]) -> Optional[str]:
    mark = f"{int(order['requested_at'].timestamp())}:{order['reason']}"
    # Read again right before the change: a retry may have collected the month, or the person cancelled.
    subscription = stripe.Subscription.retrieve(subscription_id, expand=['latest_invoice.payment_intent'])
    if not _billing(subscription) or _label(subscription, 'app_id') != order['app_id']:
        return None
    invoice = subscription.get('latest_invoice') or {}
    failed = subscription['status'] in _FAILED_PAYMENT_STATUSES
    # A renewal moves the period on first; its invoice is a draft for about an hour before the money is taken.
    renewing = invoice.get('status') in ('draft', 'open')
    if invoice.get('status') == 'paid' or not (failed or renewing):
        if end_date(subscription) is not None:
            return None
        request = uuid.uuid4().hex
        ending = stripe.Subscription.modify(
            subscription_id,
            idempotency_key=f'app-stop-{request}',
            cancel_at_period_end=True,
            metadata={STOP_MARK: f'{mark}:{request}', RESUME_MARK: ''},
        )
        if end_date(ending) is None:
            raise StopIncomplete
        return 'stopped'
    if _collecting(invoice) or (invoice.get('status') == 'open' and not failed and not invoice.get('attempted')):
        raise StopIncomplete  # the bank is still answering; the next pass knows whether the month is paid
    try:
        ended = stripe.Subscription.cancel(
            subscription_id,
            invoice_now=False,
            prorate=False,
            cancellation_details={'comment': f'{STOP_MARK}={mark}'},
            expand=['latest_invoice.payment_intent'],
        )
    except (stripe.APIConnectionError, stripe.APIError):
        # It may have ended all the same, and nothing would look at its payment again.
        ended = stripe.Subscription.retrieve(subscription_id, expand=['latest_invoice.payment_intent'])
    if ended.get('status') not in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
        raise StopIncomplete
    last = ended.get('latest_invoice') or {}
    if last.get('status') == 'paid' or _collecting(last):
        logger.error('app subscription paid while it was being ended, needs a person: %s', subscription_id)
        return 'ended_now_but_paid'
    return 'ended_now'


def _back_mark(order: Mapping[str, Any]) -> str:
    return order['requested_at'].isoformat()


def _to_resume(order: Mapping[str, Any], labelled: list[Any]) -> list[Any]:
    """Our stops that may be taken back: one per person, and none for a person who has the app's billing otherwise.

    Otherwise means one that runs already, one they ended themselves, or one this return already gave them back,
    whatever became of it."""
    subscriptions = [s for s in labelled if _billing(s)]
    half_done = [s for s in subscriptions if _label(s, STOP_MARK) and end_date(s) is None]
    served = {_label(s, 'uid') for s in subscriptions if not _label(s, STOP_MARK)}
    served |= {_label(s, 'uid') for s in half_done}
    served |= {_label(s, 'uid') for s in labelled if _label(s, BACK_MARK) == _back_mark(order)}
    chosen = []
    for subscription in sorted(subscriptions, key=lambda s: s['current_period_end'], reverse=True):
        uid = _label(subscription, 'uid')
        if _label(subscription, STOP_MARK) and end_date(subscription) is not None and uid and uid not in served:
            served.add(uid)
            chosen.append(subscription)
    return half_done + chosen


def _money_went_back(subscription_id: str) -> bool:
    """Whether any payment was refunded or disputed. A last payment that cannot be read counts as yes."""
    page = stripe.Invoice.list(subscription=subscription_id, limit=100, expand=['data.charge'])
    invoices = list(page.auto_paging_iter())
    if not invoices or invoices[0].get('status') != 'paid' or not isinstance(invoices[0].get('charge'), Mapping):
        return True
    for invoice in invoices:
        if invoice.get('post_payment_credit_notes_amount'):
            return True
        charge = invoice.get('charge')
        if charge and (
            not isinstance(charge, Mapping) or charge.get('amount_refunded') != 0 or charge.get('disputed') is not False
        ):
            return True
    return False


def _our_stop(subscription: Mapping[str, Any]) -> bool:
    """Require Stripe's transition from renewing to ending, not just metadata left over from an old stop."""
    mark = _label(subscription, STOP_MARK) or ''
    canceled = subscription.get('canceled_at')
    if (
        not canceled
        or not subscription.get('cancel_at_period_end')
        or subscription['status'] in _FAILED_PAYMENT_STATUSES
    ):
        return False
    # Two changes in the same second cannot be ordered by canceled_at. Ambiguous or expired evidence stays off.
    events = stripe.Event.list(type='customer.subscription.updated', created=canceled, limit=100)
    found = False
    for event in events.auto_paging_iter():
        data = event['data']
        after = data['object']
        if after.get('id') != subscription['id']:
            continue
        if (
            found
            or (event.get('request') or {}).get('idempotency_key') != 'app-stop-' + mark.rpartition(':')[2]
            or (data.get('previous_attributes') or {}).get('cancel_at_period_end') is not False
            or after.get('cancel_at_period_end') is not True
            or after.get('canceled_at') != canceled
            or after.get('cancel_at') != subscription.get('cancel_at')
            or _label(after, STOP_MARK) != mark
        ):
            return False
        found = True
    return found


def _may_have_said_no(subscription: Mapping[str, Any], app_id: str) -> bool:
    uid, mark = _label(subscription, 'uid'), _label(subscription, STOP_MARK) or ''
    if not uid or not mark.split(':')[0].isdigit():
        return True
    details = subscription.get('cancellation_details') or {}
    if details.get('comment') or details.get('feedback'):
        return True
    since = datetime.fromtimestamp(int(mark.split(':')[0]), timezone.utc) - _CLOCK_MARGIN
    return asked_about_app_subscription(uid, app_id, since) or _money_went_back(subscription['id'])


def _resume(subscription_id: str, order: Mapping[str, Any], purchases: list[str]) -> Optional[str]:
    """One candidate per payer. A no on any of their purchases vetoes the entire return."""
    subscription = stripe.Subscription.retrieve(subscription_id)
    if (
        not _billing(subscription)
        or not _label(subscription, STOP_MARK)
        or _label(subscription, 'app_id') != order['app_id']
    ):
        return None

    def veto() -> bool:
        if not stops_db.is_current(order) or _may_have_said_no(subscription, order['app_id']):
            return True
        for other_id in purchases:
            if other_id == subscription_id:
                continue
            other = stripe.Subscription.retrieve(other_id)
            if (
                _label(other, 'uid') != _label(subscription, 'uid')
                or _label(other, 'app_id') != order['app_id']
                or not _our_stop(other)
                or _may_have_said_no(other, order['app_id'])
            ):
                return True
        return False

    if end_date(subscription) is not None:
        if not _our_stop(subscription) or veto():
            return 'left_stopped'
        # The invoice and sibling checks can take time. Check the current stop again before removing it.
        current = stripe.Subscription.retrieve(subscription_id)
        if (
            _label(current, STOP_MARK) != _label(subscription, STOP_MARK)
            or not _our_stop(current)
            or not stops_db.is_current(order)
        ):
            return 'left_stopped'
        subscription = stripe.Subscription.modify(
            subscription_id, cancel_at_period_end=False, metadata={RESUME_MARK: '1'}
        )
        if end_date(subscription) is not None:
            raise StopIncomplete
    elif not _label(subscription, RESUME_MARK):
        # Somebody let it go on in Stripe. That is their decision; from here on it is not our stop.
        stripe.Subscription.modify(subscription_id, metadata={STOP_MARK: ''})
        return None

    def restore_stop() -> None:
        ending = stripe.Subscription.modify(subscription_id, cancel_at_period_end=True, metadata={RESUME_MARK: ''})
        if end_date(ending) is None:
            raise StopIncomplete

    try:
        refused = veto()
    except Exception:
        # A failed second read is not permission to leave billing on until the next pass.
        restore_stop()
        raise
    if refused:
        restore_stop()
        return 'left_stopped'
    done = {STOP_MARK: '', RESUME_MARK: '', BACK_MARK: _back_mark(order)}
    stripe.Subscription.modify(subscription_id, metadata=done)
    return 'went_on'


def _change(
    change: Callable[[str, Mapping[str, Any]], Optional[str]], subscription_id: str, order: Mapping[str, Any]
) -> Optional[str]:
    """One subscription. One that ended in the meantime needs nothing any more."""
    try:
        return change(subscription_id, order)
    except stripe.InvalidRequestError:
        try:
            current = stripe.Subscription.retrieve(subscription_id)
        except stripe.InvalidRequestError as missing:
            if _missing(missing):
                return None
            raise
        if current.get('status') in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES:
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
    failed = _switch_links(app_id, app, on=offered)
    subscriptions, unlabelled = _labelled_subscriptions(order)
    if offered:
        outcome, targets = 'offered_again', _to_resume(order, subscriptions)
        by_payer: dict[str, list[str]] = {}
        purchases: dict[str, list[str]] = {}
        for purchase in subscriptions:
            if _billing(purchase) or _label(purchase, STOP_MARK):
                group = by_payer.setdefault(_label(purchase, 'uid') or '', [])
                group.append(purchase['id'])
                purchases[purchase['id']] = group

        def change(subscription_id: str, current_order: Mapping[str, Any]) -> Optional[str]:
            return _resume(subscription_id, current_order, purchases[subscription_id])

    else:
        outcome, change = 'stopped', _stop
        targets = [s for s in subscriptions if _billing(s)]
        if unlabelled:
            logger.warning('app subscriptions without a label go on app_id=%s count=%s', app_id, unlabelled)
    changes: dict[str, int] = dict(order.get('changes') or {})
    # Kept until everybody was looked at once, so that those who stay stopped never use up the time of the others.
    left: list[str] = list(order.get('left_stopped') or [])
    checked = set(order.get('checked') or [])
    deferred = set(order.get('deferred') or [])
    targets = [s for s in targets if s['id'] not in checked and s['id'] not in left]
    targets.sort(key=lambda s: s['id'] in deferred)

    def record(**fields: Any) -> dict[str, Any]:
        counts = {**changes, 'left_stopped': len(left)}
        return {
            'changes': {k: n for k, n in counts.items() if n},
            'unlabelled': unlabelled,
            'checked': [],
            'deferred': [],
            **fields,
        }

    for position, subscription in enumerate(targets):
        if position and out_of_time():
            progress = record(left_stopped=left, checked=sorted(checked), deferred=sorted(deferred), next_try_at=now)
            stops_db.try_again(order, progress)
            if failed:
                raise StopIncomplete
            raise OutOfTime
        if not stops_db.is_current(order):
            return _replaced(app_id)
        try:
            result = _change(change, subscription['id'], order)
        except (stripe.StripeError, StopIncomplete) as error:
            failed += 1
            deferred.add(subscription['id'])
            logger.warning('app subscription change refused app_id=%s: %s', app_id, type(error).__name__)
            continue
        checked.add(subscription['id'])
        if result == 'left_stopped':
            left.append(subscription['id'])
        elif result:
            changes[result] = changes.get(result, 0) + 1
        if result:
            logger.info('app subscription %s app_id=%s reason=%s: %s', result, app_id, reason, subscription['id'])
    if targets and not stops_db.is_current(order):
        return _replaced(app_id)
    if failed:
        stops_db.try_again(order, record(left_stopped=left))
        raise StopIncomplete
    first_done_at = order.get('first_done_at') or now
    if now < first_done_at + RECHECK_AFTER:
        again = {'first_done_at': first_done_at, 'next_try_at': first_done_at + RECHECK_AFTER}
        stops_db.try_again(order, record(left_stopped=[], attempts=0, last_error=None, **again))
        return 'recheck'
    stops_db.finish(order, record(left_stopped=[], outcome=outcome), now)
    return outcome


def _replaced(app_id: str) -> str:
    """A newer decision took over. A stop of ours may have landed after its pass had already looked."""
    stops_db.look_again(app_id)
    return 'replaced'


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
