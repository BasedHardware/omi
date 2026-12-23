"""Publish the speech seconds Go transcribed for ordinary sync uploads to the Firestore usage ledger.

Go keeps one monotonic receipt per owner and month (``/internal/batch/session-usage``). This
debits the difference from a per-month cursor, in one transaction with the hourly and monthly
usage it feeds, so the fair-use limits, the usage screen and the free-minutes check see Go's
work exactly once however often, and however concurrently, it runs. Audio Python already
debits (journals, cap holds, Records) and BYOK are never in Go's number.

The same step feeds the Redis fair-use meter, which Go never writes: fresh speech as
``sync_fresh`` (live enforcement reads it) and the rest as ``sync_backfill``. Only the current
month, and only work after publishing starts; history is never replayed into the meter. The
step is stored with the debit and replayed under the same idempotency keys, so a crash between
the two is repaired by the next run and never counted twice.
"""

import calendar
from datetime import datetime, timezone
import logging
import math
import re
from typing import Any

from google.cloud import firestore
from prometheus_client import Counter

from config.policy import kill_switch
from database import batch_pipeline_backfill_usage as backfill_usage, llm_usage, monthly_usage_totals
from utils import fair_use
from database._client import get_data_plane_firestore_client
from utils.batch_pipeline import go_session

logger = logging.getLogger(__name__)
PUBLISHES = Counter(
    'omi_go_usage_publish_total',
    'Go usage publish runs (each reads the Go receipt and the Firestore cursor)',
    ('outcome',),
)
PUBLISHED_SECONDS = Counter('omi_go_usage_publish_seconds_total', 'Speech seconds debited by the Go usage publisher')
CURSOR = 'go_usage_cursor'
# Live capture plus a full backfill day, every day of the month, twice over. More is a wrong number.
MAX_MONTH_SECONDS = 4 * 31 * 86400
_PERIOD = re.compile(r'\d{4}-(0[1-9]|1[0-2])')


def _whole(raw) -> int:
    return int(raw) if type(raw) in (int, float) and math.isfinite(raw) and raw > 0 else 0


def _stamp(period: str, now: datetime) -> datetime:
    """Now for the current month; the last hour of an earlier one, so a late settle stays in its month."""
    if period == now.strftime('%Y-%m'):
        return now
    year, month = int(period[:4]), int(period[5:])
    return datetime(year, month, calendar.monthrange(year, month)[1], 23, tzinfo=timezone.utc)


def _record_fair_use(uid: str, cursor_ref, cursor: dict) -> None:
    """Replay a stored step into the Redis meter under its own keys, then clear it."""
    pending = cursor.get('pending')
    if not isinstance(pending, dict) or type(pending.get('step')) is not int:
        return
    period = cursor_ref.id
    for source, name in (('sync_fresh', 'fresh'), ('sync_backfill', 'rest')):
        seconds = pending.get(name, 0)
        if type(seconds) is int and seconds > 0:
            fair_use.record_speech_ms(
                uid,
                seconds * 1000,
                source,
                idempotency_key=f'go:{period}:{pending["step"]}:{name}',
                raise_on_error=True,
            )
    cursor_ref.set({'pending': firestore.DELETE_FIELD}, merge=True)


