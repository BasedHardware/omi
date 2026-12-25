"""Stop every unpaid invoice of a plan its owner cancelled.

Stripe opens a new period with a draft invoice, charges it about an hour later and retries a declined card for days.
A cancel at the period end changes none of that, so an owner who cancelled inside that hour, or after a declined
charge, was still charged for a period they had refused.

``settle`` first switches off Stripe's own collection of every unpaid invoice, drafts included. Then, if nothing has
paid for the running period, it ends the plan now. A trial, a $0 code, a prepaid shop term and a paid period with an
older unpaid extra all stay usable to their end. So does a period whose charge wins the race or is already under way:
Stripe cannot take back a payment in ``processing`` (26 hours for an Indian card). If that payment fails, the plan ends
then. Nothing is voided: an owner can still pay an open invoice from its Stripe link, which gives them the period. An
owner who resumes the plan is charged as before: ``collect_again`` switches on what a cancel switched off, and nothing
else. A marketplace app is only no longer charged: every released app promises its access until the end of the period.

The cancel screens show ``notice`` word for word. Released apps that do not know it show the plan's stored end, so
``shown_period_end`` gives them today for a period a cancel would end today.

It runs after a cancel in the app or on the web, and on every ``customer.subscription.updated`` and
``invoice.payment_failed`` of a cancelled plan, which covers Stripe's portal, Support and the Dashboard. A failure
there answers 503, so Stripe delivers it again.

Switch: ``ops_kill_switches/unpaid_cancellation`` (``stripe_checkout.rollout``: QA accounts, 10%, 100%). Off without it.
Switching it off stops both directions: an invoice still marked ``stopped_by_cancel`` is then switched on by hand.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Mapping, Optional, cast

import stripe
from google.api_core.exceptions import GoogleAPIError

from config import prepaid_code_redeem
from database import stripe_checkout, users as users_db
from database.firestore_read_scope import request_read_budget
from utils import cancel_grace_reads
from utils import stripe as stripe_utils
from utils.billing_reads import read_billing_stripe, stripe_read
from utils.executors import db_executor, run_blocking, stripe_executor
from utils.observability.fallback import record_fallback
from utils.other.list_budget import ListReadBudget
from utils.storefront_copy import copy_for, format_long_date

logger = logging.getLogger(__name__)

SWITCH = 'unpaid_cancellation'
_BILLED = ('active', 'past_due', 'unpaid')
# Stripe charges a new period about an hour after it starts. Later, an unpaid plan is no longer `active`.
_DRAFT_SECONDS = 3 * 3600
# On an invoice whose collection a cancel switched off, so that keeping the plan switches exactly that one on again.
_STOPPED = 'stopped_by_cancel'
_CANCEL_FIELDS = ('cancel_at_period_end', 'cancel_at')
_SWITCH_SECONDS = 2.0
# For the date the plan screen can do without.
OPTIONAL_READ_SECONDS = 4.0


def enabled(uid: Optional[str], *, quick: bool = False) -> bool:
    """Raises when the switch cannot be read. A cancel waits and asks twice; ``quick`` is for wording only."""
    if quick:
        return stripe_checkout.rollout(uid or '', SWITCH) != 'legacy'
    try:
        return stripe_checkout.rollout(uid or '', SWITCH, timeout=_SWITCH_SECONDS) != 'legacy'
    except GoogleAPIError:
        return stripe_checkout.rollout(uid or '', SWITCH, timeout=_SWITCH_SECONDS) != 'legacy'


def ended(sub: Mapping[str, Any]) -> bool:
    return sub.get('status') in stripe_utils.TERMINAL_SUBSCRIPTION_STATUSES


def requested(sub: Mapping[str, Any]) -> bool:
    """The owner stopped the plan in the running period, for its end.

    An end date set earlier, or with the plan itself, is a fixed term: its last period is still owed. When its owner
    cancels it, Stripe moves ``canceled_at`` to now, also if the date stays the same."""
    if sub.get('cancel_at_period_end') is True:
        return True
    ends, asked = sub.get('cancel_at') or 0, sub.get('canceled_at') or 0
    return 0 < ends <= (sub.get('current_period_end') or 0) and asked > (sub.get('current_period_start') or 0)


def _renews(sub: Mapping[str, Any]) -> bool:
    """Nothing ends this plan: its owner resumed it, or never stopped it."""
    return not ended(sub) and sub.get('cancel_at_period_end') is not True and not sub.get('cancel_at')


def _emailed(sub: Mapping[str, Any]) -> bool:
    """Stripe emails this plan's invoices and never charges them by itself."""
    return sub.get('collection_method') == 'send_invoice'


