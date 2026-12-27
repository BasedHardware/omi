"""Uploads of a recording that its owner deleted, in whole or in part.

The recording's marks are read when its text is stored, and in the same transaction. Once the conversation
is in its owner's list, or was changed, a delete somewhere else no longer touches it.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
import logging
from typing import Any, Literal, NoReturn, TypeVar

from fastapi import HTTPException
from google.cloud import firestore

import database.conversations as conversations_db
from database import conversation_tombstones
from database._client import get_firestore_client
from database.conversation_tombstones import HELD_BACK
from database.legal_holds import (
    LegalHoldActive,
    LegalHoldAuthorityUnavailable,
    assert_account_deletion_permitted,
    assert_legal_hold_inactive_transaction,
)
from database.recording_text_replay import RecordingTextRefused, RecordingTextUnclear, removed_speech
from utils.conversations.media_disclosure import READ_ERRORS
from utils.llm.gateway_error_contract import retryable_processing_response
from utils.log_sanitizer import hash_log_identifier
from utils.metrics import OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL
from utils.observability.reasons import ReasonFamily, RecordingTextReason, reason_label
from utils.speech_profile_deletion import delete_voice_samples_taught_from

Passage = TypeVar('Passage')

logger = logging.getLogger(__name__)

# Words that were removed after the text was stored were taken out of it again.
TRIMMED = 'from_segments_trimmed'
_LONGEST_STORE = timedelta(minutes=10)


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
            uid, conversation_id, legal_hold_deferred=True, arm_erasure=False, voice_samples_too=voice_samples_too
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


def owner_deleted(uid: str, identity: str) -> bool:
    return conversation_tombstones.is_deleted(uid, identity) and conversation_tombstones.deleted_by_owner(
        conversation_tombstones.read_mark(uid, identity)
    )


def deleted_or_merged(uid: str, conversation_id: str, recording_id: str) -> Literal['deleted', 'merged'] | None:
    """What a marker under the upload's own id or its recording's says about it.

    ``deleted`` makes a client erase its copy, so it stands only for a delete by the owner, and the row is
    gone or hidden by then.
    """
    with _checked(conversation_id):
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
    confirm_stored(conversation_id, mark)
    return 'merged'


class RecordingTextNotStored(HTTPException):
    """Neither ``completed`` nor ``deleted``: after one a client may drop its copy, and after the other it does."""

    def __init__(self) -> None:
        super().__init__(
            status_code=422,
            detail={
                'code': 'recording_text_not_stored',
                'message': 'Words of this recording were deleted or corrected. They were not stored again.',
            },
        )


def _not_stored(outcome: str, conversation_id: str) -> NoReturn:
    """The counter counts answers, and apps ask again every hour. The lines tell how many recordings those are."""
    logger.warning('from_segments_text_%s upload=%s', outcome, hash_log_identifier(conversation_id))
    raise RecordingTextNotStored


@contextmanager
def _checked(conversation_id: str) -> Iterator[None]:
    """A refusal and a doubt store nothing, and a failed read asks for a retry."""
    try:
        yield
    except RecordingTextRefused:
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='refused', reason='none').inc()
        _not_stored('refused', conversation_id)
    except RecordingTextUnclear as doubt:
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(
            outcome='unclear', reason=reason_label(ReasonFamily.RECORDING_TEXT, doubt.reason, RecordingTextReason)
        ).inc()
        upload = hash_log_identifier(conversation_id)
        logger.warning('from_segments_text_unclear reason=%s upload=%s', doubt.reason, upload)
        raise RecordingTextNotStored from doubt
    except READ_ERRORS as error:
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='unclear', reason='unreadable').inc()
        raise retryable_processing_response('from_segments_text_unreadable') from error


def untouched_passages(uid: str, conversation_id: str, recording_id: str, passages: list[Passage]) -> list[Passage]:
    """The passages from which the owner removed nothing. Without one there is nothing to store."""
    with _checked(conversation_id):
        kept = list(filter(removed_speech(get_firestore_client(), uid, recording_id).spares, passages))
        if not kept:
            raise RecordingTextRefused
    return kept


def store_text(create: Callable[..., bool], uid: str, payload: dict[str, Any], **options: Any) -> bool:
    """Create the conversation. ``create`` checks its passages again in its own transaction."""
    with _checked(payload['id']):
        try:
            created = create(uid, payload, **options)
        except RecordingTextRefused as error:
            # The owner removed more since the passages were chosen. The next attempt chooses again.
            raise retryable_processing_response('from_segments_text_changed') from error
    if created and not payload['external_data'].get(HELD_BACK):
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='clear', reason='none').inc()
    return created


def confirm_stored(conversation_id: str, external_data: Mapping[str, Any] | None) -> None:
    """Raise when the conversation lacks passages of its recording, so that the client keeps its copy."""
    if (external_data or {}).get(HELD_BACK):
        OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL.labels(outcome='partial', reason='none').inc()
        _not_stored('partial', conversation_id)


def _as_stored(row: Any, stored_at: Any, transaction: Any = None) -> bool:
    """Whether nobody wrote to the row since it was stored. Otherwise the conversation is its owner's.

    Every edit, merge and started job writes to it, and the database keeps the time of the last write. A row that
    was copied into this database later has the time of the copy, so nothing tells what happened to it before.
    """
    found = row.get(field_paths=['status'], transaction=transaction)
    return (
        (found.to_dict() or {}).get('status') == 'in_progress'
        and found.update_time == found.create_time
        and isinstance(stored_at, datetime)
        and found.create_time - stored_at < _LONGEST_STORE
    )


def without_removed_words(uid: str, conversation: Mapping[str, Any], recording_id: str) -> Mapping[str, Any]:
    """The stored conversation to go on with after a job that didn't start.

    Its recording may have lost words since. They leave a row that is as it was stored, and any other stays as it is.
    """
    conversation_id = conversation['id']
    external = conversation.get('external_data') or {}
    stored_at = external.get('from_segments_claimed_at')
    segments = conversation.get('transcript_segments') or []
    client = get_firestore_client()
    row = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    def untouched(transaction: Any = None) -> list[Any]:
        try:
            return list(filter(removed_speech(client, uid, recording_id, transaction).spares, segments))
        except RecordingTextRefused:
            return []

    def still_right(transaction: Any) -> None:
        assert_legal_hold_inactive_transaction(transaction, client, uid=uid)
        if not _as_stored(row, stored_at, transaction) or untouched(transaction) != kept:
            raise retryable_processing_response('from_segments_text_changed')

    started = conversation.get('processing_admitted_at') or conversation.get('finalization_job_id')
    trimmed = external.get(TRIMMED) and not started
    with _checked(conversation_id):
        if not trimmed and not _as_stored(row, stored_at):
            return conversation
        kept = untouched()
        if kept == segments and (kept or not trimmed):
            return conversation
        if trimmed:
            # An earlier attempt wrote to the row, and nothing tells whether its owner did as well.
            raise RecordingTextRefused
        flags = {HELD_BACK: True, TRIMMED: True}
        updates = {f'external_data.{name}': value for name, value in flags.items()}
        try:
            written = conversations_db.update_conversation_segments(
                uid,
                conversation_id,
                kept,
                firestore_client=client,
                guard=still_right,
                row_updates={**updates, 'external_data.capture_evidence': firestore.DELETE_FIELD},
            )
        except LegalHoldActive as hold:
            raise RecordingTextRefused from hold
        except LegalHoldAuthorityUnavailable as error:
            raise retryable_processing_response('from_segments_processing_in_flight') from error
        if not written:
            raise retryable_processing_response('from_segments_text_changed')
        if not kept:
            raise RecordingTextRefused
    return {**conversation, 'transcript_segments': kept, 'external_data': {**external, **flags}}