def publish_owner(uid: str, *, now: datetime | None = None, client=None, usage=None) -> int:
    """Debit what Go settled since the last publish. Returns the whole seconds debited."""
    if not kill_switch('BATCH_GO_USAGE_PUBLISH_ENABLED', log=False):
        return 0
    reply = (usage or go_session.usage)(uid)
    periods = (reply or {}).get('periods')
    if not periods:
        return 0
    fresh_by_period = (reply or {}).get('fresh') or {}
    metered_by_period = (reply or {}).get('metered') or {}
    client = client or get_data_plane_firestore_client()
    now = now or datetime.now(timezone.utc)
    owner = client.collection('users').document(uid)
    debited = 0
    plan = None
    plan_read = False
    for period, raw in sorted(periods.items()):
        if not _PERIOD.fullmatch(period) or type(raw) not in (int, float) or not math.isfinite(raw) or raw < 0:
            continue
        if raw > MAX_MONTH_SECONDS:
            PUBLISHES.labels('refused').inc()
            logger.error('event=go_usage_publish outcome=refused reason=impossible_total period=%s', period)
            continue
        cumulative = int(raw)
        cursor_ref = owner.collection(CURSOR).document(period)
        seen = cursor_ref.get().to_dict() or {}
        prior = seen.get('seconds', 0)
        if type(prior) is not int:
            prior = 0
        if seen.get('pending') and period == now.strftime('%Y-%m'):
            _record_fair_use(uid, cursor_ref, seen)
        fresh_raw = fresh_by_period.get(period, 0)
        fresh_cum = (
            int(fresh_raw) if type(fresh_raw) in (int, float) and math.isfinite(fresh_raw) and fresh_raw > 0 else 0
        )
        fresh_cum = min(fresh_cum, cumulative)
        metered_cum = min(_whole(metered_by_period.get(period, 0)), cumulative)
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
                    metered_done = seen.get('metered', 0)
                    metered_done = metered_done if type(metered_done) is int else 0
                    if metered_done > metered_cum:
                        # Go's reservations went with the erased owner, so what the edge adds back must too.
                        tx.set(
                            monthly_usage_totals.month_ref(owner, stamp),
                            {monthly_usage_totals.GO_PUBLISHED_FIELD: firestore.Increment(metered_cum - metered_done)},
                            merge=True,
                        )
                    tx.set(
                        ref,
                        {
                            'seconds': cumulative,
                            'fresh': min(fresh_cum, cumulative),
                            'metered': metered_cum,
                            'updated_at': stamp,
                        },
                    )
                return 0
            delta = cumulative - done
            fresh_done = seen.get('fresh', 0)
            fresh_done = fresh_done if type(fresh_done) is int else 0
            fresh_delta = min(delta, max(0, fresh_cum - fresh_done))
            metered_done = seen.get('metered', 0)
            metered_done = metered_done if type(metered_done) is int else 0
            metered_delta = max(0, metered_cum - metered_done)
            step = seen.get('step', 0)
            step = (step if type(step) is int else 0) + 1
            updates = backfill_usage.usage_updates(stamp, delta, plan, source='go_sync')
            hour_key = stamp.strftime('%Y-%m-%d-%H')
            if updates:
                tx.set(owner.collection('hourly_usage').document(hour_key), updates, merge=True)
                monthly_usage_totals.queue_increment(tx, owner, stamp, updates)
            if metered_delta:
                tx.set(
                    monthly_usage_totals.month_ref(owner, stamp),
                    {monthly_usage_totals.GO_PUBLISHED_FIELD: firestore.Increment(metered_delta)},
                    merge=True,
                )
            cursor: dict[str, Any] = {
                'seconds': cumulative,
                'fresh': fresh_cum,
                'metered': max(metered_cum, metered_done),
                'step': step,
                'updated_at': stamp,
            }
            if stamp is now:
                cursor['pending'] = {'step': step, 'fresh': fresh_delta, 'rest': delta - fresh_delta}
            tx.set(ref, cursor)
            return delta

        moved = backfill_usage.publish(client, uid, debit) or 0
        debited += moved
        if moved and period == now.strftime('%Y-%m'):
            _record_fair_use(uid, cursor_ref, cursor_ref.get().to_dict() or {})
    PUBLISHES.labels('debited' if debited else 'unchanged').inc()
    if debited:
        PUBLISHED_SECONDS.inc(debited)
        logger.info('event=go_usage_publish outcome=debited seconds=%d', debited)
    return debited


def publish_quietly(uid: str) -> None:
    """For a delivery that has other work: a failure here must never fail it, the next run publishes."""
    try:
        publish_owner(uid)
    except Exception as error:
        PUBLISHES.labels('error').inc()
        logger.warning('event=go_usage_publish outcome=error exception_type=%s', type(error).__name__)
