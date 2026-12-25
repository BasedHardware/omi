"""Remove an uploaded recording whose user deleted it while it was being processed."""

import logging

import database.conversations as conversations_db
from database import conversation_tombstones
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted
from utils.llm.gateway_error_contract import retryable_processing_response

logger = logging.getLogger(__name__)


def remove_deleted_upload(uid: str, conversation_id: str) -> None:
    """Erase the row, or hide and retain it while a legal hold covers the account.

    The delete may be recorded only under the client session id, which does not hide this row,
    so a held row takes the same accepted delete as any other held conversation. An unreadable
    hold raises and nothing is erased.
    """
    try:
        assert_account_deletion_permitted(uid)
    except LegalHoldActive:
        conversation_tombstones.accept_deletion(uid, conversation_id, legal_hold_deferred=True, arm_erasure=False)
        return
    conversations_db.delete_conversation(uid, conversation_id)


def remove_deleted_upload_or_retry(uid: str, conversation_id: str) -> None:
    """Return only once the row is gone or hidden, so the request can answer ``deleted``.

    A delete recorded under the client session id does not hide the row, so a failed or
    unreadable check answers the retryable 503 and the next attempt looks again.
    """
    try:
        row = conversations_db.get_conversation_raw_snapshot(uid, conversation_id, field_paths=['deleted'])
        if row is not None and not row.get('deleted'):
            remove_deleted_upload(uid, conversation_id)
    except Exception as error:
        logger.warning('from_segments_tombstoned_cleanup_failed')
        raise retryable_processing_response('from_segments_processing_in_flight') from error


def removed_as_deleted_during_processing(uid: str, conversation_id: str, client_session_id: str) -> bool:
    """Whether the person deleted the upload while its notes ran, once the row is gone or hidden.

    Both identities are checked (the derived row id and the raw session id, matching admission), and a
    hit purges the row the caller may have created or completed, so the retired identity is not published.
    """
    if not (
        conversation_tombstones.is_deleted(uid, conversation_id)
        or conversation_tombstones.is_deleted(uid, client_session_id)
    ):
        return False
    logger.info('from_segments_tombstoned_suppress')
    remove_deleted_upload_or_retry(uid, conversation_id)
    return True
