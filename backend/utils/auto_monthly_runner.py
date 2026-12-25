"""Runs the automatic move to monthly from Stripe's ``invoice.payment_failed`` event.

``follow_payment_failed`` is started by the Stripe webhook after a failed automatic attempt. Stripe
sends that event before it dates its next attempt (``next_payment_attempt`` appears on the invoice about
7 seconds after the charge), and neither the notice nor the move may run without that date, so an
account in ``auto_monthly`` is asked again until the date is there. ``handle_payment_failed`` is one ask.
Everything is decided again from Stripe's current objects, never from the event body:

- no active ``yearly-decline-step-down`` rule: nothing is read and nothing happens;
- the account is not in the test or is in ``control``: nothing happens (the arm is stored);
- ``auto_monthly`` and no notice planned yet: once enough attempts failed softly, plan the notice and
  send it now, or leave it for 10:00 local when it is night for the owner;
- ``auto_monthly`` and a notice accepted at least 48 hours ago: take the user's switch lock, read the
  subscription and invoice again, check the safety stop and charge monthly once
  (``utils.auto_monthly.move``), then tell the owner.

``reconcile_forever`` is a timer of the backend process, started in main.py. It finishes attempts that
are still open (a crash between the pause and the charge, an answer that never came, a resume that
failed) whatever the rule says by then: after a kill switch or the safety stop a paused yearly invoice
is still resumed, and a move that landed is still voided, stored, counted and announced. It lives here
and not in the notifications job because that job has no Stripe secret.

Rules, amounts and Stripe calls live in utils/auto_monthly.py; this module only orders them and owns
the lock, the pushes and the events.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

import stripe

import database.auto_monthly as store
import database.users as users_db
from database import notifications as notification_db
from utils import auto_monthly, auto_monthly_push as push, auto_monthly_rule, billing_recovery, monthly_switch
from utils import monthly_switch_plan
from utils import payment_recovery_push as quiet
from utils.executors import run_blocking, stripe_executor
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# Skips that end the automatic move for this invoice; the Home row stops announcing it.
_FINAL_SKIPS = frozenset({'hard_decline', 'card_changed', 'price_changed', 'preview_changed', 'attempt_budget'})
# Refusals that leave the invoice's one attempt unused: a later failed Stripe attempt asks again.
_NOT_YET = frozenset(
    {
        'no_notice',
        'already_attempted',
        'cancelled',
        'notice_too_recent',
        'too_early',
        'collection_paused',
        'retry_too_close',
    }
)
# The invoice has no next attempt yet: ask again.
UNDATED = 'retry_not_dated_yet'
# The invoice was tried again during the wait; that try has its own event.
OVERTAKEN = 'overtaken'
# Pauses between asks. Live, Dec 14-24 2026: the date came 1 to 13 seconds after the charge.
RETRY_DATE_WAITS_SECONDS = (10, 20, 30)
RECONCILE_INTERVAL_SECONDS = 300
# How long the published rule state stands without a new pass of the backend's timer.
RULE_STATE_TTL_SECONDS = 3600


@dataclass
class Wait:
    """One failed automatic attempt while Stripe dates the next one: its number and the charge that failed.

    The first undated ask takes the attempt (``seen_attempts``), so another event of the same count, such as
    the customer's own failed try, never moves the account; ``attempt`` lets this wait alone go on.
    """

    attempt: Optional[int] = None
    charge: Optional[str] = None
    last_ask: bool = False

    def overtaken(self, invoice: Mapping[str, Any]) -> bool:
        return self.attempt is not None and (self.attempt, self.charge) != _latest_try(invoice)


# The store holds an active rule for the test. No IO beyond the cached flag snapshot.
rule_active = auto_monthly_rule.active


def _invoice_subscription(invoice: Mapping[str, Any]) -> Optional[str]:
    owner = invoice.get('subscription')
    if not owner:  # newer API versions nest it
        owner = ((invoice.get('parent') or {}).get('subscription_details') or {}).get('subscription')
    return owner if isinstance(owner, str) else (owner or {}).get('id')


def _decide(uid: str, sub: Mapping[str, Any], invoice: Mapping[str, Any], now: int) -> auto_monthly.Decision:
    issue = billing_recovery.payment_issue_from_stripe(uid, sub, invoice)
    return auto_monthly.decide(uid, sub, invoice, issue, now)


def _read(subscription_id: str, invoice_id: str) -> tuple[dict, dict]:
    sub = stripe.Subscription.retrieve(subscription_id).to_dict()
    invoice = stripe.Invoice.retrieve(invoice_id, expand=['payment_intent']).to_dict()
    return sub, invoice


def _time_zone(uid: str) -> Optional[str]:
    try:
        return notification_db.get_user_time_zone(uid)
    except Exception:  # noqa: BLE001 - an unreadable zone counts as night: the push waits for 10:00
        record_fallback(
            component='webhook',
            from_mode='auto_monthly_time_zone',
            to_mode='quiet_hours',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return None


def _is_night(time_zone: Optional[str], now: int) -> bool:
    return quiet.in_quiet_hours(quiet.local_hour(time_zone, datetime.fromtimestamp(now, tz=timezone.utc)))


def _store_plan(uid: str, updated: Mapping[str, Any]) -> None:
    """Store the monthly plan and restore paid access, as the one-tap switch does. Never raises:
    the charge already happened, and ``customer.subscription.updated`` writes the same record."""
    try:
        price_id = updated['items']['data'][0]['price']['id']
        monthly_switch_plan.store(uid, price_id, users_db.get_user_subscription(uid), dict(updated))
    except Exception as error:  # noqa: BLE001
        logger.error('auto monthly plan not stored, webhook follows uid=%s error_type=%s', uid, type(error).__name__)
        record_fallback(
            component='other',
            from_mode='auto_monthly_plan_store',
            to_mode='webhook',
            reason='unavailable',
            outcome='degraded',
        )


def _after_paid(uid: str, invoice_id: str, updated: Mapping[str, Any], now: int) -> None:
    """A paid move, from the handler or from reconciliation: store the plan, then tell the owner once."""
    _store_plan(uid, updated)
    if not store.claim(uid, invoice_id, 'told', now):
        return
    record = store.record(uid, invoice_id)
    logger.info('auto monthly paid uid=%s invoice=%s', uid, invoice_id)
    attempts = record.get('seen_attempts')
    push.emit(uid, push.MOVE_PAID_EVENT, attempt=int(attempts) if attempts else None)
    time_zone = _time_zone(uid)
    if _is_night(time_zone, now):
        store.add_push(uid, invoice_id, store.AFTER, now)
    else:
        push.deliver_moved(uid, record)


def _reconcile_one(attempt: store.Started, now: int) -> str:
    token = uuid.uuid4().hex
    if not monthly_switch.try_acquire_lock(attempt.uid, token):
        return 'busy'  # a switch is running for this account; the next pass asks again
    try:
        outcome, updated = auto_monthly.reconcile(attempt, now)
    finally:
        monthly_switch.release_lock(attempt.uid, token)
    if outcome == auto_monthly.PAID and updated is not None:
        _after_paid(attempt.uid, attempt.invoice_id, updated, now)
    return outcome


def reconcile_interrupted(now: int) -> dict[str, int]:
    """Finish attempts that are still open, whatever the rule says now. Returns outcomes by name.

    Never raises: one account's failure leaves its attempt open for the next pass and does not stop the
    others. One Redis read when nothing is open.
    """
    outcomes: dict[str, int] = {}
    try:
        attempts = store.unfinished_attempts(now - auto_monthly.INTERRUPTED_AFTER_SECONDS)
    except Exception as error:  # noqa: BLE001
        logger.error('auto monthly reconcile could not list attempts error_type=%s', type(error).__name__)
        return outcomes
    for attempt in attempts:
        try:
            outcome = _reconcile_one(attempt, now)
            logger.warning('auto monthly open attempt uid=%s outcome=%s', attempt.uid, outcome)
        except Exception as error:  # noqa: BLE001
            outcome = 'error'
            logger.error('auto monthly reconcile failed uid=%s error_type=%s', attempt.uid, type(error).__name__)
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
    return outcomes


def publish_rule_state() -> None:
    """Tell the notifications job whether the rule is on: it holds the night's notices and has no flag store.

    An absent rule is published as off, like an inactive one. Never raises.
    """
    try:
        if not auto_monthly_rule.known():
            return  # the flag store was not read: an unpublished state holds the notices, "off" would drop them
        store.note_rule_state(auto_monthly_rule.active(), RULE_STATE_TTL_SECONDS)
    except Exception as error:  # noqa: BLE001 - an unpublished state holds the notices back, it sends none
        logger.error('auto monthly rule state not published error_type=%s', type(error).__name__)


def timer_pass(now: int) -> dict[str, int]:
    """One pass of the backend's timer: publish the rule state, then finish open attempts.

    Does nothing on a service without the switchable plans' prices (everything but the API service):
    such a service cannot tell a landed move from an interrupted one.
    """
    if not monthly_switch.prices_configured():
        return {}
    publish_rule_state()
    return reconcile_interrupted(now)


async def reconcile_forever(interval_seconds: int = RECONCILE_INTERVAL_SECONDS) -> None:
    """The backend's timer for ``timer_pass``. Independent of the rule and of Stripe events."""
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await run_blocking(stripe_executor, timer_pass, int(time.time()))
        except Exception as error:  # noqa: BLE001 - the timer outlives a pass that could not be scheduled
            logger.error('auto monthly reconcile pass failed error_type=%s', type(error).__name__)