def _invoices(subscription_id: str) -> list[Mapping[str, Any]]:
    listed = stripe_read(
        stripe.Invoice.list,
        'invoices',
        'list',
        subscription=subscription_id,
        limit=100,
        expand=['data.payment_intent'],
    )
    return cast(list[Mapping[str, Any]], listed['data'])


def _unpaid(invoice: Mapping[str, Any]) -> bool:
    return invoice.get('status') in ('draft', 'open') and (invoice.get('amount_remaining') or 0) > 0


def _bills_running_period(invoice: Mapping[str, Any], sub: Mapping[str, Any]) -> bool:
    start = sub.get('current_period_start') or 0
    for line in (invoice.get('lines') or {}).get('data') or []:
        period = line.get('period') or {}
        if line.get('type') == 'subscription' and not line.get('proration'):
            if (period.get('start') or 0) <= start < (period.get('end') or 0):
                return True
    return False


def _charge_started(invoice: Mapping[str, Any]) -> bool:
    payment = invoice.get('payment_intent')
    return isinstance(payment, Mapping) and payment.get('status') == 'processing'


def _running_period_unpaid(invoices: list[Mapping[str, Any]], sub: Mapping[str, Any]) -> Optional[str]:
    """``unpaid`` or ``charge_started`` when an invoice bills the running period and nothing, a $0 invoice included,
    has paid for any of it."""
    billing = [
        i for i in invoices if _bills_running_period(i, sub) and i.get('status') not in ('void', 'uncollectible')
    ]
    if not billing or not all(_unpaid(i) and not i.get('amount_paid') for i in billing):
        return None
    return 'charge_started' if any(_charge_started(i) for i in billing) else 'unpaid'


def _paid_elsewhere(sub: Mapping[str, Any], now: int) -> bool:
    """A shop term, prepaid year or grant outlives this unpaid invoice (Support's rules, ``utils.cancel_grace``)."""
    if prepaid_code_redeem.is_prepaid_subscription(sub) or stripe_utils.has_prepaid_year(sub, now):
        return True
    as_ended = cancel_grace_reads.with_discounts({**sub, 'status': 'canceled'})
    return cancel_grace_reads.grace_end(as_ended, now) is not None


def _owed(sub: Mapping[str, Any], invoices: list[Mapping[str, Any]]) -> Optional[str]:
    """What the owner still owes for the running period: ``unpaid``, ``charge_started`` or nothing."""
    if sub.get('status') not in _BILLED or _emailed(sub) or (sub.get('metadata') or {}).get('app_id'):
        return None
    owed = _running_period_unpaid(invoices, sub)
    return None if owed is None or _paid_elsewhere(sub, int(time.time())) else owed


def _set_collection(invoice_id: str, on: bool) -> None:
    try:
        stripe.Invoice.modify(invoice_id, auto_advance=on, metadata={_STOPPED: '' if on else 'true'})
    except stripe.InvalidRequestError:
        # Stripe refuses it for an invoice paid or closed a moment ago, which leaves nothing to collect. A started
        # charge cannot be stopped either; if it fails, Stripe's next event of the plan comes back here. A resumed
        # plan has no such event, so there the refusal is an error and Stripe delivers the event again.
        invoice = stripe.Invoice.retrieve(invoice_id, expand=['payment_intent'])
        if _unpaid(invoice) and (on or not _charge_started(invoice)):
            raise


def collect_again(subscription_id: str) -> None:
    """The owner keeps the plan: Stripe collects what a cancel had stopped. Safe to repeat. Stripe errors propagate."""
    stopped = [i for i in _invoices(subscription_id) if _unpaid(i) and (i.get('metadata') or {}).get(_STOPPED)]
    if not stopped or stripe_utils.schedule_ends(stripe.Subscription.retrieve(subscription_id)):
        return
    for invoice in stopped:
        _set_collection(invoice['id'], on=True)
    logger.info('unpaid_cancellation subscription=%s collected_again=%d', subscription_id, len(stopped))
    sub = stripe.Subscription.retrieve(subscription_id)
    if not _renews(sub):  # cancelled again meanwhile
        settle(sub)


