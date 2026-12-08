"""The trial decline push that the Stripe webhook skipped at night, sent at 10:00 local.

The webhook (routers/payment.py) sends "Your card was declined" when a first charge after a free
trial fails, unless it is 22:00 to 08:00 in the owner's stored time zone. Then it leaves a
pending marker: uid, invoice id and the Stripe event time (database/trial_decline_deferred_push.py).
Nothing else re-triggers that push, so this pass, run by the notifications job every 15 minutes
after the silent-device pass, sends it.

``TRIAL_DECLINE_PUSH_MODE`` (utils/billing_flags.py) gates it: ``off`` reads nothing, ``dry_run``
logs ``would_send`` once per invoice and claims and sends nothing, ``on`` sends.

A marker is sent in the 10:00 hour of the owner's stored time zone when all of these hold. The job
has no Stripe secret, so none of them reads Stripe:

- the stored plan is not a paid one (a paid plan means the owner paid or subscribed again);
- the owner's newest Stripe subscription event, which the webhook records, is still ``past_due``
  or ``unpaid`` on the marker's invoice. Paid, cancelled or moved to another invoice drops the
  marker. No recorded event drops it too: without proof the issue holds, nothing is sent;
- the invoice's push is not claimed yet. The deferred push takes the webhook's own claim
  (``users:{uid}:payment_recovery_notification:{invoice}``), so the two can never both send.

A marker older than 48 hours, or whose owner has no usable time zone, is dropped unsent. At most
``MAX_SENDS_PER_DAY`` deferred pushes per UTC day. Just before FCM the dispatcher asks once more
whether the pass is inside its cutoff and the owner's local hour is still 10.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any, List, Mapping, Optional

import database.notifications as notification_db
import database.redis_db as redis_db
import database.trial_decline_deferred_push as store
from config.plan_catalog import PAID_PLAN_IDS
from utils import billing_recovery
from utils.billing_flags import trial_decline_push_mode
from utils.executors import db_executor, run_blocking
from utils.notification_dispatch import NotificationIntent, NotificationKind, dispatch_notification

logger = logging.getLogger(__name__)

MODE_OFF, MODE_DRY_RUN, MODE_ON = 'off', 'dry_run', 'on'

SEND_LOCAL_HOUR = 10
assert billing_recovery.QUIET_HOURS_END <= SEND_LOCAL_HOUR < billing_recovery.QUIET_HOURS_START
MAX_MARKER_AGE = timedelta(hours=48)
# About 8 quiet-hours declines a week today (19 of 84 eligible, PR #27726). The cap only binds
# when something is wrong, and holds the damage to this many pushes a day.
MAX_SENDS_PER_DAY = 200
MAX_MARKERS_PER_PASS = 500

# Shares the job's background task with the silent-device pass and runs after it, so the two
# never hold more than _BATCH_SIZE workers between them.
PASS_BUDGET_SECONDS = 20.0
PASS_TIMEOUT_SECONDS = PASS_BUDGET_SECONDS + 20.0
CLAIM_GRACE_SECONDS = 10.0
assert PASS_BUDGET_SECONDS + CLAIM_GRACE_SECONDS < PASS_TIMEOUT_SECONDS
_BATCH_SIZE = 8

SENT, WOULD_SEND, NOT_DELIVERED, DAILY_CAP, PAST_CUTOFF = (
    'sent',
    'would_send',
    'not_delivered',
    'daily_cap',
    'past_cutoff',
)
_SPENDS_A_PUSH = frozenset({SENT, WOULD_SEND, NOT_DELIVERED})


def mode() -> str:
    return trial_decline_push_mode()


def _utc_day(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime('%Y-%m-%d')


def _local_hour(time_zone: Any, at: datetime) -> Optional[int]:
    try:
        return billing_recovery.local_hour(time_zone, at)
    except Exception:
        return None


class _PassClock:
    """``now`` at the pass's start plus the time since, and its cutoff for taking a push."""

    def __init__(self, now: datetime, started: float) -> None:
        self._now = now
        self._started = started
        self._claim_until = started + PASS_BUDGET_SECONDS + CLAIM_GRACE_SECONDS

    def admission_time(self) -> Optional[datetime]:
        at = monotonic()
        if at >= self._claim_until:
            return None
        return self._now + timedelta(seconds=at - self._started)


def issue_refusal(marker: store.PendingMarker, user: Mapping[str, Any]) -> Optional[str]:
    """Why the declined first charge no longer holds, from stored state only; None while it holds."""
    subscription = user.get('subscription')
    if isinstance(subscription, Mapping) and subscription.get('plan') in PAID_PLAN_IDS:
        return 'recovered'
    state = store.owner_state(marker.uid)
    if state is None:
        return 'state_unknown'
    if state.status not in billing_recovery.RECOVERABLE_STATUSES:
        return 'no_longer_past_due'
    if state.invoice_id != marker.invoice_id:
        return 'other_invoice'
    return None


