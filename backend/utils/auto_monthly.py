"""A yearly charge that keeps failing moves to the plan's monthly price by itself, after notice.

Test ``yearly-decline-step-down`` (product/experiments/yearly-decline-step-down.md). Two arms, half
each: ``control`` is today's behaviour; ``auto_monthly`` adds three things for a declined yearly
charge, a renewal or the first charge after a free trial:

1. From the first decline the Home row offers the one-tap switch to monthly (utils/monthly_switch.py)
   for a declined first charge after a trial too.
2. Once Stripe's attempt ``after_attempt - 1`` (or the rule's ``notice_after_attempt``) has failed for
   a money, limit or soft bank reason, one notice: a push and the Home row say what failed, the first
   day the move can happen, the monthly amount and the two ways out (update the card to stay yearly,
   or cancel).
3. When a later Stripe attempt, number ``after_attempt`` or above, fails again at least 48 hours after
   a device accepted that notice, the server charges the plan's monthly price once and, only if that
   charge succeeds, voids the unpaid yearly invoice. The charge is the monthly switch's own: pause
   collection of the yearly invoice, ``Subscription.modify`` with ``billing_cycle_anchor='now'``,
   ``proration_behavior='none'`` and ``payment_behavior='error_if_incomplete'``, then void. A declined
   monthly charge restores collection and nothing else changes; Stripe's schedule goes on.

Enrollment is the Omi flag store rule ``KEY``: absent, inactive or 0% enrolls nobody. Its payload must
be ``{"after_attempt": N}`` with N from 2 to 11, optionally with ``"notice_after_attempt": M`` (1 to
N-1, default N-1); there is no default for N, so a rule without it enrolls nobody. The arm is a
separate hash of the uid and is stored on the account the first time an eligible declined charge is
seen (``users/{uid}.paywall_tests.yearly_decline``), so it never moves.
Eligibility runs before the arm, so both arms hold the same accounts. Out of the test, by what the
account actually did and not by another rule's rollout: a stored non-control arm of test 1
(``paywall_tests.trial_terms``), a yearly switch made under a non-control arm of test 4, or a cancel
offer taken in test 5.

The trigger is Stripe's ``invoice.payment_failed`` event: the move runs right after one of Stripe's
own failed attempts, never on a timer, so it cannot overlap a Stripe retry and the decline it reads is
the latest one. Nothing moves earlier than attempt ``after_attempt``, without an accepted notice,
after a hard decline, after the card changed, while collection of the invoice is paused, when Stripe's
next attempt is less than ``NEXT_ATTEMPT_MARGIN_SECONDS`` away (a late event), or more than once per
invoice. Stripe's attempts plus this one never exceed ``MAX_ATTEMPTS_PER_INVOICE``.

An attempt is closed only on a known outcome with collection of the yearly invoice back in place. A
charge whose answer never came, a lock lost before the charge, or a failed resume leaves it open, and
``reconcile`` finishes it later from what Stripe holds, whatever the rule says by then.

Safety stop: before a move, refunds and disputes among the paid automatic moves are counted
(``safety_refusal``, at most once an hour); above 3% with at least two, the test stops enrolling and
the rule is set inactive.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

import stripe

import database.auto_monthly as store
import database.omi_flags as flag_store
import database.users as users_db
from config.plan_catalog import PLAN_DISPLAY_NAMES, PlanType
from models.users import MonthlyMove, PaymentIssue, PaymentIssueAutoMonthly
from utils import auto_monthly_rule, monthly_switch, offer_redemption, omi_flags, yearly_switch_price_test
from utils.auto_monthly_push import NOTICE_LEAD_SECONDS, emit
from utils.observability.fallback import record_fallback
from utils.product_telemetry import AUTO_MONTHLY_ASSIGNED

logger = logging.getLogger(__name__)

KEY = auto_monthly_rule.TEST_FLAG_KEY
# Salt for the arm hash, distinct from the rollout hash (``omi_flags`` buckets on ``KEY``).
ARM_SALT = 'yearly-decline-step-down-arm'
CONTROL = 'control'
AUTO_MONTHLY = 'auto_monthly'
ARMS = (CONTROL, AUTO_MONTHLY)
# ``users/{uid}.paywall_tests.<field>``: {arm, assigned_at, invoice}.
STORED_FIELD = 'yearly_decline'
TRIAL_TERMS_FIELD = 'trial_terms'  # test 1's stored arm

MIN_AFTER_ATTEMPT, MAX_AFTER_ATTEMPT = 2, 11
# Stripe's automatic attempts plus the one automatic monthly charge, per invoice.
MAX_ATTEMPTS_PER_INVOICE = 12

# Subscription metadata: the move was made by the server, not by a tap.
AUTO_KEY = auto_monthly_rule.MOVED_KEY
# Invoice metadata: when the invoice's one automatic monthly charge was started. Written with the
# pause, so it outlives Redis; the one-tap switch refuses while it is fresh on a paused invoice.
ATTEMPT_KEY = monthly_switch.AUTO_ATTEMPT_KEY

FUNDS, LIMIT, BANK, HARD = 'funds', 'limit', 'bank', 'hard'
SOFT = frozenset({FUNDS, LIMIT, BANK})
_SOFT_DECLINE_CODES = {
    'insufficient_funds': FUNDS,
    'card_velocity_exceeded': LIMIT,
    'withdrawal_count_limit_exceeded': LIMIT,
    'do_not_honor': BANK,
    'generic_decline': BANK,
    'try_again_later': BANK,
}

PAID, DECLINED, SKIPPED, UNCONFIRMED = 'paid', 'declined', 'skipped', 'unconfirmed'
# Reconciliation's own outcomes.
INTERRUPTED, TAPPED = 'interrupted', 'superseded_by_tap'

SAFETY_MAX_SHARE = 0.03
SAFETY_MIN_INCIDENTS = 2
SAFETY_WINDOW = 200
# A count that passed is trusted this long, so each move does not read up to 200 invoices.
SAFETY_CACHE_SECONDS = 60 * 60
# An attempt still open after this long is finished by reconciliation: a crash between pause and charge,
# a charge whose answer never came, or a resume that failed.
INTERRUPTED_AFTER_SECONDS = 600
# The move runs only while Stripe's own next attempt is at least this far away. Stripe retries a day or
# more apart, so an event that arrives this close to the next attempt is a late or repeated one.
NEXT_ATTEMPT_MARGIN_SECONDS = 6 * 60 * 60


@dataclass(frozen=True)
class Settings:
    after_attempt: int
    # The failed attempt after which the notice goes out; the one before ``after_attempt`` unless set.
    notice_after: Optional[int] = None

    @property
    def notice_attempt(self) -> int:
        return self.notice_after if self.notice_after is not None else self.after_attempt - 1


@dataclass(frozen=True)
class Decision:
    """``arm`` is None when the account is not in the test; ``reason`` then says why."""

    arm: Optional[str] = None
    reason: str = 'not_enrolled'
    settings: Optional[Settings] = None


@dataclass(frozen=True)
class Outcome:
    status: str  # PAID, DECLINED, SKIPPED or UNCONFIRMED
    reason: Optional[str] = None  # skip rule, or the decline class
    amount: Optional[int] = None
    subscription: Optional[dict] = None


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _id(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else _get(value, 'id')


def _must_id(value: Any) -> str:
    """The id of a Stripe object that always has one. Raises rather than write under a missing id."""
    found = _id(value)
    if not found:
        raise ValueError('stripe object without an id')
    return found


def settings(payload: Optional[str]) -> Optional[Settings]:
    """The rule's ``after_attempt`` and optional ``notice_after_attempt``.

    None (enroll nobody) when ``after_attempt`` is missing, unreadable or out of range, or when
    ``notice_after_attempt`` is given and is not a whole number from 1 to below ``after_attempt``.
    """
    if not payload:
        return None
    try:
        value = json.loads(payload)
    except ValueError:
        return None
    after = value.get('after_attempt') if isinstance(value, dict) else None
    if type(after) is not int or not MIN_AFTER_ATTEMPT <= after <= MAX_AFTER_ATTEMPT:
        return None
    notice = value.get('notice_after_attempt')
    if notice is not None and (type(notice) is not int or not 1 <= notice < after):
        return None
    return Settings(after_attempt=after, notice_after=notice)


def arm_for(uid: str) -> str:
    """``control`` or ``auto_monthly``, half each, from a hash of the uid alone."""
    index = int(omi_flags.rollout_hash(ARM_SALT, uid) * len(ARMS))
    return ARMS[min(index, len(ARMS) - 1)]


def stored_arm(record: Optional[dict]) -> Optional[str]:
    value = (record or {}).get(STORED_FIELD) if isinstance(record, dict) else None
    arm = value.get('arm') if isinstance(value, dict) else None
    return arm if arm in ARMS else None


def other_test(sub: Any, paywall_tests: Optional[dict]) -> Optional[str]:
    """The pricing test this account already took part in beyond its control, or None.

    Test 5's rule is live for everyone, so "its rule enrolls this uid" would shut everybody out; each
    test is read from what it left on the account or the subscription instead.
    """
    trial_terms = (paywall_tests or {}).get(TRIAL_TERMS_FIELD) if isinstance(paywall_tests, dict) else None
    arm = trial_terms.get('arm') if isinstance(trial_terms, dict) else None
    if isinstance(arm, str) and arm and arm != CONTROL:
        return 'paywall-trial-yearly-only'
    metadata = _get(sub, 'metadata') or {}
    switch_arm = _get(metadata, yearly_switch_price_test.ARM_METADATA_KEY)
    if switch_arm and switch_arm != yearly_switch_price_test.CONTROL:
        return yearly_switch_price_test.TEST_FLAG_KEY
    if _get(metadata, offer_redemption.CANCEL_APPLIED):
        return 'cancel-flow-offer'
    return None


def eligibility_refusal(
    sub: Any, invoice: Any, issue: Optional[PaymentIssue], now: Optional[int] = None
) -> Optional[str]:
    """Why this declined charge is outside the test; None for a payable declined yearly charge.

    The Home row's own rule (either kind, past_due only) plus the monthly switch's: a plain USD yearly
    subscription on a consumer plan's configured yearly price, one item, charged automatically, not
    discounted, no cancel or change scheduled, with an open attempted cycle invoice.
    """
    if issue is None:
        return 'no_payment_issue'
    if issue.status != 'past_due':
        return 'status'
    return monthly_switch.refusal(sub, invoice, now)


def decide(uid: str, sub: Any, invoice: Any, issue: Optional[PaymentIssue], now: Optional[int] = None) -> Decision:
    """Whether this account is in the test and in which arm, storing the arm the first time.

    Lookups run only when the rule enrolls the uid. Errors propagate: callers that must not fail
    (the Home row) catch them and show today's row.
    """
    rule = omi_flags.resolve(KEY, uid)
    if rule is None or not rule.enabled:
        return Decision()
    rule_settings = settings(rule.payload)
    if rule_settings is None:
        record_fallback(
            component='feature_flags',
            from_mode='yearly_decline_step_down',
            to_mode='disabled',
            reason='other',
            outcome='degraded',
            log=logger,
        )
        return Decision(reason='payload_invalid')
    if store.stopped():
        return Decision(reason='stopped')
    refusal = eligibility_refusal(sub, invoice, issue, now)
    if refusal:
        return Decision(reason=refusal)
    record = users_db.get_onboarding_paywall_test_arms(uid) or {}
    if other_test(sub, record):
        return Decision(reason='other_experiment')
    arm = stored_arm(record)
    if arm is None:
        arm = arm_for(uid)
        users_db.set_paywall_test_arm(
            uid, STORED_FIELD, {'arm': arm, 'assigned_at': datetime.now(timezone.utc), 'invoice': _id(invoice)}
        )
        # Only after persistence. Concurrent first webhooks share one PostHog event UUID.
        emit(uid, AUTO_MONTHLY_ASSIGNED, arm=arm, **{'$insert_id': str(uuid.uuid5(uuid.NAMESPACE_URL, f'{KEY}:{uid}'))})
    return Decision(arm=arm, reason='eligible', settings=rule_settings)


def decline_class(code: Optional[str], decline_code: Optional[str]) -> str:
    """``funds``, ``limit`` or ``bank`` for a decline another amount may pass; everything else is ``hard``."""
    if code == 'card_declined':
        return _SOFT_DECLINE_CODES.get(decline_code or '', HARD)
    return HARD


def latest_decline(invoice: Any) -> Optional[str]:
    """The class of the invoice's latest failed attempt; None when Stripe recorded no card error.

    Needs the invoice retrieved with ``expand=['payment_intent']``.
    """
    error = _get(_get(invoice, 'payment_intent'), 'last_payment_error')
    if not error:
        return None
    return decline_class(_get(error, 'code'), _get(error, 'decline_code'))


def card_error_class(error: stripe.CardError) -> str:
    decline_code = _get(_get(error, 'error'), 'decline_code')
    if decline_code is None:
        decline_code = _get(_get(_get(error, 'json_body') or {}, 'error') or {}, 'decline_code')
    return decline_class(_get(error, 'code'), decline_code)


def default_payment_method(sub: Any) -> Optional[str]:
    """The card Stripe charges for this subscription: its own default, else the customer's."""
    own = _id(_get(sub, 'default_payment_method'))
    if own:
        return own
    customer_id = _id(_get(sub, 'customer'))
    if not customer_id:
        return None
    customer = stripe.Customer.retrieve(customer_id)
    return _id(_get(_get(customer, 'invoice_settings'), 'default_payment_method')) or _id(
        _get(customer, 'default_source')
    )


