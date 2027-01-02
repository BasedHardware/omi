"""The trial decline push that the Stripe webhook skipped at night, sent at 10:00 local.

The webhook (routers/payment.py) sends "Your card was declined" when a first charge after a free
trial fails, unless it is 22:00 to 08:00 in the owner's stored time zone. Then it leaves a
pending marker: uid, invoice id, the Stripe event time and the webhook's mode
(database/trial_decline_deferred_push.py). Nothing else re-triggers that push, so this pass, run
by the notifications job every 15 minutes after the silent-device pass, sends it.

``TRIAL_DECLINE_PUSH_MODE`` (utils/billing_flags.py) gates it: ``off`` reads nothing, ``dry_run``
logs ``would_send`` and claims and sends nothing, ``on`` sends. A marker the webhook wrote in
``dry_run`` is never sent: an ``on`` job logs it as ``would_send`` and removes it. A ``dry_run``
job keeps an ``on`` marker, so turning the job on later still sends it. Flip the job first.

A marker is sent in the 10:00 hour of the owner's stored time zone only while the Home row rule
for a declined first charge would still show (utils/billing_recovery.payment_issue_from_stripe).
The job has no Stripe secret and imports no Stripe code, so it checks what the webhook recorded:

- the stored plan is not a paid one (a paid plan means the owner paid or subscribed again);
- the owner's newest recorded Stripe subscription event is not older than the marker, is
  ``past_due`` (not ``unpaid``, not cancelled), has no cancel scheduled, is not known to have
  no retry left, and names the marker's invoice. Anything else, or no recorded event, drops the
  marker: without proof the issue holds, nothing is sent;
  Live Stripe subscription events carry the invoice as an id, so "no retry left" is never known
  in production. The end of retries is covered by the cancel event Stripe sends when its retry
  schedule runs out, which is longer than the 48-hour marker life on this account;
- the invoice's push is not claimed yet. The deferred push takes the webhook's own claim
  (``users:{uid}:payment_recovery_notification:{invoice}``), so the two can never both send.

A marker older than 48 hours, or whose owner has no usable time zone, is dropped unsent. At most
``MAX_SENDS_PER_DAY`` deferred pushes per UTC day. Just before FCM the dispatcher asks once more
whether the pass is inside its cutoff, on the same UTC day, and the owner's local hour is still 10.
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
from utils import payment_recovery_push as copy
from utils.billing_flags import trial_decline_push_mode
from utils.executors import db_executor, run_blocking
from utils.notification_dispatch import NotificationIntent, NotificationKind, dispatch_notification

logger = logging.getLogger(__name__)

MODE_OFF, MODE_DRY_RUN, MODE_ON = 'off', 'dry_run', 'on'

SEND_LOCAL_HOUR = 10
assert copy.QUIET_HOURS_END <= SEND_LOCAL_HOUR < copy.QUIET_HOURS_START
MAX_MARKER_AGE = timedelta(hours=48)
# About 8 quiet-hours declines a week today (19 of 84 eligible, PR #27726). The cap only binds
# when something is wrong, and holds the damage to this many pushes a day.
MAX_SENDS_PER_DAY = 200
MAX_MARKERS_PER_PASS = 500

# Runs after the silent-device pass in the job's background task, in batches of _BATCH_SIZE
# workers. The job skips this pass when the silent-device pass timed out (its workers may still
# be blocked), so the two never hold more than _BATCH_SIZE workers between them. A worker of this
# pass still blocked when the job gives up keeps its thread; it takes nothing past the cutoff.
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
        return copy.local_hour(time_zone, at)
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
    """Why the Home row for this declined first charge would no longer show; None while it would."""
    subscription = user.get('subscription')
    if isinstance(subscription, Mapping) and subscription.get('plan') in PAID_PLAN_IDS:
        return 'recovered'
    state = store.owner_state(marker.uid)
    if state is None:
        return 'state_unknown'
    if state.created < marker.created:
        return 'state_older_than_marker'
    if state.status != 'past_due':
        return 'no_longer_past_due'
    if state.cancel_scheduled:
        return 'cancel_scheduled'
    if state.retry_scheduled is False:
        return 'no_retry_scheduled'
    if state.invoice_id != marker.invoice_id:
        return 'other_invoice'
    return None


def _drop(marker: store.PendingMarker, reason: str) -> str:
    store.drop_pending(marker)
    logger.info(
        'trial_decline_deferred_push dropped reason=%s uid=%s invoice=%s', reason, marker.uid, marker.invoice_id
    )
    return reason


def _consider(marker: store.PendingMarker, now: datetime, job_dry_run: bool, clock: _PassClock) -> str:
    """Decide and act for one marker. Returns the outcome; a dropped marker is removed."""
    uid, invoice_id = marker.uid, marker.invoice_id
    user = notification_db.get_silent_device_user(uid)
    if user is None:
        return _drop(marker, 'account_gone')
    time_zone = user.get('time_zone')
    hour = _local_hour(time_zone, now)
    if hour is None:
        return _drop(marker, 'time_zone_unknown')
    if hour != SEND_LOCAL_HOUR:
        return 'not_send_hour'
    refusal = issue_refusal(marker, user)
    if refusal is None and redis_db.payment_recovery_notification_claimed(uid, invoice_id):
        refusal = 'already_sent'
    if refusal is not None:
        return _drop(marker, refusal)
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
    if job_dry_run or marker.mode != MODE_ON:
        logger.info(
            'trial_decline_deferred_push dry_run would_send uid=%s invoice=%s marker_mode=%s',
            uid,
            invoice_id,
            marker.mode,
        )
        # A dry-run marker is done. An 'on' marker seen by a dry-run job is kept for the job's own
        # switch to send later; it is logged again at each tick of the hour until then.
        if marker.mode != MODE_ON:
            store.drop_pending(marker)
        return WOULD_SEND
    day = _utc_day(at)
    if not store.reserve_daily_slot(day, MAX_SENDS_PER_DAY):
        return DAILY_CAP
    claimed = redis_db.claim_payment_recovery_notification(uid, invoice_id)
    if not claimed:
        store.drop_pending(marker)
        return 'already_sent'
    # From here the marker stays until a device takes the push; without one the claim is given back.
    at = clock.admission_time()
    if at is None or _utc_day(at) != day or _local_hour(time_zone, at) != SEND_LOCAL_HOUR:
        redis_db.release_payment_recovery_notification_claim(uid, invoice_id)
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
            title=copy.TRIAL_DECLINE_NOTIFICATION_TITLE,
            body=copy.TRIAL_DECLINE_NOTIFICATION_BODY,
            source=copy.PAYMENT_RECOVERY_NOTIFICATION_SOURCE,
            kind=NotificationKind.PAYMENT_RECOVERY,
            data=dict(copy.PAYMENT_RECOVERY_NOTIFICATION_DATA),
            before_send=still_admitted,
        )
    )
    if declined or not outcome.delivered:
        redis_db.release_payment_recovery_notification_claim(uid, invoice_id)
        return PAST_CUTOFF if declined else NOT_DELIVERED
    store.drop_pending(marker)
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
