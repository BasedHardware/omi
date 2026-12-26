"""Usage period and partial projection charge boundaries."""

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

_USAGE_PERIOD = re.compile(r'(\d{4})-(\d{2})')
# Segments a partial billed as on-time speech. A later close bills each of them the same way, however old it is by
# then. Separate from the per-period totals, where an older worker would reject a key it does not know.
ON_TIME_SEGMENTS = 'usage_committed_on_time_segments'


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


def reconcile_periods(ledger, charged, intake, late_seconds, nonidle_seconds):
    """Add late speech to its billing months and return the previously committed period totals."""
    from database.batch_pipeline_legacy_period import bill_late
    from database.sync_ledger import BATCH_PARTIAL_STATUS

    previous_idle = (
        ledger.get('usage_committed_seconds_idle', {}) if ledger.get('status') == BATCH_PARTIAL_STATUS else {}
    )
    previous_nonidle = ledger.get('usage_committed_nonidle_periods') if charged else None
    if intake.get('usage_period'):  # The owner chose the month that pays; a late close keeps it.
        late_seconds = {'intake': sum(late_seconds.values())} if late_seconds else {}
    for period, value in bill_late(late_seconds, (previous_nonidle or {}).get('intake', 0.0)).items():
        nonidle_seconds[period] = nonidle_seconds.get(period, 0.0) + value
    return previous_idle, previous_nonidle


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


def service_recovery(job: dict, entry: dict) -> bool:
    """Only durable server decisions count. Age and ordinary backfill alone never qualify."""
    if any(
        job.get(k) is not None
        for k in (
            'allowance_waited',
            'allowance_held_at',
            'idle_backlog',
            'release',
            'held_accepted_at',
            'journal_generation',
        )
    ):
        return False
    hold = job.get('last_policy_hold')
    if hold is not None and (not isinstance(hold, dict) or hold.get('reason') == 'allowance_exhausted'):
        return False
    # Count only fenced server work. Client delivery and replay of a
    # stored response do not acquire another lease or mint another intent.
    attempt = job.get('attempt')
    return (
        (type(attempt) is int and attempt > 1)
        or job.get('compute_repeated') is True
        or job.get('service_recovery') is True
        or entry.get('service_recovery') is True
        or job.get('recovery_state') == 'recovered'
        or entry.get('aged_gpu_release') is True
        or entry.get('backlog_release') is True
        or any(_valid_time(job.get(k)) for k in ('held_requeued_at', 'language_unparked_at', 'empty_asr_unparked_at'))
        or _valid_time(entry.get('projection_redriven_at'))
    )


def _valid_time(value):
    return type(value) in (float, int) and 0 < value < 253402300800


