"""Remove an uploaded recording whose user deleted it while it was being processed."""

import logging

import database.conversations as conversations_db
from database import conversation_tombstones
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted
from utils.llm.gateway_error_contract import retryable_processing_response
from utils.speech_profile_deletion import delete_voice_samples_taught_from

logger = logging.getLogger(__name__)


def remove_deleted_upload(uid: str, conversation_id: str) -> None:
    """Erase the row, or hide and retain it while a legal hold covers the account.

    The delete may be recorded only under the client session id, which does not hide this row,
    so a held row takes the same accepted delete as any other held conversation. An unreadable
    hold raises and nothing is erased.
    """
    try:
        assert_account_deletion_permitted(uid)
        held = False
    except LegalHoldActive:
        held = True
    row = conversations_db.get_conversation_raw_snapshot(uid, conversation_id, field_paths=['external_data']) or {}
    session_id = (row.get('external_data') or {}).get('from_segments_client_session_id')
    markers = [marker_id for marker_id in (conversation_id, session_id) if marker_id]
    voice_samples_too = conversation_tombstones.erases_voice_samples(uid, *markers) is True
    if voice_samples_too:
        # The voices first: without the row, or with its marker, a retry never comes back here.
        delete_voice_samples_taught_from(uid, [conversation_id], retain=held)
    if held:
        conversation_tombstones.accept_deletion(
            uid,
            conversation_id,
            legal_hold_deferred=True,
            arm_erasure=False,
            voice_samples_too=voice_samples_too,
            release_owner=session_id or conversation_id,
        )
    else:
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