def _end_now(subscription_id: str) -> Mapping[str, Any]:
    try:
        sub = stripe.Subscription.cancel(subscription_id)
    except stripe.InvalidRequestError:
        sub = stripe.Subscription.retrieve(subscription_id)  # the app's cancel and its webhook can both get here
    if not ended(sub):
        raise stripe_utils.CancellationUnconfirmed
    return sub


def settle(sub: Mapping[str, Any]) -> Mapping[str, Any]:
    """Stop collecting a cancelled plan's unpaid invoices and end it if its running period is unpaid.

    Returns the subscription as this left it. Safe to repeat. Stripe errors propagate."""
    subscription_id = sub['id']
    if _emailed(sub):
        return sub
    unpaid = [i for i in _invoices(subscription_id) if _unpaid(i)]
    if not unpaid:
        return sub
    for invoice in unpaid:
        if invoice.get('auto_advance') is not False:
            _set_collection(invoice['id'], on=False)
    # Read again: a charge already under way can land while collection is being switched off.
    sub = stripe.Subscription.retrieve(subscription_id)
    invoices = _invoices(subscription_id)
    if _renews(sub):
        collect_again(subscription_id)  # resumed meanwhile
    elif requested(sub) and _owed(sub, invoices) == 'unpaid':
        sub = _end_now(subscription_id)
    still_unpaid = {i['id'] for i in invoices if _unpaid(i)}
    logger.info(
        'unpaid_cancellation subscription=%s stopped=%d charged_meanwhile=%d ended=%s',
        subscription_id,
        len(still_unpaid),
        sum(i['id'] not in still_unpaid for i in unpaid),
        ended(sub),
    )
    return sub


def _report(to_mode: str, outcome: str, error: Exception) -> None:
    logger.error('unpaid_cancellation failed next=%s error_type=%s', to_mode, type(error).__name__)
    record_fallback(
        component='other',
        from_mode='stripe_unpaid_cancellation',
        to_mode=to_mode,
        reason='unavailable',
        outcome=outcome,
        log=logger,
    )


def _words(owed: str, period_end: Optional[int], locale: Optional[str]) -> str:
    date = format_long_date(period_end or int(time.time()), locale)
    # Some languages end a date with a full stop, right before the sentence's own.
    return copy_for(locale)['cancel'][owed].format(date=date).replace('..', '.')


def notice(uid: str, subscription_id: Optional[str], locale: Optional[str]) -> Optional[str]:
    """What a cancel does to an unpaid period, in the reader's language. None: it runs to its renewal date.

    Never raises: this is only wording, the cancel decides for itself."""
    try:
        if not subscription_id or not enabled(uid):
            return None
        sub = stripe.Subscription.retrieve(subscription_id)
        owed = _owed(sub, _invoices(subscription_id))
        return _words(owed, sub.get('current_period_end'), locale) if owed else None
    except Exception as error:  # noqa: BLE001
        _report('renewal_date_shown', 'degraded', error)
        return None


def ended_notice(locale: Optional[str]) -> str:
    return _words('unpaid', None, locale)


async def shown_period_end(uid: str, sub: Mapping[str, Any], stored_end: Optional[int]) -> Optional[int]:
    """The end date a phone shows for its plan: today while a cancel would end it today. The stored date when that
    cannot be read in time."""
    now = int(time.time())
    just_renewed = now - (sub.get('current_period_start') or 0) < _DRAFT_SECONDS
    if sub.get('status') not in _BILLED or (sub.get('status') == 'active' and not just_renewed) or requested(sub):
        return stored_end

    def ends_today() -> bool:
        return enabled(uid, quick=True) and _owed(sub, _invoices(sub['id'])) == 'unpaid'

    # A budget of its own: a slow answer must not use up the plan read's, which would fail that read, and no thread
    # waits for Stripe longer than this.
    plan_read = request_read_budget.get()
    seconds = (
        OPTIONAL_READ_SECONDS if plan_read is None else min(OPTIONAL_READ_SECONDS, plan_read.remaining_seconds - 1)
    )
    token = request_read_budget.set(ListReadBudget(deadline_monotonic=time.monotonic() + seconds))
    try:
        async with asyncio.timeout(max(0, seconds)):
            return now if await read_billing_stripe(ends_today) else stored_end
    except Exception as error:  # noqa: BLE001 - only wording
        _report('renewal_date_shown', 'degraded', error)
        return stored_end
    finally:
        request_read_budget.reset(token)


