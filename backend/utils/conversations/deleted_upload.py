"""Uploads of a recording that its owner deleted, in whole or in part."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import logging
from typing import Any

import database.conversations as conversations_db
from database import conversation_tombstones
from database._client import get_firestore_client
from database.legal_holds import LegalHoldActive, assert_account_deletion_permitted
from database.recording_text_replay import RecordingTextRefused, RecordingTextUnclear, require_storable
from utils.conversations.media_disclosure import READ_ERRORS
from utils.llm.gateway_error_contract import retryable_processing_response
from utils.metrics import OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL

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


@contextmanager
def _checked() -> Iterator[None]:
    """Count the verdict on a recording's text. A doubt answers the retryable 503, a refusal passes through."""
    try:
        yield
    except RecordingTextRefused:
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='refused', reason='').inc()
        logger.info('from_segments_text_refused')
        raise
    except RecordingTextUnclear as error:
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='unclear', reason=error.reason).inc()
        logger.warning('from_segments_text_unclear reason=%s', error.reason)
        raise retryable_processing_response('from_segments_text_unclear') from error
    except READ_ERRORS as error:
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='unclear', reason='unreadable').inc()
        raise retryable_processing_response('from_segments_text_unreadable') from error


def store_text(create: Callable[..., bool], uid: str, payload: dict[str, Any], **options: Any) -> bool:
    """Create the conversation. ``create`` checks the recording in its own transaction."""
    with _checked():
        created = create(uid, payload, **options)
    if created:
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='clear', reason='').inc()
    return created


def take_back_if_refused(uid: str, conversation_id: str, recording_id: str) -> None:
    """Remove a stored text whose recording has lost words since, and pass the refusal on."""
    try:
        with _checked():
            require_storable(get_firestore_client(), uid, recording_id)
    except RecordingTextRefused:
        remove_deleted_upload_or_retry(uid, conversation_id)
        raise
