"""Remove an uploaded recording whose user deleted it while it was being processed."""

import database.conversations as conversations_db
from database import conversation_tombstones
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted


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
