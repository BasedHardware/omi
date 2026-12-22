"""Revalidate a short prefix of ready results in the successor's merge transaction."""

from typing import Any

from database.batch_pipeline_store import Transaction
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason

MAX_DELETED_ROWS = 8


def next_live_result(tx: Transaction, uid: str, key: str, refused_id: str) -> dict[str, Any] | None:
    """Skip only primary targets the current privacy authority still declares deleted.

    The first refusal is just a hint. Never skip a missing document, a redirect's
    destination, another privacy refusal or a result still being computed.
    """
    page = tx.pending_page(key, MAX_DELETED_ROWS + 1)
    if len(page) < 2:
        return None
    for index, job in enumerate(page):
        target = job.get('conversation_id')
        if (
            job.get('owner_id') != uid
            or job.get('owner_key') != key
            or job.get('merge_pending') is not True
            or job.get('state') != 'result_ready'
            or job.get('shadow')
            or job.get('source_alias_fallback')
            or (not index and target != refused_id)
        ):
            return None
        if not target:
            return job if index else None
        try:
            tx.check_privacy(uid, conversation_ids=(target,), expected_generation=job.get('privacy_generation'))
        except BatchPrivacyBlocked as error:
            if error.reason != BatchPrivacyReason.CONVERSATION_DELETED or error.conversation_id != target:
                raise
            continue
        return job if index else None
    return None


def foreground_after(
    tx: Transaction, uid: str, key: str, backlog: dict[str, Any], limit: int
) -> tuple[bool, dict[str, Any] | None]:
    """Resolve fresh priority past the verified prefix without picking its deleted head again."""
    cursor = (backlog['capture_at'], backlog['segment_id'])
    rows = tx.pending_page(key, limit, after=cursor)
    for row in rows:
        if row.get('owner_id') != uid or row.get('owner_key') != key or row.get('merge_pending') is not True:
            return False, None
        if row.get('fresh_capture') is True:
            if row.get('state') != 'result_ready' or row.get('shadow') or row.get('source_alias_fallback'):
                return False, None
            return True, row
    # A full page can hide earlier fresh work than the next ordinary drain would pick.
    return len(rows) < limit, None
