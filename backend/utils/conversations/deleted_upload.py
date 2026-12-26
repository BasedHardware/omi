"""Uploads of a recording that its owner deleted, in whole or in part."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import logging
from typing import Any, Literal, NoReturn

from fastapi import HTTPException

import database.conversations as conversations_db
from database import conversation_tombstones
from database._client import get_firestore_client
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted
from database.recording_text_replay import RecordingTextRefused, RecordingTextUnclear, hide_unstorable
from utils.conversations.media_disclosure import READ_ERRORS
from utils.llm.gateway_error_contract import retryable_processing_response
from utils.log_sanitizer import hash_log_identifier
from utils.metrics import OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL
from utils.observability.reasons import ReasonFamily, RecordingTextReason, reason_label

logger = logging.getLogger(__name__)


def remove_deleted_upload(uid: str, conversation_id: str, *, taken_back: bool = False) -> None:
    """Erase the row, or hide and retain it while a legal hold covers the account.

    The delete may be recorded only under the client session id, which does not hide this row,
    so a held row takes the same accepted delete as any other held conversation. An unreadable
    hold raises and nothing is erased.
    """
    try:
        assert_account_deletion_permitted(uid)
    except LegalHoldActive:
        conversation_tombstones.accept_deletion(
            uid, conversation_id, legal_hold_deferred=True, arm_erasure=False, taken_back=taken_back
        )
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


def owner_deleted(uid: str, identity: str) -> bool:
    return conversation_tombstones.is_deleted(uid, identity) and conversation_tombstones.deleted_by_owner(
        conversation_tombstones.read_mark(uid, identity)
    )


def deleted_or_merged(
    uid: str, conversation_id: str, recording_id: str, *, was_stored: bool = False
) -> Literal['deleted', 'merged'] | None:
    """What a marker under the upload's own id or its recording's says about it.

    ``deleted`` makes a client erase its copy, so it stands only for a delete by the owner, and the row is
    gone or hidden by then. An upload that the server took back itself is refused again.
    """
    with _checked(conversation_id, was_stored=was_stored):
        mark = None
        if conversation_tombstones.is_deleted(uid, conversation_id):
            mark = conversation_tombstones.read_mark(uid, conversation_id)
            if conversation_tombstones.deleted_by_owner(mark):
                return 'deleted'
        if owner_deleted(uid, recording_id):
            remove_deleted_upload_or_retry(uid, conversation_id)
            return 'deleted'
        if mark is None:
            return None
        if mark.get(conversation_tombstones.TAKEN_BACK):
            raise RecordingTextRefused
        return 'merged'


class RecordingTextNotStored(HTTPException):
    """Neither ``completed`` nor ``deleted``: after one a client may drop its copy, and after the other it does.

    ``was_stored`` says that the text had been taken in before, so notes may have been written for it.
    """

    def __init__(self, *, was_stored: bool = False) -> None:
        self.was_stored = was_stored
        super().__init__(
            status_code=422,
            detail={
                'code': 'recording_text_not_stored',
                'message': 'Words of this recording were deleted or corrected. Its text was not stored.',
            },
        )


@contextmanager
def _checked(conversation_id: str, *, was_stored: bool = False) -> Iterator[None]:
    """Count the verdict on a recording's text. A refusal and a doubt store nothing, a failed read asks for a retry.

    The counter counts answers, and apps ask again every hour. The lines tell how many recordings those are.
    """
    try:
        yield
    except RecordingTextRefused as refusal:
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='refused', reason='none').inc()
        logger.warning('from_segments_text_refused upload=%s', hash_log_identifier(conversation_id))
        raise RecordingTextNotStored(was_stored=was_stored) from refusal
    except RecordingTextUnclear as doubt:
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(
            outcome='unclear', reason=reason_label(ReasonFamily.RECORDING_TEXT, doubt.reason, RecordingTextReason)
        ).inc()
        upload = hash_log_identifier(conversation_id)
        logger.warning('from_segments_text_unclear reason=%s upload=%s', doubt.reason, upload)
        raise RecordingTextNotStored(was_stored=was_stored) from doubt
    except READ_ERRORS as error:
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='unclear', reason='unreadable').inc()
        raise retryable_processing_response('from_segments_text_unreadable') from error


def store_text(create: Callable[..., bool], uid: str, payload: dict[str, Any], **options: Any) -> bool:
    """Create the conversation. ``create`` checks the recording in its own transaction."""
    with _checked(payload['id']):
        created = create(uid, payload, **options)
    if created:
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='clear', reason='none').inc()
    return created


def take_back(uid: str, conversation_id: str) -> RecordingTextRefused | RecordingTextUnclear | None:
    """Remove a stored text that nobody was shown yet and whose recording has lost words since."""
    refusal = hide_unstorable(get_firestore_client(), uid, conversation_id)
    if refusal is not None:
        remove_deleted_upload(uid, conversation_id, taken_back=True)
        logger.warning('from_segments_text_taken_back upload=%s', hash_log_identifier(conversation_id))
    return refusal


def take_back_or_retry(uid: str, conversation_id: str) -> None:
    """The same for a request, which then says that the text is not stored."""
    with _checked(conversation_id, was_stored=True):
        try:
            refusal = take_back(uid, conversation_id)
        except READ_ERRORS:
            raise
        except Exception as error:
            logger.warning('from_segments_take_back_failed')
            raise retryable_processing_response('from_segments_processing_in_flight') from error
        if refusal is not None:
            raise refusal


def finish_taking_back(uid: str, conversation_id: str) -> NoReturn:
    """For a hidden row without a marker: no owner deleted it, so its text was taken back, or nothing is known yet."""
    take_back_or_retry(uid, conversation_id)
    raise retryable_processing_response('from_segments_processing_in_flight')
