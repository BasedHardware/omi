"""Looks at the deletion marker that wait out a short database outage, for work nothing runs again later."""

import logging
import time

from database.conversation_markers import ConversationMarkersUnavailable, deleted_ids
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

# Short, because the wait holds a worker of a shared pool.
RETRY_SECONDS = (1, 5)


def deleted_after_wait(uid: str, conversation_id: str) -> bool:
    """Whether the conversation was deleted. Raises when that stays unreadable."""
    for delay in RETRY_SECONDS:
        try:
            return bool(deleted_ids(uid, [conversation_id]))
        except ConversationMarkersUnavailable:
            time.sleep(delay)
    return bool(deleted_ids(uid, [conversation_id]))


def known_deleted(uid: str, conversation_id: str) -> bool:
    """For work that stays in the account: an unreadable marker does not stop it.

    Skipping it would lose it for good on a live conversation. On a deleted one it only touches the hidden
    row, or its own write reads the marker and refuses.
    """
    try:
        return deleted_after_wait(uid, conversation_id)
    except ConversationMarkersUnavailable:
        record_fallback(
            component='other',
            from_mode='deletion_marker_check',
            to_mode='write_time_check',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return False


def may_send_tasks(uid: str, conversation_id: str) -> bool:
    """For a reminder or an export, which cannot be taken back: only a marker read as absent allows it."""
    try:
        return not deleted_after_wait(uid, conversation_id)
    except ConversationMarkersUnavailable:
        record_fallback(
            component='other',
            from_mode='task_delivery',
            to_mode='task_kept_in_omi',
            reason='unavailable',
            outcome='exhausted',
            log=logger,
        )
        return False
