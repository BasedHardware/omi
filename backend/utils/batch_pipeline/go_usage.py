"""Publish the speech seconds Go transcribed for ordinary sync uploads to the Firestore usage ledger.

Go keeps one monotonic receipt per owner and month (``/internal/batch/session-usage``). This
debits the difference from a per-month cursor, in one transaction with the hourly and monthly
usage it feeds, so the fair-use limits, the usage screen and the free-minutes check see Go's
work exactly once however often, and however concurrently, it runs. Audio Python already
debits (journals, cap holds, Records) and BYOK are never in Go's number.
"""

import calendar
from datetime import datetime, timezone
import logging
import math
import re
import time

from google.cloud import firestore

from config.policy import kill_switch
from database import batch_pipeline_backfill_usage as backfill_usage, llm_usage, monthly_usage_totals
from database._client import get_data_plane_firestore_client
from utils.batch_pipeline import go_session

logger = logging.getLogger(__name__)
CURSOR = 'go_usage_cursor'
_PERIOD = re.compile(r'\d{4}-(0[1-9]|1[0-2])')


def _stamp(period: str, now: datetime) -> datetime:
    """Now for the current month; the last hour of an earlier one, so a late settle stays in its month."""
    if period == now.strftime('%Y-%m'):
        return now
    year, month = int(period[:4]), int(period[5:])
    return datetime(year, month, calendar.monthrange(year, month)[1], 23, tzinfo=timezone.utc)


def publish_owner(uid: str, *, now: datetime | None = None, client=None, usage=None) -> int:
    """Debit what Go settled since the last publish. Returns the whole seconds debited."""
    if not kill_switch('BATCH_GO_USAGE_PUBLISH_ENABLED', log=False):
        return 0
    periods = (usage or go_session.usage)(uid)
    if not periods:
        return 0
    client = client or get_data_plane_firestore_client()
    now = now or datetime.now(timezone.utc)
    owner = client.collection('users').document(uid)
    debited = 0
    plan = None
    plan_read = False
    for period, raw in sorted(periods.items()):
        if not _PERIOD.fullmatch(period) or type(raw) not in (int, float) or not math.isfinite(raw) or raw < 0:
            continue
        cumulative = int(raw)
        cursor_ref = owner.collection(CURSOR).document(period)
        prior = (cursor_ref.get().to_dict() or {}).get('seconds', 0)
        if type(prior) is not int:
            prior = 0
        if cumulative == prior:
            continue
        if cumulative > prior and not plan_read:
            plan, plan_read = llm_usage.resolve_usage_plan_id(uid, firestore_client=client), True
        stamp = _stamp(period, now)

        def debit(tx, ref=cursor_ref, cumulative=cumulative, stamp=stamp):
            seen = ref.get(transaction=tx).to_dict() or {}
            done = seen.get('seconds', 0)
            done = done if type(done) is int else 0
            if cumulative <= done:
                # Equal: another publisher got here. Lower: the owner was erased and Go started
                # over; follow it down so only new speech is debited, never a negative or repeat.
                if cumulative < done:
                    tx.set(ref, {'seconds': cumulative, 'updated_at': stamp})
                return 0
            delta = cumulative - done
            updates = backfill_usage.usage_updates(stamp, delta, plan, source='go_sync')
            hour_key = stamp.strftime('%Y-%m-%d-%H')
            if updates:
                tx.set(owner.collection('hourly_usage').document(hour_key), updates, merge=True)
                monthly_usage_totals.queue_increment(tx, owner, stamp, updates)
            tx.set(
                monthly_usage_totals.month_ref(owner, stamp),
                {monthly_usage_totals.GO_PUBLISHED_FIELD: firestore.Increment(delta)},
                merge=True,
            )
            tx.set(ref, {'seconds': cumulative, 'updated_at': stamp})
            return delta

        debited += backfill_usage.publish(client, uid, debit) or 0
    if debited:
        logger.info('event=go_usage_publish outcome=debited seconds=%d', debited)
    return debited


def publish_quietly(uid: str) -> None:
    """For a delivery that has other work: a failure here must never fail it, the next run publishes."""
    try:
        publish_owner(uid)
    except Exception as error:
        logger.warning('event=go_usage_publish outcome=error exception_type=%s', type(error).__name__)