def _valid_basis(basis, ledger, units, charged, previous_idle):
    """An older writer can advance the gross boundary without changing this field."""
    if not isinstance(basis, dict) or set(basis) != {'gross', 'included', 'exempt', 'seconds', 'periods'}:
        return False
    paid, free = basis['included'], basis['exempt']
    if not all(isinstance(group, list) and all(isinstance(k, str) for k in group) for group in (paid, free)):
        return False
    keys = set(paid + free)
    amounts = {sid: value for sid, value, *_ in units}
    if len(keys) != len(paid) + len(free) or not keys.issubset(amounts):
        return False
    seconds, periods = basis['seconds'], basis['periods']
    if not isinstance(periods, dict) or any(
        not isinstance(k, str) or (k != 'intake' and not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', k)) for k in periods
    ):
        return False
    if any(type(n) not in (float, int) or not 0 <= n <= charged for n in (seconds, basis['gross'], *periods.values())):
        return False
    billed = ledger.get('allowance_billed_seconds')
    return (
        basis['gross'] == charged
        and math.isclose(math.fsum(amounts[k] for k in keys), charged, abs_tol=1e-8)
        and math.isclose(math.fsum(amounts[k] for k in paid), seconds, abs_tol=1e-8)
        and math.isclose(sum(periods.values()) + sum(previous_idle.values()), seconds, abs_tol=1e-8)
        and (billed is None or (type(billed) is int and billed == int(seconds)))
    )


def allowance_parts(stamp, ledger, units, idle, previous_idle, previous_nonidle, charged, ordinary):
    """A broken or ambiguous history keeps the ordinary incremental debit, never the whole upload."""
    from database.batch_pipeline_legacy_period import bill_late
    from database.batch_pipeline_projection_protocol import ProjectionBlocked

    saved = ledger.get('usage_allowance_basis')
    if saved is not None and not _valid_basis(saved, ledger, units, charged, previous_idle):
        return ordinary, None
    prior = saved or {}
    paid = set(prior.get('included', ()))
    free = set(prior.get('exempt', ()))
    before = prior.get('seconds', charged)
    periods = prior.get('periods', previous_nonidle)
    previously_charged = set()
    if charged and not prior and any(unit[4] for unit in units):
        at = ledger.get('usage_committed_at')
        if not isinstance(at, datetime) or any(not _valid_time(unit[5]) for unit in units):
            return ordinary, None
        old = {sid: value for sid, value, _, _, _, written in units if written <= at.timestamp()}
        if not math.isclose(sum(old.values()), charged, abs_tol=1e-8):
            return ordinary, None
        previously_charged = set(old)
    late, regular = {}, {}
    included, exempt = [], []
    seconds = 0.0
    for sid, value, period, delayed, waive, written in units:
        if sid in paid or sid in free:
            waive = sid in free
        elif charged and not prior and waive:
            waive = sid not in previously_charged
        if waive:
            exempt.append(sid)
            continue
        included.append(sid)
        seconds += value
        if period is not None:  # Idle speech already has its own approved months.
            target = late if delayed else regular
            target[period] = target.get(period, 0.0) + value
    for period, value in bill_late(late, (periods or {}).get('intake', 0.0)).items():
        regular[period] = regular.get(period, 0.0) + value
    if seconds < before - 1e-8:
        return ordinary, None
    try:
        parts = billing_parts(stamp, None, idle, regular, previous_idle, periods, seconds, before)
    except ProjectionBlocked:
        return ordinary, None
    return parts, {
        'gross': sum(unit[1] for unit in units),
        'included': included,
        'exempt': exempt,
        'seconds': seconds,
        'periods': regular,
    }


def hourly_charges(client, owner_id, ledger, deltas, billable):
    """Coalesce the independent processing and transcription increments in one hourly write."""
    if ledger.get('status') == 'completed':
        return {}, 0, {}
    by_hour = {}
    billing_delta = 0
    idle_billed = {}
    if deltas or billable:
        from database.llm_usage import resolve_usage_plan_id
        from database.hourly_usage_updates import prepare_hourly_usage_updates

        plan = resolve_usage_plan_id(owner_id, firestore_client=client)
        for hour in dict.fromkeys([*deltas, *billable]):
            delta, idle_delta = billable.get(hour, (0, 0))
            gross = deltas.get(hour, (0, 0))[0]
            key = hour.strftime('%Y-%m-%d-%H')
            updates = prepare_hourly_usage_updates(
                hour,
                {'transcription_seconds': delta, 'speech_seconds': gross},
                plan,
                shadow_transcription_seconds=gross,
                usage_metadata={'funding': 'omi', 'provider': 'parakeet', 'source': 'sync_v2'},
            )
            if updates:
                by_hour[key] = updates
                billing_delta += delta
                if idle_delta:
                    idle_billed[key[:7]] = idle_delta
    return by_hour, billing_delta, idle_billed


def _same_basis(left, right):
    """Firestore can decode an unchanged NaN into a different float on each read."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_basis(v, right[k]) for k, v in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(_same_basis(a, b) for a, b in zip(left, right))
    return left == right or (isinstance(left, float) and math.isnan(left) and math.isnan(right))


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
    if not _same_basis(ledger.get('usage_allowance_basis'), accounting.get('previous_basis')):
        raise ProjectionBlocked('allowance basis changed during completion')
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
            **({'usage_allowance_basis': accounting['basis']} if 'basis' in accounting else {}),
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
