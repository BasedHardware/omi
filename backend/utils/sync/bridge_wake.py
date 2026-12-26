"""Wake the enrichment obligations that wait on a capture that just finished.

Best effort: a lost wake only means the waiter runs at its own deadline. Lives
outside ``bridge_pending``, which the batch-pipeline-worker image imports without
the serving tree the outbox needs.
"""

import logging

from database import sync_bridges as sync_bridges_db
from utils.enrichment import outbox
from utils.sync import bridge_pending

logger = logging.getLogger(__name__)

# One capture accrues few donors; the rest run at their own deadline.
WAITER_WAKE_LIMIT = 8


def wake_waiters(uid: str, target_id: str) -> None:
    """Make the target's own obligation and its bridged donors due now; never raises."""
    try:
        donors = sync_bridges_db.pending_bridge_waiter_ids(uid, target_id, limit=WAITER_WAKE_LIMIT)
        for conversation_id in [target_id, *donors]:
            row = outbox.mutate_row(
                outbox.key(uid, conversation_id), outbox.expedite_update(bridge_pending.current_time())
            )
            if row is not None:
                outbox.wake_row(row)
    except Exception as error:  # noqa: BLE001 - must never fail the completion that triggered it
        logger.warning('event=sync_bridge_wake outcome=error exception_type=%s', type(error).__name__)
