"""Automatic grace: after a declined charge, parked audio is transcribed on the server for two days.

Nik, 2026-12-13: "7 days trial => 2 days grace period => auto-switch to freemium", and the grace
is "only for those whose charge is declined". An account whose card charge failed (the first
charge after a trial, or a renewal) must not lose its conversations silently: Omi keeps
transcribing on the server for two days while the app asks the owner to fix the card, choose
Omi Pro or this phone. Every other free owner gets no grace; the phone transcribes.

The grace is one support-credit grant (``config.allowance_grace.GRANT_ID``),
written here at the allowance-hold controller's owner check and nowhere else.
Nothing else is new: the grant changes the owner's generation, so the same
check re-offers the parked units to admission, and admission meters the credit
like any support credit. One grace per account, and only while the plan in
effect is free and Stripe still reports the declined charge: a paid, promoted,
cancelled, never subscribed or already credited owner is never offered one.
"""

import logging
import threading
import time

from prometheus_client import Counter

from config import allowance_grace as policy
from database import allowance_grace as grace_db
from utils import support_credit
from config.support_credit import FIELD
from utils.batch_pipeline.allowance_hold import FREE_PLANS
from utils.observability.reasons import AllowanceGraceOutcome, ReasonFamily, reason_label

logger = logging.getLogger(__name__)

GRACE = Counter('omi_batch_allowance_auto_grace_total', 'Automatic grace decisions at an owner check', ['outcome'])


class Budget:
    """Parked units the grace may release per hour, kept as a debt that refills.

    Per serving instance, like the other maintenance governors: the maintenance
    lease pins one leader, and a new leader starts with no debt.
    """

    def __init__(self, per_hour: float = policy.UNITS_PER_HOUR):
        self.per_hour = per_hour
        self.debt = 0.0
        self.at: float | None = None
        self.lock = threading.Lock()

    def _refill(self, now: float) -> None:
        if self.at is not None and now > self.at:
            self.debt = max(0.0, self.debt - (now - self.at) * self.per_hour / 3600)
        self.at = now if self.at is None else max(self.at, now)

    def take(self, units: int, now: float) -> bool:
        with self.lock:
            self._refill(now)
            if units <= policy.SMALL_UNITS:
                return True
            if self.debt > 0:
                return False
            self.debt += min(units, policy.MAX_UNITS)
            return True

    def give_back(self, units: int) -> None:
        if units > policy.SMALL_UNITS:
            with self.lock:
                self.debt = max(0.0, self.debt - min(units, policy.MAX_UNITS))


def _spent(uid: str) -> tuple[int, int] | None:
    """(used, allowance) seconds when the plan in effect is free and used up this month, else None.

    The plan in effect, not the stored one: a trial that could not be charged or a
    cancelled plan past its period still stores the paid plan, and a running
    promotion is paid access.
    """
    # Like the controller's entitlement: billing imports stay at the admission boundary.
    from utils import subscription as subscription_utils

    plan = subscription_utils.users_db.get_user_valid_subscription(uid, provision=False)
    if not plan or getattr(plan.plan, 'value', plan.plan) not in FREE_PLANS:
        return None
    allowance = subscription_utils.transcription_allowance_seconds(plan.plan)
    used = support_credit.usage_seconds(subscription_utils.get_monthly_usage_for_subscription(uid))
    if allowance is None or used is None or used < allowance:
        return None
    return used, allowance


def _charge_declined(uid: str) -> bool:
    """True while Stripe says a card charge for this owner's paid plan was declined and can still be paid.

    Nik, 2026-12-13: "grace period is only for those whose charge is declined". The first charge
    after a free trial, a renewal or a scheduled plan switch (utils/billing_recovery.py decides, as
    it does for the Home row). An owner who never subscribed, or who cancelled, gets no grace: the
    phone transcribes.
    Two read-only Stripe GETs, reached only by a free owner out of minutes with parked audio and
    no credit on record.
    """
    import stripe

    from utils import billing_recovery, subscription as subscription_utils
    from utils.billing_reads import stripe_read

    stored = subscription_utils.users_db.get_user_valid_subscription(uid, provision=False)
    subscription_id = getattr(stored, 'stripe_subscription_id', None)
    if not isinstance(subscription_id, str) or not subscription_id or subscription_id.startswith('pi_'):
        return False
    snapshot = stripe_read(stripe.Subscription.retrieve, 'subscriptions', 'retrieve', subscription_id).to_dict()
    if not billing_recovery.needs_payment_issue_lookup(stored, snapshot):
        return False
    invoice_id = snapshot.get('latest_invoice')
    if not isinstance(invoice_id, str) or not invoice_id:
        return False
    invoice = stripe_read(stripe.Invoice.retrieve, 'invoices', 'retrieve', invoice_id).to_dict()
    return billing_recovery.payment_issue_from_stripe(uid, snapshot, invoice) is not None


class AutoGrace:
    def __init__(self, budget: Budget | None = None, *, clock=time.time):
        self.budget = budget or Budget()
        self.clock = clock

    def offer(self, owner: dict, now: float) -> bool:
        """Grant the grace to this hold owner when it is due. True when a grant was written.

        Never raises: the owner's entitlement check that follows must run either way.
        """
        try:
            outcome = self._offer(owner, now)
        except Exception as error:
            logger.warning('event=batch_allowance_auto_grace outcome=failed exception_type=%s', type(error).__name__)
            outcome = 'failed'
        if outcome:
            GRACE.labels(outcome=reason_label(ReasonFamily.WORK_OUTCOME, outcome, AllowanceGraceOutcome)).inc()
        return outcome == 'granted'

    def _offer(self, owner: dict, now: float) -> str | None:
        held = owner.get('held_count')
        uid = owner.get('owner_id')
        if not policy.enabled() or not uid or type(held) is not int or held <= 0 or not support_credit.enabled():
            return None
        account = grace_db.read_account(uid)
        # Any credit on record, support's or an earlier grace, ends the offer.
        if account is None or account.get(FIELD):
            return None
        spent = _spent(uid)
        if spent is None or not _charge_declined(uid):
            return None
        if not self.budget.take(held, now):
            return 'deferred'
        used, allowance = spent
        granted_at = int(self.clock())
        entry = support_credit.serialize(
            support_credit.Grant(
                action_id=policy.GRANT_ID,
                seconds=policy.SECONDS,
                granted_at=granted_at,
                expires_at=granted_at + policy.DAYS * 86400,
                baseline_seconds=used,
                allowance_seconds=allowance,
            )
        )
        try:
            written = grace_db.write_grant(uid, policy.GRANT_ID, entry)
        except Exception:
            self.budget.give_back(held)
            raise
        if not written:
            self.budget.give_back(held)
            return None
        logger.info('event=batch_allowance_auto_grace outcome=granted held_units=%s', held)
        return 'granted'
