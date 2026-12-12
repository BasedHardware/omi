"""Runs the automatic move to monthly from Stripe's ``invoice.payment_failed`` event.

One entry point, ``handle_payment_failed``, called by the Stripe webhook after a failed automatic
attempt. Everything is decided again from Stripe's current objects, never from the event body:

- no active ``yearly-decline-step-down`` rule: nothing is read and nothing happens;
- the account is not in the test or is in ``control``: nothing happens (the arm is stored);
- ``auto_monthly`` and no notice planned yet: once enough attempts failed softly, plan the notice and
  send it now, or leave it for 10:00 local when it is night for the owner;
- ``auto_monthly`` and a notice accepted at least 48 hours ago: take the user's switch lock, read the
  subscription and invoice again, check the safety stop and charge monthly once
  (``utils.auto_monthly.move``), then tell the owner.

Rules, amounts and Stripe calls live in utils/auto_monthly.py; this module only orders them and owns
the lock, the pushes and the events.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

import stripe

import database.auto_monthly as store
import database.users as users_db
from database import notifications as notification_db
from utils import auto_monthly, auto_monthly_push as push, billing_recovery, monthly_switch, omi_flags
from utils import payment_recovery_push as quiet
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# Skips that end the automatic move for this invoice; the Home row stops announcing it.
_FINAL_SKIPS = frozenset({'hard_decline', 'card_changed', 'price_changed', 'preview_changed', 'attempt_budget'})


def rule_active() -> bool:
    """The store holds an active rule for the test. No IO beyond the cached flag snapshot."""
    rule = omi_flags.snapshot().rules.get(auto_monthly.KEY)
    return rule is not None and rule.active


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


def reconcile_interrupted(now: int) -> None:
    """Finish attempts that started and never ended. Never raises; a failure is retried by a later event."""
    try:
        for attempt in store.unfinished_attempts(now - auto_monthly.INTERRUPTED_AFTER_SECONDS):
            outcome = auto_monthly.reconcile(attempt, now)
            logger.warning('auto monthly interrupted attempt uid=%s outcome=%s', attempt.uid, outcome)
    except Exception as error:  # noqa: BLE001
        logger.error('auto monthly reconcile failed error_type=%s', type(error).__name__)


def _notice(uid: str, sub: dict, invoice: dict, rule_settings: auto_monthly.Settings, now: int) -> str:
    fields, why = auto_monthly.plan_notice(uid, sub, invoice, rule_settings, now=now)
    if fields is None:
        return why
    time_zone = _time_zone(uid)
    if _is_night(time_zone, now):
        store.add_push(uid, invoice['id'], store.BEFORE, now)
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


def _move(uid: str, subscription_id: str, invoice_id: str, now: int) -> str:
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
        record = store.record(uid, invoice_id)
        # Stripe counts only its own automatic attempts. A count that did not grow means this failure
        # was the customer's own try (or a repeated event): the move never follows that.
        attempts = invoice.get('attempt_count') or 0
        if attempts <= int(record.get('seen_attempts') or 0):
            return 'not_an_automatic_attempt'
        store.note(uid, invoice_id, seen_attempts=str(attempts))
        early = auto_monthly.move_refusal(invoice, record, decision.settings, record.get('payment_method'), now=now)
        if early in ('no_notice', 'already_attempted', 'cancelled', 'notice_too_recent', 'too_early'):
            return early  # an account without an accepted notice was counted when the notice failed
        outcome = auto_monthly.move(uid, sub, invoice, record, decision.settings, now=now)
    finally:
        monthly_switch.release_lock(uid, token)
    if outcome.status == auto_monthly.PAID:
        logger.info('auto monthly paid uid=%s invoice=%s', uid, invoice_id)
        push.emit(uid, push.MOVE_PAID_EVENT, attempt=invoice.get('attempt_count'))
        time_zone = _time_zone(uid)
        if _is_night(time_zone, now):
            store.add_push(uid, invoice_id, store.AFTER, now)
        else:
            push.deliver_moved(uid, record)
        return auto_monthly.PAID
    if outcome.status == auto_monthly.DECLINED:
        logger.info('auto monthly declined uid=%s invoice=%s class=%s', uid, invoice_id, outcome.reason)
        push.emit(uid, push.MOVE_DECLINED_EVENT, decline_class=outcome.reason)
        return auto_monthly.DECLINED
    if outcome.status == auto_monthly.SKIPPED and outcome.reason in _FINAL_SKIPS:
        store.note(uid, invoice_id, cancelled=outcome.reason)
    logger.info('auto monthly %s uid=%s invoice=%s reason=%s', outcome.status, uid, invoice_id, outcome.reason)
    push.emit(uid, push.MOVE_SKIPPED_EVENT, reason=outcome.reason or outcome.status)
    return f'{outcome.status}:{outcome.reason}'


def handle_payment_failed(event_invoice: Mapping[str, Any], now: Optional[int] = None) -> str:
    """One failed automatic attempt on an invoice. Returns what was done, for the log and the tests.

    Never raises: the webhook has already been answered, and each later failed attempt asks again.
    """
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
        if stored is None or stored.stripe_subscription_id != subscription_id:
            return 'not_the_stored_subscription'
        decision = _decide(uid, sub, invoice, now)
        if decision.arm != auto_monthly.AUTO_MONTHLY or decision.settings is None:
            return decision.reason if decision.arm is None else decision.arm
        if not store.record(uid, invoice_id):
            return _notice(uid, sub, invoice, decision.settings, now)
        return _move(uid, subscription_id, invoice_id, now)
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