def _attempts(invoice: Any) -> int:
    count = _get(invoice, 'attempt_count')
    return count if type(count) is int else 0


def plan_notice(
    uid: str, sub: Any, invoice: Any, rule_settings: Settings, *, now: Optional[int] = None
) -> tuple[Optional[dict], str]:
    """Create the invoice's record once the notice is due. (fields, 'planned') or (None, why not).

    Due after Stripe's attempt ``notice_attempt`` failed softly, while Stripe still plans another
    attempt (the move follows one). Records what the notice promises: the plan's monthly price as
    Stripe returns it, the unpaid yearly amount and the card on file.
    """
    now = int(now if now is not None else time.time())
    attempts = _attempts(invoice)
    if attempts < rule_settings.notice_attempt:
        return None, 'too_early'
    if attempts + 1 > MAX_ATTEMPTS_PER_INVOICE:
        return None, 'attempt_budget'
    if not _get(invoice, 'next_payment_attempt'):
        return None, 'no_retry_scheduled'  # Stripe gave up: no later attempt for the move to follow
    decline = latest_decline(invoice)
    if decline not in SOFT:
        return None, 'hard_decline' if decline == HARD else 'decline_unknown'
    target = monthly_switch.target_for(monthly_switch.price_id_of(sub))
    if target is None:
        return None, 'not_offered'
    amount = monthly_switch.monthly_amount(stripe.Price.retrieve(target.price_id), target)
    if amount is None:
        return None, 'no_monthly_price'
    payment_method = default_payment_method(sub)
    if not payment_method:
        return None, 'no_payment_method'
    fields = {
        'created': str(now),
        'price_id': target.price_id,
        'monthly_amount': str(amount),
        'yearly_amount': str(int(_get(invoice, 'amount_remaining'))),
        'currency': 'usd',
        'plan': PLAN_DISPLAY_NAMES.get(PlanType(target.plan_id), 'Omi Pro'),
        'payment_method': payment_method,
        # The automatic attempts seen so far: the move follows a later one, never a customer's own try.
        'seen_attempts': str(attempts),
    }
    if not store.plan_notice(uid, _must_id(invoice), fields):
        return None, 'already_planned'
    return fields, 'planned'