def _enabled_or_reported(uid: str) -> bool:
    """Off when the switch cannot be read: the cancel's own webhook event reads it again."""
    try:
        return enabled(uid)
    except Exception as error:  # noqa: BLE001 - Firestore must not block a cancel
        _report('webhook_retry', 'degraded', error)
        return False


def _ended_unpaid(sub: Mapping[str, Any]) -> bool:
    """An earlier cancel ended this plan in an unpaid period, but its answer never reached the owner."""
    if (sub.get('current_period_end') or 0) <= time.time():
        return False
    return _owed({**sub, 'status': 'past_due'}, _invoices(sub['id'])) == 'unpaid'


def after_cancel(uid: str, sub: Mapping[str, Any]) -> tuple[Mapping[str, Any], bool]:
    """The app's and the web's cancel, once Stripe confirmed it: the plan, and whether it ended in an unpaid period.

    Raises CancellationUnconfirmed so the owner retries."""
    if not _enabled_or_reported(uid):
        return sub, False
    try:
        if ended(sub):
            return sub, _ended_unpaid(sub)
        sub = settle(sub)
        return sub, ended(sub)
    except (stripe.StripeError, stripe_utils.CancellationUnconfirmed) as error:
        _report('webhook_retry', 'degraded', error)
        raise stripe_utils.CancellationUnconfirmed from error


def kept_stopped(uid: str, subscription_id: str, invoice_id: str) -> bool:
    """Whether the plan was cancelled during a monthly switch that did not happen: its invoice stays uncollected."""
    if not _enabled_or_reported(uid):
        return False
    sub = stripe.Subscription.retrieve(subscription_id)
    if not ended(sub) and not requested(sub):
        return False
    _set_collection(invoice_id, on=False)
    settle(sub)
    return True


def _owner(details: Mapping[str, Any], customer: Any) -> Optional[str]:
    if details.get('uid') or details.get('app_id') or not customer:
        return details.get('uid')
    return (users_db.get_user_by_stripe_customer_id(customer) or {}).get('uid')


async def after_event(event: Mapping[str, Any], billed_plan: Optional[str] = None) -> bool:
    """A Stripe event of a cancelled or resumed plan. ``billed_plan`` is the plan of an invoice event.

    True when the plan has ended, so the event's own state is out of date. Raises on any failure; the caller answers
    503 and Stripe delivers the event again."""
    found, details, resumed = event['data']['object'], {}, False
    if event['type'] == 'customer.subscription.updated':
        billed_plan, details = str(found['id']), found.get('metadata') or {}
        changed = event['data'].get('previous_attributes') or {}
        resumed = _renews(found) and any(field in changed for field in _CANCEL_FIELDS)
        if ended(found) or not (requested(found) or resumed):
            return False
    elif event['type'] == 'invoice.payment_failed' and billed_plan:
        # After a second failure the plan stays `past_due`, so Stripe sends no update of the plan itself.
        details = (found.get('subscription_details') or {}).get('metadata') or {}
    else:
        return False
    try:
        uid = await run_blocking(db_executor, _owner, details, found.get('customer'))
        if not await run_blocking(db_executor, enabled, uid):
            return False
        # The event can be late: act only on what Stripe holds now.
        live = await run_blocking(stripe_executor, stripe.Subscription.retrieve, billed_plan)
        if requested(live) and not ended(live):
            live = await run_blocking(stripe_executor, settle, live)
        elif _renews(live) and (resumed or requested(found)):
            await run_blocking(stripe_executor, collect_again, billed_plan)
        return ended(live)
    except Exception as error:
        _report('stripe_redelivery', 'degraded', error)
        raise