def _notice(uid: str, sub: dict, invoice: dict, rule_settings: auto_monthly.Settings, now: int) -> str:
    fields, why = auto_monthly.plan_notice(uid, sub, invoice, rule_settings, now=now)
    if fields is None:
        return why
    time_zone = _time_zone(uid)
    if _is_night(time_zone, now):
        store.add_push(uid, invoice['id'], store.BEFORE, now)
        publish_rule_state()  # the job sends this one only while the rule is published as on
        return 'notice_deferred'
    return push.deliver_notice(uid, invoice['id'], fields, time_zone, now)


def _notice_matured(record: Mapping[str, str], now: int) -> bool:
    """The stored record alone allows a move now: an accepted notice of 48 hours ago, nothing tried or cancelled."""
    return (
        bool(record.get('notice_at'))
        and bool(record.get('not_before'))
        and not record.get('started')
        and not record.get('cancelled')
        and now >= int(record['not_before'])
    )


def _latest_try(invoice: Mapping[str, Any]) -> tuple[int, Optional[str]]:
    """Stripe's count of its own attempts and the newest charge, which a customer's own try also changes."""
    charge = (invoice.get('payment_intent') or {}).get('latest_charge')
    return invoice.get('attempt_count') or 0, charge if isinstance(charge, str) else (charge or {}).get('id')


