"""End the subscriptions of marketplace apps that were rejected, deleted or unpublished for good.

``run_forever`` is a timer of the backend process, started in main.py. It carries out the orders in
``database.app_subscription_stops``; one process takes each order. First the app's payment links are switched
off, so nobody buys what is no longer offered. Then a subscription ends at the period its owner already paid
for. One whose newest month is not paid, because the payment failed or the renewal has only just begun, ends
at once, even with a scheduled end: Stripe would otherwise go on and collect it.

When the app returns, only its checkout link can be reopened. Existing subscriptions stay stopped.
A new purchase requires the payer to check out again.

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
from config import prepaid_year
from database.apps import get_all_paid_app_subscription_ids, get_app_by_id_db, paid_app_receipt_owner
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
# Payment link metadata: this timer switched it off.
LINK_MARK = 'off_with_app'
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


def paid_through(subscription: Mapping[str, Any]) -> int:
    return max(subscription['current_period_end'], prepaid_year.year_end(subscription) or 0)


def end_date(subscription: Mapping[str, Any]) -> Optional[int]:
    """A scheduled end only stops billing if no charge can come first."""
    fixed = subscription.get('cancel_at')
    if fixed:
        return fixed if fixed <= paid_through(subscription) else None
    return subscription['current_period_end'] if stripe_utils.cancellation_confirmed(subscription) else None


def _billing(subscription: Mapping[str, Any]) -> bool:
    return subscription.get('status') in stripe_utils.CANCELABLE_SUBSCRIPTION_STATUSES


def billing_app_subscriptions(uid: str) -> list[tuple[str, Any]]:
    """Use receipts and search for discovery. Only the final read can authorize disclosure of a price."""
    if not stripe.api_key:
        raise stripe.AuthenticationError('Stripe is not configured')
    receipts = {sid: app for app, ids in get_all_paid_app_subscription_ids(uid).items() for sid in ids}
    found = receipts.copy()
    query = f"metadata['uid']:'{_escaped(uid)}'"
    for candidate in stripe.Subscription.search(query=query, limit=100).auto_paging_iter():
        app_id = _label(candidate, 'app_id')
        if app_id:
            found.setdefault(candidate['id'], app_id)
    rows = []
    for sid, app_id in found.items():
        try:
            current = stripe.Subscription.retrieve(sid, expand=['latest_invoice'])
        except stripe.InvalidRequestError as error:
            if _missing(error):
                continue
            raise
        owner, app = _label(current, 'uid'), _label(current, 'app_id')
        if sid in receipts:
            # Older checkouts can lack one or both labels. A conflicting label always wins.
            if owner not in (None, uid) or app not in (None, app_id):
                continue
        elif owner != uid or app != app_id:
            continue
        if _billing(current):
            rows.append((app_id, current))
    return rows


def _candidates(order: Mapping[str, Any]) -> list[str]:
    """Keep earlier work even if a provider list is temporarily incomplete."""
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
    pending = dict.fromkeys(order.get('pending') or [])
    cutoff = order.get('stop_before')
    for sid, sub in found.items():
        if not _billing(sub) or _label(sub, 'app_id') not in (None, app_id):
            continue
        if cutoff and sub.get('created', float('inf')) >= int(cutoff.timestamp()):
            continue  # a later checkout belongs to the new offer
        pending[sid] = None
    return list(pending)


class ReceiptUnconfirmed(StopIncomplete):
    """Product membership alone never authorizes a cancellation."""


class InvoiceReview(StopIncomplete):
    """The invoice needs attention before the order can settle."""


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


def _switch_links(app_id: str, app: Optional[Mapping[str, Any]], on: bool) -> tuple[int, bool]:
    """Switch off every link that sells the app; when it is back, switch its current one on again.

    Return the failure count and whether the observation window must restart."""
    failed = 0
    closed = False
    try:
        for link in _links_to_switch(app, on):
            if _label(link, 'app_id') != app_id:
                continue
            try:
                stripe.PaymentLink.modify(link['id'], active=on, metadata={LINK_MARK: '' if on else '1'})
                closed = not on
            except stripe.StripeError as error:
                closed = not on  # a lost response may still have closed the link
                failed += 1
                logger.warning('app payment link change refused app_id=%s: %s', app_id, type(error).__name__)
    except stripe.StripeError as error:
        failed += 1
        logger.warning('app payment links not read app_id=%s: %s', app_id, type(error).__name__)
    return failed, closed


def _collecting(invoice: Mapping[str, Any]) -> bool:
    return (invoice.get('payment_intent') or {}).get('status') == 'processing'


def _stop(subscription_id: str, order: Mapping[str, Any]) -> Optional[str]:
    mark = f"{int(order['requested_at'].timestamp())}:{order['reason']}"
    # Read again right before the change: a retry may have collected the month, or the person cancelled.
    subscription = stripe.Subscription.retrieve(subscription_id, expand=['latest_invoice.payment_intent'])
    app = _label(subscription, 'app_id')
    if not _billing(subscription) or app not in (None, order['app_id']):
        return None
    invoice = subscription.get('latest_invoice') or {}
    if not app:
        owner = paid_app_receipt_owner(order['app_id'], subscription_id)
        if not owner or _label(subscription, 'uid') not in (None, owner):
            if end_date(subscription) is not None and invoice.get('status') == 'paid':
                return None
            raise ReceiptUnconfirmed
    failed = subscription['status'] in _FAILED_PAYMENT_STATUSES
    # A renewal moves the period on first; its invoice is a draft for about an hour before the money is taken.
    renewing = invoice.get('status') in ('draft', 'open')
    if invoice.get('status') == 'paid' or not (failed or renewing):
        if end_date(subscription) is not None:
            return None
        request = uuid.uuid4().hex
        keep_until = prepaid_year.cancel_end(subscription, int(time.time()))
        params: dict[str, Any] = (
            {'cancel_at': keep_until, 'proration_behavior': 'none'} if keep_until else {'cancel_at_period_end': True}
        )
        ending = stripe.Subscription.modify(
            subscription_id,
            idempotency_key=f'app-stop-{request}',
            expand=['latest_invoice.payment_intent'],
            metadata={STOP_MARK: f'{mark}:{request}'},
            **params,
        )
        invoice = ending.get('latest_invoice') or {}
        end = end_date(ending)
        if not isinstance(invoice, Mapping) or end is None:
            raise StopIncomplete
        if invoice.get('status') not in ('draft', 'open'):
            if end > paid_through(subscription):
                raise InvoiceReview
            return 'stopped'
        # The renewal began during the write. Handle the new invoice in this pass.
        failed = ending['status'] in _FAILED_PAYMENT_STATUSES
    if _collecting(invoice) or (invoice.get('status') == 'open' and not failed and not invoice.get('attempted')):
        raise InvoiceReview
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


def _change(subscription_id: str, order: Mapping[str, Any]) -> Optional[str]:
    """One subscription. One that ended in the meantime needs nothing any more."""
    try:
        return _stop(subscription_id, order)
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
    reviewing = not offered and (order.get('reoffered_at') or shown_again)
    if reviewing and not order.get('pending') and not order.get('stop_before'):
        stops_db.finish(order, {'outcome': 'in_review'}, now)
        return 'in_review'
    failed, closed = (0, False) if reviewing else _switch_links(app_id, app, on=offered)
    outcome = 'in_review' if reviewing else 'offered_again' if offered else 'stopped'
    if closed:
        stops_db.try_again(order, {'first_done_at': None})
    targets = (
        _candidates(order)
        if not (offered or reviewing) or order.get('stop_before')
        else list(order.get('pending') or [])
    )
    changes: dict[str, int] = dict(order.get('changes') or {})
    checked = set(order.get('checked') or [])
    deferred = list(order.get('deferred') or [])
    queue = {sid: i for i, sid in enumerate(deferred)}
    targets = [sid for sid in targets if sid not in checked]
    targets.sort(key=lambda sid: queue.get(sid, -1))
    pending = dict.fromkeys(targets)
    unlabelled = 0
    invoice_review = False
    # Persist membership before the first provider mutation, including an approval racing this pass.
    stops_db.try_again(order, {'pending': targets})

    def record(**fields: Any) -> dict[str, Any]:
        return {
            'changes': changes,
            'unlabelled': unlabelled,
            'checked': [],
            'deferred': [sid for sid in deferred if sid in pending],
            'pending': list(pending),
            'invoice_review': invoice_review,
            **fields,
        }

    for position, sid in enumerate(targets):
        if position and out_of_time():
            progress = record(checked=sorted(checked), next_try_at=now)
            stops_db.try_again(order, progress)
            if invoice_review:
                raise InvoiceReview
            if failed:
                raise StopIncomplete
            raise OutOfTime
        if not stops_db.is_current(order):
            return _replaced(app_id)
        try:
            result = _change(sid, order)
        except (stripe.StripeError, StopIncomplete) as error:
            failed += 1
            if sid in deferred:
                deferred.remove(sid)
            deferred.append(sid)
            if isinstance(error, ReceiptUnconfirmed):
                unlabelled += 1
            if isinstance(error, InvoiceReview):
                invoice_review = True
                logger.error('app subscription invoice needs review app_id=%s subscription=%s', app_id, sid)
            logger.warning('app subscription change refused app_id=%s: %s', app_id, type(error).__name__)
            continue
        checked.add(sid)
        pending.pop(sid)
        if result:
            changes[result] = changes.get(result, 0) + 1
            logger.info('app subscription %s app_id=%s reason=%s: %s', result, app_id, reason, sid)
    if not stops_db.is_current(order):
        return _replaced(app_id)
    if failed:
        if unlabelled:
            logger.error('app subscriptions without a label go on app_id=%s count=%s', app_id, unlabelled)
        stops_db.try_again(order, record())
        if invoice_review:
            raise InvoiceReview
        raise StopIncomplete
    first_done_at = now if closed else order.get('first_done_at') or now
    if now < first_done_at + RECHECK_AFTER:
        again = {'first_done_at': first_done_at, 'next_try_at': first_done_at + RECHECK_AFTER}
        stops_db.try_again(order, record(attempts=0, last_error=None, **again))
        return 'recheck'
    stops_db.finish(order, record(outcome=outcome), now)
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
    pause = FIRST_RETRY if isinstance(error, InvoiceReview) else _retry_pause(attempts)
    again = {'next_try_at': now + pause, 'attempts': attempts + 1, 'last_error': name}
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
