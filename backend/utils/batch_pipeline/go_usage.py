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

Only work settled while publishing is on is ever debited. The first contact with an owner records
where Go's receipts stand and debits nothing, and while the switch is off each delivery still moves
the cursor forward without a debit, so turning it on (again) starts from there. The starting point
lives beside the cursors in Firestore and Go's receipts only grow, so neither a workerd restart nor
a rollback moves it.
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
USAGE_CURSOR = 'go_usage_cursor'
START = 'start'  # beside the per-month cursors: present once the owner's starting point is recorded
# Live capture plus a full backfill day, every day of the month, twice over. More is a wrong number.
MAX_MONTH_SECONDS = 4 * 31 * 86400
_PERIOD = re.compile(r'\d{4}-(0[1-9]|1[0-2])')


def _whole(raw) -> int:
    return int(raw) if type(raw) in (int, float) and math.isfinite(raw) and raw > 0 else 0


def _count(data: dict, name: str) -> int:
    value = data.get(name, 0)
    return value if type(value) is int else 0


def _readings(reply) -> dict[str, tuple[int, int, int]]:
    """``{period: (all, fresh, metered)}`` whole seconds of every believable month in Go's reply."""
    out = {}
    reply = reply or {}
    fresh, metered = reply.get('fresh') or {}, reply.get('metered') or {}
    for period, raw in sorted((reply.get('periods') or {}).items()):
        if not _PERIOD.fullmatch(period) or type(raw) not in (int, float) or not math.isfinite(raw) or raw < 0:
            continue
        if raw > MAX_MONTH_SECONDS:
            PUBLISHES.labels('refused').inc()
            logger.error('event=go_usage_publish outcome=refused reason=impossible_total period=%s', period)
            continue
        total = int(raw)
        out[period] = total, min(_whole(fresh.get(period, 0)), total), min(_whole(metered.get(period, 0)), total)
    return out


def _follow(client, uid: str, cursors, readings: dict, now: datetime) -> None:
    """Move the owner's cursors up to Go's receipts and debit nothing. Never moves one down."""
    refs = {period: cursors.document(period) for period in readings}

    def behind(seen: dict, period: str) -> bool:
        return readings[period][0] > _count(seen, 'seconds') or 'pending' in seen

    if cursors.document(START).get().to_dict() and not any(
        behind(ref.get().to_dict() or {}, period) for period, ref in refs.items()
    ):
        return

    def move(tx):
        seen = {period: ref.get(transaction=tx).to_dict() or {} for period, ref in refs.items()}
        for period, (total, fresh, metered) in readings.items():
            if behind(seen[period], period):
                tx.set(
                    refs[period],
                    {
                        'seconds': max(total, _count(seen[period], 'seconds')),
                        'fresh': max(fresh, _count(seen[period], 'fresh')),
                        'metered': max(metered, _count(seen[period], 'metered')),
                        # A meter step left from before is past usage by the time publishing is on again.
                        'pending': firestore.DELETE_FIELD,
                        'updated_at': now,
                    },
                    merge=True,
                )
        tx.set(cursors.document(START), {'followed_at': now}, merge=True)

    backfill_usage.publish(client, uid, move)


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


class UsageUnknown(Exception):
    """Go did not say what it still has to charge: an older workerd, or an owner it erased."""


def uncounted(uid: str, *, client=None) -> dict[str, float]:
    """The most every month can still get from Go: what it has not settled, and what is settled and not debited.

    In the order the seconds move, so that whatever moves in between is counted twice, never not at all.
    """
    months, reply = go_session.waiting(uid), go_session.usage(uid)
    if months is None or reply is None:
        raise UsageUnknown
    months = dict(months)
    cursors = (client or get_data_plane_firestore_client()).collection('users').document(uid).collection(USAGE_CURSOR)
    for period, settled in reply['periods'].items():
        debited = _count(cursors.document(period).get().to_dict() or {}, 'seconds')
        months[period] = months.get(period, 0.0) + max(0.0, settled - debited)
    return months


def publish_owner(uid: str, *, now: datetime | None = None, client=None, usage=None) -> int:
    """Debit what Go settled since the last publish. Returns the whole seconds debited."""
    fetch = usage or go_session.usage
    readings = _readings(fetch(uid))
    if not readings:
        return 0
    client = client or get_data_plane_firestore_client()
    now = now or datetime.now(timezone.utc)
    owner = client.collection('users').document(uid)
    cursors = owner.collection(USAGE_CURSOR)
    if not kill_switch('BATCH_GO_USAGE_PUBLISH_ENABLED', log=False) or not cursors.document(START).get().to_dict():
        _follow(client, uid, cursors, readings, now)
        PUBLISHES.labels('followed').inc()
        return 0
    debited = 0
    plan = None
    plan_read = False
    for period, (cumulative, fresh_cum, metered_cum) in readings.items():
        cursor_ref = cursors.document(period)
        seen = cursor_ref.get().to_dict() or {}
        prior = _count(seen, 'seconds')
        if seen.get('pending') and period == now.strftime('%Y-%m'):
            _record_fair_use(uid, cursor_ref, seen)
        if cumulative == prior:
            continue
        if cumulative < prior:
            # Either the owner was erased, or another delivery read Go after this one did. Only a
            # reading taken after the cursor's tells them apart, and moving the cursor down on an
            # old one would debit the difference a second time.
            again = _readings(fetch(uid)).get(period)
            if again is None or again[0] >= prior:
                continue
            cumulative, fresh_cum, metered_cum = again
        if cumulative > prior and not plan_read:
            plan, plan_read = llm_usage.resolve_usage_plan_id(uid, firestore_client=client), True
        stamp = _stamp(period, now)

        def debit(tx, ref=cursor_ref, cumulative=cumulative, stamp=stamp, prior=prior):
            seen = ref.get(transaction=tx).to_dict() or {}
            done = _count(seen, 'seconds')
            metered_done = _count(seen, 'metered')
            added = _count(seen, 'added')  # what the edge adds back; less than metered after a followed step
            if cumulative <= done:
                # Equal: another publisher got here. Lower: the owner was erased and Go started
                # over; follow it down so only new speech is debited, never a negative or repeat.
                if cumulative < done and done == prior:
                    if added > metered_cum:
                        # Go's reservations went with the erased owner, so what the edge adds back must too.
                        tx.set(
                            monthly_usage_totals.month_ref(owner, stamp),
                            {monthly_usage_totals.GO_PUBLISHED_FIELD: firestore.Increment(metered_cum - added)},
                            merge=True,
                        )
                    tx.set(
                        ref,
                        {
                            'seconds': cumulative,
                            'fresh': fresh_cum,
                            'metered': metered_cum,
                            'added': min(added, metered_cum),
                            'updated_at': stamp,
                        },
                    )
                return 0
            delta = cumulative - done
            fresh_delta = min(delta, max(0, fresh_cum - _count(seen, 'fresh')))
            metered_delta = max(0, metered_cum - metered_done)
            step = _count(seen, 'step') + 1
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
                'added': added + metered_delta,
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
