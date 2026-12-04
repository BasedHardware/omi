"""Push wake-up for enrichment donors waiting on a finished live bridge (SCA-6640).

Owns the best-effort observer that expedites a donor's enrichment row once its
pending-bridge target leaves a live status. Lives outside ``bridge_pending``:
that module sits inside the batch-pipeline-worker runtime image, and an import
of the enrichment outbox would pull the whole serving tree into that image's
closure. Import-only callers keep this module unreachable there; the
kill-switch and total failure containment mean a wake can never fail the
status transition that invoked it.
"""

import logging

from config import sync_bridge_wait
from database import sync_bridges as sync_bridges_db
from utils.enrichment import outbox as enrichment_outbox
from utils.sync import bridge_pending

logger = logging.getLogger(__name__)

# One live capture accrues few donors; a deeper backlog drains on the sweep.
WAITER_WAKE_LIMIT = 8


def wake_waiting_donors(uid: str, target_id: str, *, now: float | None = None) -> int:
    """Expedite the enrichment row of every donor still bridged to ``target_id``.

    Called after the target leaves a live status: donors wait on a fast poll
    cadence only while hidden, so without this push a finished target leaves
    its waiters on hourly fallback polls. Best-effort and total — a failure is
    logged and reported as zero wakes so the status transition that invoked
    this never inherits queue errors.
    """
    if not sync_bridge_wait.wake_on_target_finish_enabled():
        return 0
    current = bridge_pending.current_time() if now is None else now
    try:
        donor_ids = sync_bridges_db.pending_bridge_waiter_ids(uid, target_id, limit=WAITER_WAKE_LIMIT)
        woken = 0
        for donor_id in donor_ids:
            row = enrichment_outbox.mutate_row(
                enrichment_outbox.key(uid, donor_id), enrichment_outbox.expedite_update(current)
            )
            if row is None:
                # Absent, dormant, parked or already due: the sweep keeps their own schedule.
                continue
            enrichment_outbox.wake_row(row)
            woken += 1
        if woken:
            logger.info('event=sync_bridge_waiter_wake outcome=woken target_id=%s count=%d', target_id, woken)
        return woken
    except Exception as error:  # noqa: BLE001 - observer must never fail the caller's transition
        logger.warning('event=sync_bridge_waiter_wake outcome=error exception_type=%s', type(error).__name__)
        return 0