def move_refusal(
    invoice: Any,
    record: Mapping[str, str],
    rule_settings: Settings,
    payment_method: Optional[str],
    *,
    now: int,
) -> Optional[str]:
    """Why the automatic charge must not run now; None when every timing and notice rule holds."""
    if not record or not record.get('notice_at') or not record.get('not_before'):
        return 'no_notice'
    if record.get('cancelled'):
        return 'cancelled'
    if record.get('started') or _get(_get(invoice, 'metadata') or {}, ATTEMPT_KEY):
        return 'already_attempted'
    if now < int(record['not_before']) or now - int(record['notice_at']) < NOTICE_LEAD_SECONDS:
        return 'notice_too_recent'
    attempts = _attempts(invoice)
    if attempts < rule_settings.after_attempt:
        return 'too_early'
    if attempts + 1 > MAX_ATTEMPTS_PER_INVOICE:
        return 'attempt_budget'
    if _get(invoice, 'auto_advance') is False:
        return 'collection_paused'  # a one-tap switch in flight, or Stripe stopped collecting
    next_attempt = _get(invoice, 'next_payment_attempt')
    if not next_attempt or int(next_attempt) - now < NEXT_ATTEMPT_MARGIN_SECONDS:
        return 'retry_too_close'
    decline = latest_decline(invoice)
    if decline not in SOFT:
        return 'hard_decline' if decline == HARD else 'decline_unknown'
    if not payment_method or payment_method != record.get('payment_method'):
        return 'card_changed'
    return None


