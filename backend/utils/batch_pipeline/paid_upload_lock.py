"""Whether the lock an upload arrived with still holds when its words are saved.

The lock is decided when the phone uploads. Held audio can wait for weeks, and its owner may pay
meanwhile: buying opens the conversations saved by then, not the words that land later. So the plan
is read again here, by the rule that opens a conversation when it is read (``paid_lock_recovery``).
It books no minutes and releases no audio.
"""

import logging

from database.batch_pipeline_projection_protocol import PROJECTION_HEAD_BLOCKED_SINCE
from utils.conversations.paid_lock_recovery import RecoveryUnavailable, eligible
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
# How long an unreadable plan may keep an owner's words waiting. After that they are saved locked.
PLAN_WAIT_SECONDS = 15 * 60.0


class PlanUnavailable(ConnectionError):
    """Transient: the unit stays unsaved at the head of its chain and the sweep tries it again."""


def opens(binding, entry: dict, now: float) -> bool:
    if not binding.is_locked or binding.record_origin:
        return False
    try:
        return eligible(binding.owner_id)
    except RecoveryUnavailable as error:
        since = entry.get(PROJECTION_HEAD_BLOCKED_SINCE)
        if not isinstance(since, (int, float)) or now - since < PLAN_WAIT_SECONDS:
            raise PlanUnavailable('owner plan unavailable') from error
        record_fallback(
            component='other',
            from_mode='paid_upload_lock',
            to_mode='keep_lock',
            reason='dependency_unavailable',
            outcome='degraded',
            log=logger,
        )
        return False
