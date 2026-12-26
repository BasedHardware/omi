"""Uploads of a recording that its owner deleted, in whole or in part."""

import logging

import database.conversations as conversations_db
from database import conversation_tombstones
from database.conversation_disclosure import disclose
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted
from database.recording_cuts import SEND_BLOCKED
from utils.conversations.media_disclosure import READ_ERRORS
from utils.llm.gateway_error_contract import retryable_processing_response
from utils.metrics import OMI_FROM_SEGMENTS_DELETED_PART_CHECKS_TOTAL

logger = logging.getLogger(__name__)

# All that says whether something was deleted from a recording. The document itself can hold a long transcript.
_CUT_FIELDS = [
    'recording',
    'claims',
    'deleted_spans',
    SEND_BLOCKED,
    'v3_audio_erased',
    'v3_audio_purge_pending',
    'sync_merged_into',
]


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


def lost_a_part(uid: str, recording_id: str) -> bool:
    """Whether the owner deleted something from the recording the server holds under this id.

    A deleted conversation is marked under its own id and on the recordings it was made from. The id of the
    recording, which is the one a client knows, gets no marker, so the text a client kept would bring the
    deleted words back. An unreadable check answers the retryable 503.
    """
    try:
        lost = _lost_a_part(uid, recording_id)
    except READ_ERRORS as error:
        OMI_FROM_SEGMENTS_DELETED_PART_CHECKS_TOTAL.labels(outcome='unreadable').inc()
        raise retryable_processing_response('from_segments_deleted_part_unreadable') from error
    OMI_FROM_SEGMENTS_DELETED_PART_CHECKS_TOTAL.labels(outcome='refused' if lost else 'clear').inc()
    if lost:
        logger.info('from_segments_deleted_part_refused')
    return lost


def _lost_a_part(uid: str, recording_id: str) -> bool:
    for hop in range(16):
        if hop and conversation_tombstones.is_deleted(uid, recording_id):
            return True
        row = conversations_db.get_conversation_raw_snapshot(uid, recording_id, field_paths=_CUT_FIELDS)
        if row is None:
            return False
        if not row.get('sync_merged_into'):
            break
        # A merged recording is followed to the one it became part of.
        recording_id = row['sync_merged_into']
    else:
        return True
    if row.get(SEND_BLOCKED):
        return True
    # Every conversation that claims the recording is checked. Where a deleted part lies does not matter,
    # so there are no lines to compare it with.
    row = {**row, 'transcript_segments': []}
    return disclose(uid, row, capture=True, strict=True).row is not row