def _switched(sub: Any, invoice_id: str, monthly_price_id: Optional[str] = None) -> bool:
    """Stripe holds this subscription active on a monthly price in place of ``invoice_id``.

    ``monthly_price_id`` is the price the attempt recorded before it charged. With it the answer does not
    depend on this service's own price settings, which only the API service carries.
    """
    price_id = monthly_switch.price_id_of(sub)
    return (
        _get(_get(sub, 'metadata') or {}, monthly_switch.SUPERSEDED_INVOICE_KEY) == invoice_id
        and _get(sub, 'status') == 'active'
        and (bool(monthly_price_id and price_id == monthly_price_id) or monthly_switch.is_target_monthly(price_id))
    )


def _landed(subscription_id: str, invoice_id: str) -> Optional[dict]:
    """After an unclear failure: the subscription when Stripe is seen to have applied the move.

    None is not "it did not land": the request may still be running at Stripe, or this read failed.
    The caller leaves the attempt open and ``reconcile`` reads again later.
    """
    try:
        sub = stripe.Subscription.retrieve(subscription_id).to_dict()
    except Exception as error:  # noqa: BLE001 - unknown stays unknown
        logger.warning('auto monthly could not read the outcome error_type=%s', type(error).__name__)
        return None
    return sub if _switched(sub, invoice_id) else None