def _take_attempt(uid: str, invoice: Mapping[str, Any], record: Mapping[str, str]) -> bool:
    """Record this automatic attempt as seen. False when it was: Stripe counts only its own attempts, so a
    count that did not grow is the customer's own try (or a repeated event), and the move never follows that."""
    attempt, _ = _latest_try(invoice)
    if attempt <= int(record.get('seen_attempts') or 0):
        return False
    store.note(uid, invoice['id'], seen_attempts=str(attempt))
    return True


def _move(uid: str, subscription_id: str, invoice_id: str, now: int, wait: Wait) -> str:
    # The safety stop reads up to 200 invoices from Stripe. It is about every account, not this one, so it
    # runs before the user's lock is taken: the lock is held only for this account's own reads and its charge.
    if _notice_matured(store.record(uid, invoice_id), now) and auto_monthly.safety_refusal(now):
        return 'stopped'
    token = uuid.uuid4().hex
    if not monthly_switch.try_acquire_lock(uid, token):
        return 'busy'
    try:
        # Everything is decided again on what Stripe holds now, under the lock.
        sub, invoice = _read(subscription_id, invoice_id)
        decision = _decide(uid, sub, invoice, now)
        if decision.arm != auto_monthly.AUTO_MONTHLY or decision.settings is None:
            return decision.reason if decision.arm is None else decision.arm
        if wait.overtaken(invoice):
            return OVERTAKEN
        record = store.record(uid, invoice_id)
        if wait.attempt is None and not _take_attempt(uid, invoice, record):
            return 'not_an_automatic_attempt'
        early = auto_monthly.move_refusal(invoice, record, decision.settings, record.get('payment_method'), now=now)
        if early in _NOT_YET:
            return early  # an account without an accepted notice was counted when the notice failed
        outcome = auto_monthly.move(uid, sub, invoice, record, decision.settings, lock_token=token, now=now)
    finally:
        monthly_switch.release_lock(uid, token)
    if outcome.status == auto_monthly.PAID:
        _after_paid(uid, invoice_id, outcome.subscription or {}, now)
        return auto_monthly.PAID
    if outcome.status == auto_monthly.DECLINED:
        logger.info('auto monthly declined uid=%s invoice=%s class=%s', uid, invoice_id, outcome.reason)
        push.emit(uid, push.MOVE_DECLINED_EVENT, decline_class=outcome.reason)
        return auto_monthly.DECLINED
    if outcome.status == auto_monthly.UNCONFIRMED:
        # Not a skip and not yet an outcome: the attempt stays open and reconciliation settles it.
        logger.error('auto monthly unconfirmed uid=%s invoice=%s reason=%s', uid, invoice_id, outcome.reason)
        return f'{outcome.status}:{outcome.reason}'
    if outcome.status == auto_monthly.SKIPPED and outcome.reason in _FINAL_SKIPS:
        store.note(uid, invoice_id, cancelled=outcome.reason)
    logger.info('auto monthly %s uid=%s invoice=%s reason=%s', outcome.status, uid, invoice_id, outcome.reason)
    push.emit(uid, push.MOVE_SKIPPED_EVENT, reason=outcome.reason or outcome.status)
    return f'{outcome.status}:{outcome.reason}'


