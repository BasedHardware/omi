"""Usage period and partial projection charge boundaries."""

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

_USAGE_PERIOD = re.compile(r'(\d{4})-(\d{2})')
# Segments a partial billed as on-time speech. A later close bills each of them the same way, however old it is by
# then. Separate from the per-period totals, where an older worker would reject a key it does not know.
ON_TIME_SEGMENTS = 'usage_committed_on_time_segments'


def text_written_at(entry: dict) -> float | None:
    """When the row's text was written: the latest ``persisted_at`` of its receipt and parts."""
    receipts = [entry.get('projection') or {}, *((entry.get('projection_parts') or {}).values())]
    stamps = [
        float(stamp)
        for stamp in (receipt.get('persisted_at') for receipt in receipts if isinstance(receipt, dict))
        if isinstance(stamp, (int, float)) and not isinstance(stamp, bool) and math.isfinite(stamp)
    ]
    return max(stamps) if stamps else None


def paid_on_time(ledger: dict, units: list[tuple[str, float | None, float]]):
    """The segments a partial billed as on-time speech, among ``(segment, written at, speech seconds)`` units.

    A partial bills every sibling except the held ones, and a held one is written again before it can close.
    So in a partial that recorded no segments, the paid ones are those written before its bill. The two stamps
    are different workers' clocks and a privacy replay can move or keep one, so the answer counts only when those
    segments add up to exactly the seconds billed. Otherwise none is named and ``bill_late`` estimates the month.
    """
    from database.sync_ledger import BATCH_PARTIAL_STATUS

    if ledger.get('status') != BATCH_PARTIAL_STATUS:
        return ()
    if ON_TIME_SEGMENTS in ledger:
        return ledger[ON_TIME_SEGMENTS]
    billed_at = ledger.get('usage_committed_at')
    billed = (ledger.get('usage_committed_nonidle_periods') or {}).get('intake')
    if not billed or not isinstance(billed_at, datetime):
        return ()
    paid = {sid: value for sid, written, value in units if written is not None and written < billed_at.timestamp()}
    return paid if math.isclose(sum(paid.values()), billed, abs_tol=1e-6) else ()


def usage_stamp(now: datetime, usage_period: Any) -> datetime:
    """Hour stamp for projection usage: ``now``, backdated into ``usage_period`` only across a rollover.

    A cap-hold unit admitted under the owner's funded choice in month M is billed to M even when
    projection completes in M+1 (lane 6, Subscription ruling B(a)). The stamp moves only backwards, to
    the period's last second, and the hourly doc id/year/month/day/hour all derive from it, so the
    month query reads it as M (transcription has no day rollup). Missing or malformed periods keep now.
    """
    match = _USAGE_PERIOD.fullmatch(usage_period) if isinstance(usage_period, str) else None
    if match is None or not 1 <= int(match.group(2)) <= 12:
        return now
    start = datetime(int(match.group(1)), int(match.group(2)), 1, tzinfo=timezone.utc)
    end = (start + timedelta(days=32)).replace(day=1)
    return end - timedelta(seconds=1) if now >= end else now


def charge_chain(ledger: dict) -> tuple[list[float], list[float | None]]:
    """A partial ledger's charge boundaries (from 0.0) and each step's commit time.

    A step without a recorded time (an unknown age) is never re-issued: its
    fair-use once-key may already have expired.
    """
    steps = ledger.get('usage_steps')
    if not (isinstance(steps, list) and steps and steps[0] == 0.0):
        committed = ledger.get('usage_committed_seconds', 0.0)
        steps = [0.0, committed] if committed else [0.0]
    times = ledger.get('usage_step_times')
    if not (isinstance(times, list) and len(times) == len(steps) - 1):
        times = [None] * (len(steps) - 1)
    return list(steps), list(times)


def extend_chain(steps, times, seconds: float, now: float) -> tuple[list[float], list[float | None]]:
    if seconds > steps[-1]:
        return [*steps, seconds], [*times, now]
    return list(steps), list(times)