def _void(updated: dict) -> None:
    try:
        monthly_switch.void_superseded(updated)
    except Exception as error:  # noqa: BLE001 - the invoice.paid webhook retries the void
        logger.warning('auto monthly void failed, webhook retries error_type=%s', type(error).__name__)
        record_fallback(
            component='other',
            from_mode='stripe_monthly_switch_void',
            to_mode='webhook_retry',
            reason='unavailable',
            outcome='degraded',
        )


def _record_paid(uid: str, updated: Any, record: Mapping[str, str], invoice_id: str, now: int) -> None:
    store.record_moved(
        uid,
        _get(updated, 'id'),
        _id(_get(updated, 'latest_invoice')) or '',
        now,
        {
            'amount': str(record.get('monthly_amount', '')),
            'currency': str(record.get('currency', 'usd')),
            'at': str(now),
            'invoice': invoice_id,
        },
    )


def enrolled(uid: str) -> bool:
    """The store rule enrolls this uid. No IO beyond the cached flag snapshot."""
    rule = omi_flags.resolve(KEY, uid)
    return rule is not None and rule.enabled


def in_arm(uid: str, sub: Any, invoice: Any, issue: Optional[PaymentIssue]) -> bool:
    """This declined charge belongs to an account in ``auto_monthly``. Never raises: False on any failure."""
    try:
        return decide(uid, sub, invoice, issue).arm == AUTO_MONTHLY
    except Exception as error:  # noqa: BLE001 - outside the test the switch keeps today's rule
        logger.warning('auto monthly arm unavailable error_type=%s', type(error).__name__)
        return False


def monthly_move(uid: str) -> Optional[MonthlyMove]:
    """The account's automatic move of the last 30 days, for the app's one confirmation; None otherwise.

    A customer who was charged is told whatever happened to the rule since: Redis is read while the
    store holds the rule at all, active or not, at any percentage. Never raises.
    """
    try:
        if not auto_monthly_rule.exists():
            return None
        moved = store.moved(uid)
        if not moved:
            return None
        return MonthlyMove(amount=int(moved['amount']), currency=moved['currency'], moved_at=int(moved['at']))
    except Exception as error:  # noqa: BLE001 - the confirmation is optional
        logger.warning('auto monthly confirmation unavailable error_type=%s', type(error).__name__)
        return None