def _undated(invoice: Mapping[str, Any]) -> bool:
    """Stripe still collects this invoice but has not said when it tries next.

    After its last attempt Stripe closes collection instead, and a paused invoice has no date to wait for.
    """
    return (
        invoice.get('status') == 'open'
        and invoice.get('auto_advance') is not False
        and not invoice.get('next_payment_attempt')
    )


def _hold(uid: str, invoice: Mapping[str, Any], wait: Wait) -> Optional[str]:
    """Why this ask must not decide yet, or None. The first undated ask takes the attempt for ``wait``."""
    if wait.overtaken(invoice):
        return OVERTAKEN
    if wait.last_ask or not _undated(invoice):
        return None
    if wait.attempt is None:
        record = store.record(uid, invoice['id'])
        if record and not _take_attempt(uid, invoice, record):
            return 'not_an_automatic_attempt'
        wait.attempt, wait.charge = _latest_try(invoice)
    return UNDATED


async def follow_payment_failed(event_invoice: Mapping[str, Any]) -> str:
    """Handle one failed automatic attempt, waiting for Stripe to date its next one.

    No thread is held between asks. The last ask decides on whatever Stripe holds by then.
    """
    wait, outcome = Wait(), UNDATED
    for seconds in (*RETRY_DATE_WAITS_SECONDS, None):
        wait.last_ask = seconds is None
        outcome = await run_blocking(stripe_executor, handle_payment_failed, event_invoice, wait=wait)
        if seconds is None or outcome != UNDATED:
            break
        await asyncio.sleep(seconds)
    logger.info('auto monthly failed attempt outcome=%s', outcome)
    return outcome


def handle_payment_failed(
    event_invoice: Mapping[str, Any], now: Optional[int] = None, *, wait: Optional[Wait] = None
) -> str:
    """One ask about a failed automatic attempt. Returns what was done, for the log and the tests.

    With ``wait``, an ``auto_monthly`` invoice whose next attempt Stripe has not dated yet returns
    ``UNDATED`` before any notice or charge. Never raises: the webhook has already been answered, and each
    later failed attempt asks again.
    """
    wait = wait or Wait(last_ask=True)
    now = int(now if now is not None else time.time())
    try:
        reconcile_interrupted(now)
        if not rule_active():
            return 'no_rule'
        invoice_id = event_invoice.get('id')
        subscription_id = _invoice_subscription(event_invoice)
        if (
            not isinstance(invoice_id, str)
            or not subscription_id
            or event_invoice.get('billing_reason') != 'subscription_cycle'
        ):
            return 'not_a_renewal'
        sub, invoice = _read(subscription_id, invoice_id)
        metadata = sub.get('metadata') or {}
        uid = metadata.get('uid')
        if metadata.get('app_id') or not isinstance(uid, str) or not uid:
            return 'not_a_plan'
        stored = users_db.get_user_subscription(uid)
        if stored.stripe_subscription_id != subscription_id:
            return 'not_the_stored_subscription'
        decision = _decide(uid, sub, invoice, now)
        if decision.arm != auto_monthly.AUTO_MONTHLY or decision.settings is None:
            return decision.reason if decision.arm is None else decision.arm
        held = _hold(uid, invoice, wait)
        if held:
            return held
        if not store.record(uid, invoice_id):
            return _notice(uid, sub, invoice, decision.settings, now)
        return _move(uid, subscription_id, invoice_id, now, wait)
    except Exception as error:  # noqa: BLE001 - nothing was charged unless move() recorded it
        logger.error('auto monthly handler failed error_type=%s', type(error).__name__)
        record_fallback(
            component='webhook',
            from_mode='auto_monthly',
            to_mode='skip',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return 'error'