def billing_parts(stamp, intake_period, idle, nonidle, previous_idle, previous_nonidle, seconds, charged):
    """Apportion only the new whole seconds, coalescing equivalent billing hours before rounding."""
    from database.batch_pipeline_legacy_period import split_charge
    from database.batch_pipeline_projection_protocol import ProjectionBlocked

    # Earlier releases retained idle attribution but only a total for all other units.
    # For those partials use the legacy proportional split of the outstanding non-idle speech.
    if previous_nonidle is None:
        prior = charged - sum(previous_idle.values())
        total = sum(nonidle.values())
        previous_nonidle = {period: prior * value / total for period, value in nonidle.items()} if total else {}
    weights: dict[datetime, float] = {}
    idle_weights: dict[datetime, float] = {}
    for current, previous in ((idle, previous_idle), (nonidle, previous_nonidle)):
        for period in sorted(current.keys() | previous.keys()):
            delta = current.get(period, 0.0) - previous.get(period, 0.0)
            if delta < -1e-8:
                raise ProjectionBlocked('projection billing period regressed')
            if delta > 0:
                hour = usage_stamp(stamp, intake_period if period == 'intake' else period)
                weights[hour] = weights.get(hour, 0.0) + delta
                if current is idle:
                    idle_weights[hour] = delta
    result = {}
    for hour, part in split_charge(weights, int(seconds) - int(charged)).items():
        idle_weight = idle_weights.get(hour, 0.0)
        sources = {'idle': idle_weight, 'other': weights[hour] - idle_weight}
        result[hour] = (part, split_charge(sources, part).get('idle', 0))
    return result


def commit_usage(client, transaction, ledger_ref, ledger, binding, accounting, seconds, now, queue_increment) -> None:
    """Charge projected speech once; a partial's later completion charges only the rest."""
    from database.sync_ledger import BATCH_PARTIAL_STATUS
    from database.batch_pipeline_projection_protocol import ProjectionBlocked

    partial = ledger.get('status') == BATCH_PARTIAL_STATUS
    charged = ledger.get('usage_committed_seconds', 0.0) if partial else 0.0
    if charged != accounting.get('charged', 0.0):
        raise ProjectionBlocked('usage accounting changed during completion')
    if ledger.get('usage_committed_at') is not None and not partial:
        return
    if (ledger.get('usage_committed_seconds_idle') or {}) != (accounting.get('previous_idle') or {}):
        raise ProjectionBlocked('usage period accounting changed during completion')
    hours = accounting.get('billing_hours')
    if hours is None:
        hours = {accounting['hour']: accounting['updates']} if accounting['updates'] else {}
    owner_ref = client.collection('users').document(binding.owner_id) if hours else None
    for hour_key, updates in hours.items():
        assert owner_ref is not None
        transaction.set(owner_ref.collection('hourly_usage').document(hour_key), updates, merge=True)
        queue_increment(transaction, owner_ref, datetime.strptime(hour_key, '%Y-%m-%d-%H'), updates)
    # Every charge boundary and when it committed, so fair use can re-issue
    # each recent step's once-key: a write lost after any earlier commit
    # still lands on a later attempt while that key is live.
    steps, times = extend_chain(
        *(charge_chain(ledger) if partial else ([0.0], [])), accounting.get('fair_use_seconds', seconds), now
    )
    # Observer provenance only: the existing hourly write above remains the
    # billing authority. Unknown pre-rollout partials remain unobserved.
    previous_billed = ledger.get('allowance_billed_seconds') if partial else 0
    billed = None
    if type(previous_billed) is int and 0 <= previous_billed <= int(charged):
        billed = previous_billed + (accounting.get('billing_delta', int(seconds) - int(charged)) if hours else 0)
    transaction.update(
        ledger_ref,
        {
            'usage_committed_at': datetime.fromtimestamp(now, timezone.utc),
            'usage_committed_seconds': seconds,
            **({'usage_committed_seconds_idle': accounting['idle_seconds']} if accounting.get('idle_seconds') else {}),
            **(
                {'usage_committed_nonidle_periods': accounting['nonidle_periods']}
                if 'nonidle_periods' in accounting
                else {}
            ),
            **({ON_TIME_SEGMENTS: accounting['on_time_segments']} if 'on_time_segments' in accounting else {}),
            'usage_steps': steps,
            'usage_step_times': times,
            'allowance_billed_seconds': billed,
            'allowance_billing_started_at': (
                ledger.get('allowance_billing_started_at') if partial else datetime.fromtimestamp(now, timezone.utc)
            ),
        },
    )