def move(
    uid: str,
    sub: Any,
    invoice: Any,
    record: Mapping[str, str],
    rule_settings: Settings,
    *,
    lock_token: str,
    now: Optional[int] = None,
) -> Outcome:
    """Charge the plan's monthly price once and replace the unpaid yearly invoice.

    The caller holds the user's switch lock under ``lock_token`` and has, under it, re-read ``sub`` and
    ``invoice`` (with its payment intent), found the account still eligible and in the arm, and passed
    the safety stop.

    Order of Stripe calls: read the customer's default card, read the monthly price, preview the
    change, pause the yearly invoice (stamping it as attempted), modify the subscription (the charge),
    void the yearly invoice. The pause, the charge and the resume use ``monthly_switch.bounded_stripe``;
    the lock is renewed and checked right before the charge.

    The attempt is closed only on a known outcome with collection back in place: paid, or declined and
    resumed. Left open for ``reconcile``: an answer that never came (nothing is resumed on a guess), a
    lock lost before the charge (another switch owns the invoice), and a resume that failed.
    """
    now = int(now if now is not None else time.time())
    subscription_id, invoice_id = _must_id(sub), _must_id(invoice)
    refusal = move_refusal(invoice, record, rule_settings, default_payment_method(sub), now=now)
    if refusal:
        return Outcome(SKIPPED, refusal)
    target = monthly_switch.target_for(monthly_switch.price_id_of(sub))
    if target is None or target.price_id != record.get('price_id'):
        return Outcome(SKIPPED, 'price_changed')
    amount = monthly_switch.monthly_amount(stripe.Price.retrieve(target.price_id), target)
    if amount is None or str(amount) != record.get('monthly_amount'):
        # The notice named another amount: never charge one the customer was not told.
        return Outcome(SKIPPED, 'price_changed')
    if monthly_switch.preview_amount(sub, target.price_id) != amount:
        return Outcome(SKIPPED, 'preview_changed')
    if not store.start_attempt(uid, subscription_id, invoice_id, now):
        return Outcome(SKIPPED, 'already_attempted')
    client = monthly_switch.bounded_stripe()

    def label(outcome: Outcome) -> str:
        return outcome.status if outcome.status == PAID else f'{outcome.status}:{outcome.reason}'

    def finish(outcome: Outcome) -> Outcome:
        store.finish_attempt(uid, subscription_id, invoice_id, label(outcome), int(time.time()))
        return outcome

    def leave_open(outcome: Outcome, **fields: str) -> Outcome:
        store.note(uid, invoice_id, outcome=label(outcome), **fields)
        return outcome

    def resume_then_finish(outcome: Outcome) -> Outcome:
        resumed = monthly_switch.restore_collection(
            uid,
            subscription_id,
            invoice_id,
            lambda: client.invoices.update(invoice_id, params={'auto_advance': True}),
        )
        # A resume that failed keeps the attempt open: reconciliation resumes the invoice later.
        return finish(outcome) if resumed else leave_open(outcome, restore_pending='1')

    # No Stripe retry may collect the yearly invoice while (or after) the monthly charge runs.
    try:
        paused = client.invoices.update(invoice_id, params={'auto_advance': False, 'metadata': {ATTEMPT_KEY: str(now)}})
    except Exception:
        return resume_then_finish(Outcome(SKIPPED, 'pause_failed'))  # a timed-out pause may still have landed
    if _get(paused, 'status') != 'open':
        # Paid or closed between the read and the pause: there is nothing left to replace or resume.
        return finish(Outcome(SKIPPED, 'invoice_closed'))
    if not monthly_switch.hold_lock(uid, lock_token):
        # Stripe was slow enough for the lock to pass to another switch, which owns the invoice now.
        return leave_open(Outcome(UNCONFIRMED, 'lock_lost'))
    try:
        updated = client.subscriptions.update(
            subscription_id,
            params={
                'items': [{'id': _get(monthly_switch.item_of(sub), 'id'), 'price': target.price_id}],
                'proration_behavior': 'none',
                'billing_cycle_anchor': 'now',
                'payment_behavior': 'error_if_incomplete',
                'metadata': {
                    'uid': uid,
                    'sub_type': target.plan_id,
                    monthly_switch.SUPERSEDED_INVOICE_KEY: invoice_id,
                    AUTO_KEY: '1',
                },
            },
            options={'idempotency_key': f'omi-auto-monthly-{subscription_id}-{invoice_id}'},
        ).to_dict()
        if _get(updated, 'status') != 'active' or _get(updated, 'pending_update'):
            raise monthly_switch.Incomplete(str(_get(updated, 'status')))
    except stripe.CardError as error:
        return resume_then_finish(Outcome(DECLINED, card_error_class(error)))  # declined: Stripe changed nothing
    except Exception as error:
        logger.error('auto monthly charge unconfirmed uid=%s error_type=%s', uid, type(error).__name__)
        updated = _landed(subscription_id, invoice_id)
        if updated is None:
            return leave_open(Outcome(UNCONFIRMED, 'unknown'))
    _void(updated)
    _record_paid(uid, updated, record, invoice_id, now)
    return finish(Outcome(PAID, amount=amount, subscription=updated))