def _consider(marker: store.PendingMarker, now: datetime, dry_run: bool, clock: _PassClock) -> str:
    """Decide and act for one marker. Returns the outcome; a dropped marker is removed."""
    uid, invoice_id = marker.uid, marker.invoice_id
    user = notification_db.get_silent_device_user(uid)
    if user is None:
        store.drop_pending(uid, invoice_id)
        return 'account_gone'
    time_zone = user.get('time_zone')
    hour = _local_hour(time_zone, now)
    if hour is None:
        store.drop_pending(uid, invoice_id)
        logger.info('trial_decline_deferred_push dropped reason=time_zone_unknown uid=%s invoice=%s', uid, invoice_id)
        return 'time_zone_unknown'
    if hour != SEND_LOCAL_HOUR:
        return 'not_send_hour'
    refusal = issue_refusal(marker, user)
    if refusal is None and redis_db.payment_recovery_notification_claimed(uid, invoice_id):
        refusal = 'already_sent'
    if refusal is not None:
        store.drop_pending(uid, invoice_id)
        logger.info('trial_decline_deferred_push dropped reason=%s uid=%s invoice=%s', refusal, uid, invoice_id)
        return refusal
    # Admission: the reads above take time, so the hour, the marker's age and the cutoff are
    # judged again on the pass clock after them.
    at = clock.admission_time()
    if at is None:
        return PAST_CUTOFF
    if (
        _local_hour(time_zone, at) != SEND_LOCAL_HOUR
        or at.timestamp() - marker.created >= MAX_MARKER_AGE.total_seconds()
    ):
        return PAST_CUTOFF
    if dry_run:
        logger.info('trial_decline_deferred_push dry_run would_send uid=%s invoice=%s', uid, invoice_id)
        # Once per invoice: the marker goes, nothing is claimed.
        store.drop_pending(uid, invoice_id)
        return WOULD_SEND
    day = _utc_day(at)
    if not store.reserve_daily_slot(day, MAX_SENDS_PER_DAY):
        return DAILY_CAP
    claimed = redis_db.claim_payment_recovery_notification(uid, invoice_id)
    # The claim is spent either way; the marker has done its job.
    store.drop_pending(uid, invoice_id)
    if not claimed:
        return 'already_sent'
    at = clock.admission_time()
    if at is None or _utc_day(at) != day or _local_hour(time_zone, at) != SEND_LOCAL_HOUR:
        return PAST_CUTOFF
    declined: list[bool] = []

    def still_admitted() -> bool:
        last = clock.admission_time()
        admitted = last is not None and _utc_day(last) == day and _local_hour(time_zone, last) == SEND_LOCAL_HOUR
        if not admitted:
            declined.append(True)
        return admitted

    outcome = dispatch_notification(
        NotificationIntent(
            user_id=uid,
            title=billing_recovery.TRIAL_DECLINE_NOTIFICATION_TITLE,
            body=billing_recovery.TRIAL_DECLINE_NOTIFICATION_BODY,
            source=billing_recovery.PAYMENT_RECOVERY_NOTIFICATION_SOURCE,
            kind=NotificationKind.PAYMENT_RECOVERY,
            data=dict(billing_recovery.PAYMENT_RECOVERY_NOTIFICATION_DATA),
            before_send=still_admitted,
        )
    )
    if declined:
        return PAST_CUTOFF
    if not outcome.delivered:
        return NOT_DELIVERED
    logger.info('trial_decline_deferred_push sent uid=%s invoice=%s', uid, invoice_id)
    return SENT


async def run_trial_decline_deferred_push(now: Optional[datetime] = None) -> Optional[Counter[str]]:
    """One pass over the pending markers. None when the switch is off."""
    current_mode = mode()
    if current_mode == MODE_OFF:
        return None
    now = now if now is not None else datetime.now(timezone.utc)
    started = monotonic()
    deadline = started + PASS_BUDGET_SECONDS
    clock = _PassClock(now, started)
    outcomes: Counter[str] = Counter()
    expired = await run_blocking(
        db_executor, store.drop_pending_created_before, int((now - MAX_MARKER_AGE).timestamp()) + 1
    )
    if expired:
        logger.info('trial_decline_deferred_push dropped reason=expired count=%d', expired)
        outcomes['expired'] = expired
    day = _utc_day(now)
    room = MAX_SENDS_PER_DAY - await run_blocking(db_executor, store.daily_count, day)
    markers: List[store.PendingMarker] = await run_blocking(db_executor, store.pending, MAX_MARKERS_PER_PASS)
    dry_run = current_mode != MODE_ON
    start = 0
    while start < len(markers):
        if room <= 0:
            outcomes[DAILY_CAP] += len(markers) - start
            break
        if monotonic() >= deadline:
            outcomes['deferred_budget'] += len(markers) - start
            break
        batch = markers[start : start + min(_BATCH_SIZE, room)]
        start += len(batch)
        results = await asyncio.gather(
            *[run_blocking(db_executor, _consider, marker, now, dry_run, clock) for marker in batch],
            return_exceptions=True,
        )
        for marker, result in zip(batch, results):
            if isinstance(result, BaseException):
                logger.error(
                    'trial_decline_deferred_push failed uid=%s error_type=%s', marker.uid, type(result).__name__
                )
                outcomes['error'] += 1
                continue
            outcomes[result] += 1
            if result == DAILY_CAP:
                room = 0
            elif result in _SPENDS_A_PUSH:
                room -= 1
    logger.info(
        'trial_decline_deferred_push pass mode=%s markers=%d outcomes=%s',
        current_mode,
        len(markers),
        dict(sorted(outcomes.items())),
    )
    return outcomes
