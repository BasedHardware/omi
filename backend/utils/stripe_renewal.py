"""Short, read-only Stripe reconciliation shared by a scheduled wake and the subscription GET."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Mapping
from typing import Any

import stripe
from fastapi import HTTPException, Request
from google.api_core.exceptions import DeadlineExceeded, InternalServerError, ServiceUnavailable, TooManyRequests

from config import stripe_renewal as policy
from database import stripe_renewal as receipts
from database.firestore_read_scope import request_read_budget
from utils import cloud_tasks
from utils.billing_reads import bounded_stripe_client, read_billing_db, read_billing_stripe
from utils.observability.fallback import record_fallback
from utils.other.list_budget import ListReadBudgetExhausted

logger = logging.getLogger(__name__)
HOP = 28 * 86400
READ_SECONDS = 3


def verify_task(request: Request) -> int:
    binding = policy.binding()
    return cloud_tasks.verify_configured_cloud_tasks_oidc(
        request,
        audience=binding[1] if binding else '',
        invoker_sa=os.getenv('SYNC_TASKS_INVOKER_SA', ''),
        log_failure=False,
    )


def _schedule(uid: str, sid: str, end: int, due: int, *, relay: bool = False) -> None:
    binding = policy.binding()
    if not binding:
        raise cloud_tasks.TaskBindingError('Missing Stripe renewal task binding')
    queue, url = binding
    # Annual plans need intermediate wakes inside the Cloud Tasks scheduling horizon.
    hops = max(0, (due - int(time.time()) - 1) // HOP)
    wake = due - hops * HOP
    name = policy.digest(f'{uid}:{sid}:{end}:{due}:{wake}')
    created = cloud_tasks.enqueue_named_task(
        queue,
        url,
        f'stripe-renewal-{name}',
        dict(uid=uid, sid=sid, end=end, due=due),
        audience=url,
        schedule_at=wake,
        timeout=1,
    )
    # Clock skew can make an early relay enqueue its own name. Acknowledge
    # duplicate future hops only when they are safely beyond this delivery.
    if relay and created is False and wake <= int(time.time()) + 30:
        raise HTTPException(503, 'Renewal wake arrived early')


def _retrieve(sid: str):
    if not stripe.api_key:
        raise stripe.AuthenticationError('No Stripe key')
    client, _ = bounded_stripe_client(READ_SECONDS, stripe.api_key)
    return client.subscriptions.retrieve(sid, params={'expand': ['latest_invoice.charge']})


def _temporary(error: stripe.StripeError) -> bool:
    if isinstance(error, stripe.APIConnectionError):
        # The pinned Requests transport also wraps local configuration and TLS errors,
        # chaining the cause and setting should_retry=False for those.
        return error.http_status is None and (error.__cause__ is None or error.should_retry)
    if isinstance(error, stripe.RateLimitError):
        return error.http_status in (None, 429)
    return isinstance(error, stripe.APIError) and error.http_status in (500, 502, 503, 504)


def _probe(sid: str):
    budget = request_read_budget.get()
    if budget is not None and budget.rpc_timeout() < READ_SECONDS:
        # A short local deadline is not evidence of a Stripe outage.
        return 'deferred', None
    # Only the subscription SDK call can attest to a provider outage. Never catch executor/Redis/DB errors here.
    try:
        live = _retrieve(sid)
    except stripe.StripeError as error:
        if _temporary(error):
            return 'temporary', None
        return 'negative', None
    return 'reply', live


async def _confirm(uid: str, sid: str, period: dict[str, Any], *, verified: bool, claimed: bool = False) -> bool:
    try:
        # Advancing the row invalidates its old wake. Keep that wake retryable until the next one exists.
        if claimed:
            await read_billing_db(_schedule, uid, sid, period['end'], period['end'])
        recorded = await read_billing_db(receipts.confirm, uid, sid, period, verified=verified)
        if recorded and not claimed:
            await read_billing_db(_schedule, uid, sid, period['end'], period['end'])
        return recorded
    except Exception:
        # The legacy invoice handler acknowledges untyped errors. Keep this delivery replayable.
        raise HTTPException(503, 'Renewal receipt unavailable') from None


async def _revoke(reference: object, **kwargs: Any) -> None:
    try:
        await read_billing_db(receipts.revoke, reference, **kwargs)
    except Exception:
        # The enclosing legacy invoice handler acknowledges untyped errors.
        raise HTTPException(503, 'Renewal stop unavailable') from None


async def observe_snapshot(sid: str, snapshot: dict[str, Any]) -> None:
    if policy.binding():
        await _revoke(sid, snapshot=snapshot)


async def invoice_subscription(invoice: policy.Row, sid: str):
    """Reuse the paid-invoice handler's subscription read. Do not enroll from a historical or unexpanded charge."""
    if not policy.binding():
        return await read_billing_stripe(stripe.Subscription.retrieve, sid)
    signed = policy.paid_invoice(invoice, int(time.time()))
    uid = invoice['subscription_details']['metadata']['uid'] if signed else None
    if not signed or not isinstance(uid, str) or not await read_billing_db(receipts.enabled, uid):
        # An old invoice cannot enroll a period, but its existing live lookup may discover a cancellation.
        try:
            live = await read_billing_stripe(stripe.Subscription.retrieve, sid)
        except stripe.InvalidRequestError as error:
            if error.code == 'resource_missing':
                await _revoke(sid)
            raise
        await observe_snapshot(sid, live)
        return live
    try:
        live = await read_billing_stripe(_retrieve, sid)
    except stripe.StripeError as error:
        if _temporary(error):
            # Link negative events to this receipt while the webhook waits for live charge verification.
            # A signed invoice alone never advances the paid term.
            await _confirm(uid, sid, signed, verified=False)
        else:
            await _revoke(sid)
        raise
    verified = policy.verified_period(uid, sid, live, int(time.time()))
    if verified and verified == signed:
        await _confirm(uid, sid, verified, verified=True)
    elif not verified:
        await _revoke(sid)
    else:
        await observe_snapshot(sid, live)
    return live