def reconcile(attempt: store.Started, now: Optional[int] = None) -> tuple[str, Optional[dict]]:
    """Finish an attempt that is still open, from what Stripe holds now. The caller holds the user's lock.

    Returns the outcome and, for a paid move, the subscription.

    - Moved by this attempt: void the yearly invoice, record the paid move, ``paid``.
    - Moved by a one-tap switch meanwhile: that path owns the rest, ``superseded_by_tap``.
    - Not moved: resume collection of the yearly invoice if this attempt's pause still holds it, then
      close with the outcome the attempt already knew (a decline whose resume failed) or ``interrupted``.

    Raises, leaving the attempt open for a later call, when Stripe cannot be read or the resume fails.
    """
    now = int(now if now is not None else time.time())
    sub = stripe.Subscription.retrieve(attempt.subscription_id).to_dict()
    record = store.record(attempt.uid, attempt.invoice_id)
    if _switched(sub, attempt.invoice_id, record.get('price_id')):
        if _get(_get(sub, 'metadata') or {}, AUTO_KEY) != '1':
            store.finish_attempt(attempt.uid, attempt.subscription_id, attempt.invoice_id, TAPPED, now)
            return TAPPED, None
        _void(sub)
        _record_paid(attempt.uid, sub, record, attempt.invoice_id, int(record.get('started') or now))
        store.finish_attempt(attempt.uid, attempt.subscription_id, attempt.invoice_id, PAID, now)
        return PAID, sub
    invoice = stripe.Invoice.retrieve(attempt.invoice_id)
    ours = bool(_get(_get(invoice, 'metadata') or {}, ATTEMPT_KEY))
    if _get(invoice, 'status') == 'open' and _get(invoice, 'auto_advance') is False and ours:
        client = monthly_switch.bounded_stripe()
        if not monthly_switch.restore_collection(
            attempt.uid,
            attempt.subscription_id,
            attempt.invoice_id,
            lambda: client.invoices.update(attempt.invoice_id, params={'auto_advance': True}),
        ):
            raise RuntimeError('collection not resumed')
    known = record.get('outcome') if record.get('restore_pending') else None
    if known is None:
        record_fallback(
            component='other',
            from_mode='stripe_auto_monthly_attempt',
            to_mode='interrupted',
            reason='other',
            outcome='degraded',
        )
    outcome = known or INTERRUPTED
    store.finish_attempt(attempt.uid, attempt.subscription_id, attempt.invoice_id, outcome, now)
    return outcome, None


def safety_counts(invoice_ids: list[str]) -> tuple[int, int]:
    """(paid moves, of which refunded or disputed) among these monthly invoices."""
    incidents = 0
    for invoice_id in invoice_ids:
        charge = _get(stripe.Invoice.retrieve(invoice_id, expand=['charge']), 'charge')
        if isinstance(charge, str):
            continue
        if _get(charge, 'refunded') or int(_get(charge, 'amount_refunded') or 0) > 0 or _get(charge, 'disputed'):
            incidents += 1
    return len(invoice_ids), incidents


