"""The automatic-move pushes that the Stripe webhook skipped at night, sent at 10:00 local.

The webhook (utils/auto_monthly_runner.py) sends the advance notice and the "you are now on monthly"
push itself, unless it is 22:00 to 08:00 in the owner's stored time zone or the zone is unknown. Then
it leaves a marker (database/auto_monthly.py) and this pass, run by the notifications job after the
deferred trial decline pass, sends it in the owner's 10:00 hour. Each pass reads Redis once (one
EXISTS) and does nothing else while no marker waits; with no ``yearly-decline-step-down`` rule there
never is one.

The job has no Stripe secret and no flag store, and imports no Stripe code. Whether the rule is on
reaches it through Redis, published by the backend (utils/auto_monthly_runner.py). An advance notice is
sent only while the test is on: a notice held for the night is dropped unsent once the rule is published
inactive or the safety stop is set, and waits unsent while the backend has published nothing (it expires
like any other). It is also sent only while the stored plan is still unpaid and the owner's newest recorded Stripe
subscription state, when there is one newer than the marker, is still past_due on the same invoice
with no cancel scheduled. The 48 hours before the move count from this send. A marker older than 20
hours, or whose owner has no usable time zone, is dropped unsent: no notice, so no automatic move for
that invoice. The confirmation of a charge that already happened is sent whatever the rule says.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

import database.auto_monthly as store
import database.notifications as notification_db
import database.trial_decline_deferred_push as owner_states
from config.plan_catalog import PAID_PLAN_IDS
from utils import auto_monthly_push as push
from utils import payment_recovery_push as quiet
from utils.executors import db_executor, run_blocking

logger = logging.getLogger(__name__)

SEND_LOCAL_HOUR = 10
assert quiet.QUIET_HOURS_END <= SEND_LOCAL_HOUR < quiet.QUIET_HOURS_START
MAX_PUSH_AGE_SECONDS = 20 * 60 * 60
MAX_PUSHES_PER_PASS = 200
PASS_TIMEOUT_SECONDS = 40.0


def notice_refusal(pending: store.PendingPush, user: Mapping[str, Any]) -> Optional[str]:
    """Why the advance notice no longer applies; None while the charge is still unpaid as far as recorded."""
    subscription = user.get('subscription')
    if isinstance(subscription, Mapping) and subscription.get('plan') in PAID_PLAN_IDS:
        return 'recovered'
    state = owner_states.owner_state(pending.uid)
    if state is None or state.created < pending.created:
        return None
    if state.status != 'past_due':
        return 'no_longer_past_due'
    if state.cancel_scheduled:
        return 'cancel_scheduled'
    if state.invoice_id != pending.invoice_id:
        return 'other_invoice'
    return None


def _drop(pending: store.PendingPush, reason: str) -> str:
    store.drop_push(pending)
    if pending.kind == store.BEFORE:
        store.note(pending.uid, pending.invoice_id, notice_failed=reason)
        push.emit(pending.uid, push.MOVE_SKIPPED_EVENT, reason='no_notice')
    logger.info(
        'auto_monthly_pushes dropped reason=%s kind=%s uid=%s invoice=%s',
        reason,
        pending.kind,
        pending.uid,
        pending.invoice_id,
    )
    return reason


def consider(pending: store.PendingPush, now: datetime) -> str:
    """Decide and act for one waiting push. Returns the outcome; a sent or dropped marker is removed."""
    rule_on = store.rule_state() if pending.kind == store.BEFORE else True
    if pending.kind == store.BEFORE and (rule_on is False or store.stopped()):
        return _drop(pending, 'test_off')  # no notice after a kill switch or the safety stop
    if now.timestamp() - pending.created > MAX_PUSH_AGE_SECONDS:
        return _drop(pending, 'expired')
    if rule_on is None:
        return 'rule_unknown'  # the backend published nothing: not sent on a guess, asked again next pass
    user = notification_db.get_silent_device_user(pending.uid)
    if user is None:
        return _drop(pending, 'account_gone')
    time_zone = user.get('time_zone')
    hour = quiet.local_hour(time_zone, now)
    if hour is None:
        return _drop(pending, 'time_zone_unknown')
    if hour != SEND_LOCAL_HOUR:
        return 'not_send_hour'
    record = store.record(pending.uid, pending.invoice_id)
    if not record:
        return _drop(pending, 'record_gone')
    if pending.kind == store.BEFORE:
        refusal = 'already_sent' if record.get('notice_at') else notice_refusal(pending, user)
        if refusal is not None:
            return _drop(pending, refusal)
    # The caller that removes the marker sends; a second pass finds nothing.
    if not store.drop_push(pending):
        return 'taken'
    if pending.kind == store.BEFORE:
        return push.deliver_notice(
            pending.uid, pending.invoice_id, record, time_zone, int(now.timestamp()), deferred=True
        )
    # Sent on a later local day than the charge: name the day instead of "today".
    charged_at = record.get('started')
    charged_on = push.move_day(int(charged_at), time_zone) if charged_at else None
    if charged_on == push.move_day(int(now.timestamp()), time_zone):
        charged_on = None
    return push.deliver_moved(pending.uid, record, charged_on=charged_on)


async def run_auto_monthly_pushes(now: Optional[datetime] = None) -> Optional[Counter[str]]:
    """One pass over the waiting pushes. None when none waits."""
    if not await run_blocking(db_executor, store.pushes_exist):
        return None
    now = now if now is not None else datetime.now(timezone.utc)
    outcomes: Counter[str] = Counter()
    for pending in await run_blocking(db_executor, store.pushes, MAX_PUSHES_PER_PASS):
        try:
            outcomes[await run_blocking(db_executor, consider, pending, now)] += 1
        except Exception as error:  # noqa: BLE001 - one owner's failure never stops the pass
            logger.error('auto_monthly_pushes failed uid=%s error_type=%s', pending.uid, type(error).__name__)
            outcomes['error'] += 1
    logger.info('auto_monthly_pushes pass outcomes=%s', dict(sorted(outcomes.items())))
    return outcomes
