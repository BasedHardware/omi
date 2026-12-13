"""Automatic grace: a free owner's parked audio is transcribed on the server for a few days.

Nik, 2026-12-12: an account that runs out of cloud minutes (a trial that could
not be charged, a cancelled plan, the free plan's month) must not lose its
conversations silently. Omi keeps transcribing on the server for a few days
while the app asks the owner to choose Omi Pro or this phone.

The grace is one support-credit grant (``config.allowance_grace.GRANT_ID``),
written here at the allowance-hold controller's owner check and nowhere else.
Nothing else is new: the grant changes the owner's generation, so the same
check re-offers the parked units to admission, and admission meters the credit
like any support credit. Only while the plan in effect is free: a paid or
promoted owner, or one support already credited, is never offered one.

A grace is not the plan: when it ends the app moves the owner to the phone. Audio
that still reaches the server after that is parked for ``REST_DAYS`` at most and
then gets the next grace, so no recording stays parked for good.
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
            GRACE.labels(outcome=outcome).inc()
        return outcome == 'granted'

    def _offer(self, owner: dict, now: float) -> str | None:
        held = owner.get('held_count')
        uid = owner.get('owner_id')
        if not policy.enabled() or not uid or type(held) is not int or held <= 0 or not support_credit.enabled():
            return None
        account = grace_db.read_account(uid)
        # A credit from support, or a grace that is running or ended less than REST_DAYS ago, ends the offer.
        ended_by = int(self.clock()) - policy.REST_DAYS * 86400
        if account is None or not grace_db.open_to_grant(account.get(FIELD), policy.GRANT_ID, ended_by):
            return None
        spent = _spent(uid)
        if spent is None:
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
            written = grace_db.write_grant(uid, policy.GRANT_ID, entry, ended_by=ended_by)
        except Exception:
            self.budget.give_back(held)
            raise
        if not written:
            self.budget.give_back(held)
            return None
        logger.info('event=batch_allowance_auto_grace outcome=granted held_units=%s', held)
        return 'granted'