async def observe_negative(event: policy.Row) -> None:
    """After signature verification, before any optional provider lookups or existing webhook effects."""
    if not policy.binding():
        return
    kind = event.get('type')
    obj = event['data']['object']
    snapshot = None
    if kind in (
        'invoice.payment_failed',
        'invoice.payment_action_required',
        'invoice.voided',
        'invoice.marked_uncollectible',
    ):
        details = policy.mapping(policy.mapping(obj.get('parent')).get('subscription_details'))
        reference = obj.get('subscription') or details.get('subscription') or obj.get('id')
    elif kind in ('customer.subscription.deleted', 'customer.subscription.paused', 'customer.subscription.updated'):
        reference = obj.get('id')
        if kind == 'customer.subscription.updated':
            snapshot = obj
    elif kind == 'charge.failed':
        # The failed charge is on the next invoice, so its id cannot be in the paid receipt.
        # A customer reference is veto-only and can never locate or grant access to a user.
        reference = obj.get('customer') or obj.get('invoice') or obj.get('id')
    elif kind in ('charge.refunded', 'credit_note.created'):
        reference = obj.get('invoice') or obj.get('id')
    elif kind in ('charge.dispute.created', 'charge.dispute.funds_withdrawn', 'refund.created'):
        reference = obj.get('charge')
    else:
        return
    if isinstance(reference, Mapping):
        reference = reference.get('id')
    await _revoke(reference, snapshot=snapshot, created=event.get('created'))