def safety_tripped(paid: int, incidents: int) -> bool:
    """Refunds plus disputes above 3% of paid moves, and at least two: one refund never stops the test."""
    return incidents >= SAFETY_MIN_INCIDENTS and paid > 0 and incidents / paid > SAFETY_MAX_SHARE


def _deactivate_rule(reason: str) -> None:
    """Set the store rule inactive, keeping its other fields. Raises when the store cannot be written."""
    client = flag_store.flags_client()
    _, docs = flag_store.read_all(client)
    current = docs.get(KEY)
    if current is None or current.get('active') is not True:
        return
    rule = {
        name: value for name, value in current.items() if name not in ('key', 'version', 'updated_at', 'updated_by')
    }
    flag_store.write_rule(
        client, KEY, {**rule, 'active': False}, actor='auto-monthly-safety-stop', reason=reason, expected=current
    )


def safety_refusal(now: Optional[int] = None) -> Optional[str]:
    """Stop the test when its paid moves are refunded or disputed too often; None when it may go on.

    Asked before every automatic move, over the newest ``SAFETY_WINDOW`` paid automatic moves (those
    finished by reconciliation included; one-tap switches are in neither number). A count that passed
    is trusted for ``SAFETY_CACHE_SECONDS``. Fails closed: a Stripe or Redis error propagates and the
    caller does not charge. On a trip: the stop marker (nobody is enrolled from then on), the store
    rule set inactive, and one fallback record.
    """
    now = int(now if now is not None else time.time())
    if store.stopped():
        return 'stopped'
    if store.safety_passed():
        return None
    paid, incidents = safety_counts(store.moved_charges(SAFETY_WINDOW))
    if not safety_tripped(paid, incidents):
        store.note_safety_passed(now, SAFETY_CACHE_SECONDS)
        return None
    reason = f'refunds_disputes {incidents}/{paid}'
    store.stop(reason, now)
    logger.error('auto monthly safety stop: %s of %s paid moves refunded or disputed', incidents, paid)
    record_fallback(
        component='feature_flags',
        from_mode='yearly_decline_step_down',
        to_mode='disabled',
        reason='other',
        outcome='exhausted',
        log=logger,
        failure_subtype='safety_stop',
    )
    try:
        _deactivate_rule(reason)
    except Exception as error:  # noqa: BLE001 - the stop marker already holds; the rule is switched off by hand
        logger.error('auto monthly safety stop could not write the rule error_type=%s', type(error).__name__)
    return 'stopped'


def row_state(uid: str, sub: Any, invoice: Any, issue: PaymentIssue) -> Optional[PaymentIssueAutoMonthly]:
    """What the Home row adds for this account: its arm and, once a notice was accepted, the pending move.

    Never raises: outside the test, or on any failure, the row is today's.
    """
    try:
        decision = decide(uid, sub, invoice, issue)
        if decision.arm is None:
            return None
        if decision.arm == CONTROL:
            return PaymentIssueAutoMonthly(arm=CONTROL)
        record = store.record(uid, _must_id(invoice))
        own_card = _id(_get(sub, 'default_payment_method'))
        pending = (
            bool(record.get('notice_at'))
            and bool(record.get('not_before'))
            and not record.get('started')
            and not record.get('cancelled')
            and (own_card is None or own_card == record.get('payment_method'))
        )
        if not pending:
            return PaymentIssueAutoMonthly(arm=AUTO_MONTHLY)
        return PaymentIssueAutoMonthly(
            arm=AUTO_MONTHLY,
            move_not_before=int(record['not_before']),
            monthly_amount=int(record['monthly_amount']),
            yearly_amount=int(record['yearly_amount']),
            currency=record.get('currency', 'usd'),
        )
    except Exception as error:  # noqa: BLE001 - the test is optional; the row still works
        logger.warning('auto monthly row state unavailable error_type=%s', type(error).__name__)
        record_fallback(
            component='other',
            from_mode='auto_monthly_row_state',
            to_mode='none',
            reason='unavailable',
            outcome='degraded',
        )
        return None
