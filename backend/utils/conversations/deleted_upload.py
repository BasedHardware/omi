"""Uploads of a recording that its owner deleted, in whole or in part.

The recording's marks are read when its text is stored, and in the same transaction. Once the conversation
is in its owner's list, a delete somewhere else no longer touches it.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
import logging
from typing import Any, Literal, NoReturn, TypeVar

from fastapi import HTTPException

import database.conversations as conversations_db
from database import conversation_tombstones, go_conversation_purge
from database._client import get_firestore_client
from database.conversation_tombstones import HELD_BACK
from database.legal_holds import LegalHoldActive, LegalHoldAuthorityUnavailable, assert_account_deletion_permitted
from database.recording_text_replay import RecordingTextRefused, RecordingTextUnclear, removed_speech
from utils.conversations.media_disclosure import READ_ERRORS
from utils.conversations.typesense_index import sync_conversation_index_after_write
from utils.llm.gateway_error_contract import retryable_processing_response
from utils.log_sanitizer import hash_log_identifier
from utils.metrics import OMI_FROM_SEGMENTS_TEXT_CHECKS_TOTAL
from utils.observability.reasons import ReasonFamily, RecordingTextReason, reason_label
from utils.speech_profile_deletion import delete_voice_samples_taught_from

Passage = TypeVar('Passage')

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


class _NeverListed:
    """Lets a removal go on only while no job ever started for the row, so nobody saw or edited it."""

    def check(self, _client: Any, _transaction: Any, _uid: str, _conversation_id: str, row: Mapping[str, Any]) -> None:
        if was_listed(row):
            raise retryable_processing_response('from_segments_processing_in_flight')


def was_listed(row: Mapping[str, Any]) -> bool:
    return bool(
        row.get('status') != 'in_progress' or row.get('processing_admitted_at') or row.get('finalization_job_id')
    )


def forget_outdated_text(uid: str, conversation: Mapping[str, Any], recording_id: str) -> bool:
    """Remove a stored text that never came into the list and whose recording has lost words since.

    The request brings the whole text again, so it is stored anew without them.
    """
    if was_listed(conversation):
        return False
    conversation_id = conversation['id']
    with _checked(conversation_id):
        client = get_firestore_client()
        try:
            removed = removed_speech(client, uid, recording_id)
            if all(map(removed.spares, conversation.get('transcript_segments') or [])):
                return False
        except RecordingTextRefused:
            pass
        try:
            assert_account_deletion_permitted(uid)
        except LegalHoldActive as hold:
            raise RecordingTextRefused from hold
        except LegalHoldAuthorityUnavailable as error:
            raise retryable_processing_response('from_segments_processing_in_flight') from error
        ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)
        go_conversation_purge.delete_document(client, ref, uid, conversation_id, merge_claim=_NeverListed())
    sync_conversation_index_after_write(uid, conversation_id)
    return True
