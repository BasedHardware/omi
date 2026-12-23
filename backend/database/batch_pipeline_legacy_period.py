"""Pre-rollover ("legacy") batch stock: spend and billing period. Pure; no IO at import (SCA-6157).

Decision (David, 2026-12-01): a batch unit that entered the scheduler before the
2026-12-01T00:00Z rollover is processed without the current month's allowance
check and is billed to its capture month. That month is already over (and for
these owners already exhausted), so the unit never spends the current month's
allowance. ``enqueued_at`` is written once when the job is created and is stable
across park, release and retry, so it identifies the stock that entered before
the rollover.

The decision is recorded on the job (``FIELD``, a ``YYYY-MM``) in the same
transaction that authorizes the spend. Projection bills each unit to that stamp,
so a later kill-switch flip cannot move audio that was admitted as legacy onto the
current month's allowance. Fair-use, backfill-day and privacy checks are unchanged.
"""

from datetime import datetime, timezone
import math
import re
from typing import Any

from config.policy.kill_switches import kill_switch

SWITCH = 'BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED'
# 2026-12-01T00:00:00Z. Units the scheduler received before this are legacy stock.
LEGACY_ENQUEUED_BEFORE = 1796083200.0
# 2026-01-01T00:00:00Z, a plausibility floor: the batch scheduler did not exist
# before it, so a smaller clock is synthetic or corrupt and keeps today's checks.
LEGACY_ENQUEUED_AFTER = 1767225600.0
# The age at which the enrichment gate and the historical tier also stop calling audio new.
LATE_SECONDS = 72 * 3600
REASON = 'legacy_period'
# The billing month recorded with the legacy admission decision.
FIELD = 'legacy_usage_period'
_PERIOD = re.compile(r'(\d{4})-(\d{2})')


def enabled() -> bool:
    """On unless ``off``; off restores the current-month allowance check for every unit.

    The literal key (not ``SWITCH``) lets the cross-service deploy contract see this reader.
    """
    return kill_switch('BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED', log=False)


def _epoch(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and value > 0 else None


def _month(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime('%Y-%m')


def capture_period(job: Any, *, enqueued_before: float = LEGACY_ENQUEUED_BEFORE) -> str | None:
    """The month a legacy unit is billed to, or None when it is not legacy. Ignores the switch.

    The capture month, never later than the month the unit was enqueued in: an
    implausible future capture clock still bills a month before the rollover. A
    capture clock below the floor bills the enqueue month.
    """
    if not isinstance(job, dict):
        return None
    enqueued = _epoch(job.get('enqueued_at'))
    if enqueued is None or not LEGACY_ENQUEUED_AFTER <= enqueued < enqueued_before:
        return None
    period = _month(enqueued)
    capture = _epoch(job.get('capture_at'))
    return min(period, _month(capture)) if capture is not None and capture >= LEGACY_ENQUEUED_AFTER else period


def legacy_period(job: Any) -> str | None:
    """Billing month for a legacy unit while the switch is on; None otherwise (today's behavior)."""
    period = capture_period(job)
    return period if period is not None and enabled() else None


def late_period(job: Any, now: float) -> str | None:
    """The capture month of a unit received over 72 h ago; None for an on-time one.

    An upload that closes late must not spend minutes its owner still has. Billing only:
    unlike ``legacy_period`` it waives no admission check, so ``SWITCH`` does not apply.
    """
    return capture_period(job, enqueued_before=now - LATE_SECONDS)


def bill_late(late: dict[str, float], already_intake: float) -> dict[str, float]:
    """Late units' months, less any ``intake`` speech already billed that no on-time unit accounts for.

    Only a partial that did not record its segments, or whose billed speech was erased since, leaves such a gap.
    It is taken from the earliest months, so the total never changes and nothing is charged twice.
    """
    result = dict(late)
    for period in sorted(period for period in late if period != 'intake'):
        moved = min(result[period], max(0.0, already_intake - result.get('intake', 0.0)))
        if moved:
            result[period] -= moved
            result['intake'] = result.get('intake', 0.0) + moved
    return result


def stamped_period(job: Any) -> str | None:
    """The billing month a legacy admission recorded on the job, if it is well formed."""
    value = job.get(FIELD) if isinstance(job, dict) else None
    match = _PERIOD.fullmatch(value) if isinstance(value, str) else None
    return value if match is not None and 1 <= int(match.group(2)) <= 12 else None


def record_period(job: dict, period: str | None) -> None:
    """Record a legacy billing month in the transaction that mints a paid intent; never clears one."""
    if period is not None:
        job[FIELD] = period


def unit_period(job: Any) -> str | None:
    """A bound unit's own billing month: the recorded stamp, else (switch on) its legacy clocks.

    None keeps today's attribution (the intake's period, else completion time). The
    stamp wins after a switch flip, so admitted audio never moves onto this month.
    """
    return stamped_period(job) or legacy_period(job)


def split_charge(weights: dict[Any, float], delta: int) -> dict[Any, int]:
    """Split a binding's whole-second charge across billing months (panel F1).

    Each month gets its share of ``delta`` in proportion to the speech its units
    projected, by largest remainder, so the parts always sum to ``delta``. Ties go to
    the earlier key. A partial ledger's earlier charge is not attributed per month, so
    its remaining delta is split by the same proportion.
    """
    keys = sorted(weights)
    total = sum(weights[key] for key in keys)
    if delta <= 0 or not keys:
        return {}
    if total <= 0:
        return {keys[0]: delta}
    exact = {key: delta * weights[key] / total for key in keys}
    parts = {key: int(exact[key]) for key in keys}
    for key in sorted(keys, key=lambda key: parts[key] - exact[key])[: delta - sum(parts.values())]:
        parts[key] += 1
    return {key: part for key, part in parts.items() if part > 0}
