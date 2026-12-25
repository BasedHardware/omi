"""Last look at the deletion marker before a conversation's tasks leave Omi for another task app."""

import logging
import time

from database.conversation_markers import ConversationMarkersUnavailable, deleted_ids
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# Nothing re-runs an export, so it waits out a short database outage before giving up.
RETRY_SECONDS = (1, 5, 15)


def may_export(uid: str, conversation_id: str) -> bool:
    """False when the conversation was deleted, or when that cannot be read: the tasks then stay in Omi only."""
    for delay in (*RETRY_SECONDS, None):
        try:
            return not deleted_ids(uid, [conversation_id])
        except ConversationMarkersUnavailable:
            if delay is not None:
                time.sleep(delay)
    record_fallback(
        component='other',
        from_mode='task_export',
        to_mode='task_kept_in_omi',
        reason='unavailable',
        outcome='exhausted',
        log=logger,
    )
    return False