async def reconcile_for_refresh(uid: str, sid: str, end: int) -> bool:
    """The optional receipt cannot veto ordinary paid-plan repair. Workers still propagate failures."""
    try:
        return await reconcile(uid, sid, end)
    except ListReadBudgetExhausted:
        raise
    except Exception as error:
        budget = request_read_budget.get()
        if budget is not None:
            budget.check()
        logger.warning('stripe_renewal outcome=refresh_unavailable error=%s', type(error).__name__)
        record_fallback(
            component='other',
            from_mode='stripe_renewal',
            to_mode='subscription_refresh',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        # Re-read effective access in case a prior allowance or concurrent payment still applies.
        return True


async def reconcile(uid: str, sid: str, end: int, *, due: int | None = None) -> bool:
    """True asks GET to recheck effective access before falling back to ordinary paid-plan repair."""
    if not policy.binding() or int(time.time()) >= end + policy.CAP:
        return False
    state = await read_billing_db(receipts.check, uid, sid, end, claim=True, due=due)
    # Closing the receipt ends only provisional access. A later payment retry
    # may have succeeded, so leave ordinary paid-period repair available to GET.
    if not state or state.get('stopped'):
        return False
    now = int(time.time())
    if now >= end + policy.CAP:
        return True
    if not state.get('claimed'):
        if due is not None and due >= state['due']:
            if now < due:
                await read_billing_db(_schedule, uid, sid, end, due, relay=True)
            else:
                raise HTTPException(503, 'Renewal check in progress')
        return True

    outcome, live = await read_billing_stripe(_probe, sid)
    if outcome == 'deferred':
        if due is not None:
            raise HTTPException(503, 'Renewal check deferred')
        return True
    now = int(time.time())
    prior = state['period']
    pending = None
    unchanged = False
    if type(state.get('failed_at')) is int and isinstance(live, Mapping):
        pending = policy.pending_renewal(uid, sid, live, prior, now)
        # A recovered provider may still report the previous cycle. Compare
        # every paid field as of its last second, never as a new payment.
        unchanged = live.get('current_period_end') == end and policy.verified_period(uid, sid, live, end - 1) == prior
    if (outcome == 'temporary' or pending or unchanged) and now < end + policy.CAP:
        if not await read_billing_db(receipts.enabled, uid, retry_errors=True):
            return True
        next_due = next(end + offset for offset in policy.OFFSETS if end + offset > now)
        # Custody precedes access. An enqueue failure leaves the current wake retryable.
        try:
            await read_billing_db(_schedule, uid, sid, end, next_due)
        except (
            TimeoutError,
            ConnectionError,
            DeadlineExceeded,
            InternalServerError,
            ServiceUnavailable,
            TooManyRequests,
        ):
            # Workers must retry. A subscription GET can still read an existing
            # allowance through the live eligibility checks without advancing it.
            if due is not None or type(state.get('failed_at')) is not int:
                raise
            record_fallback(
                component='other',
                from_mode='stripe_renewal',
                to_mode='verified_period',
                reason='enqueue_failed',
                outcome='degraded',
                log=logger,
            )
            return True
        if await read_billing_db(receipts.finish, uid, sid, state, next_due=next_due, pending_invoice=pending):
            record_fallback(
                component='other',
                from_mode='stripe_renewal',
                to_mode='verified_period',
                reason='unavailable' if outcome == 'temporary' else 'other',
                outcome='degraded',
                log=logger,
            )
            if state['due'] < end + 24 * policy.HOUR <= now or state['due'] == end + 24 * policy.HOUR:
                logger.warning('stripe_renewal outcome=unconfirmed_24h')
        elif due is not None and next_due <= time.time() < end + policy.CAP:
            # The enqueued wake may have already run against the old due time.
            raise HTTPException(503, 'Renewal check crossed its next deadline')
        return True

    period = policy.verified_period(uid, sid, live, now) if isinstance(live, Mapping) else None
    if period and period['start'] == end and all(period[k] == prior[k] for k in ('customer', 'price', 'plan')):
        if await _confirm(uid, sid, period, verified=True, claimed=True):
            logger.info('stripe_renewal outcome=paid')
            return True
    if await read_billing_db(receipts.finish, uid, sid, state):
        logger.info('stripe_renewal outcome=closed')
    return True
