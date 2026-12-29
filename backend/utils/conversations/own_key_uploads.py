"""Uploaded transcripts whose notes run in the request, on the person's own provider keys.

When the provider refuses the key, the conversation is shown with its text, without notes, and with the reason in
``own_key_refusal``. The notes come with a later upload of the same transcript, because only a request has the keys.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional, Protocol, TypeVar

from fastapi import HTTPException

from database import folders as folders_db, own_key_pause, users as users_db
from models.conversation import Conversation
from models.conversation_enums import ConversationStatus
from models.structured import Structured
from utils import byok
from utils.conversations import lifecycle as lifecycle_service
from utils.conversations.deterministic_minimum import build_deferred_structured
from utils.conversations.projection_payload import strip_client_processing
from utils.conversations.recovery import TERMINAL_NO_DERIVED_EFFECTS_FIELD
from utils.conversations.relevance import content_free_rule
from utils.llm.gateway_error_contract import byok_failure_class_of, byok_refusal_http_exception

logger = logging.getLogger(__name__)

REFUSAL_FIELD = 'own_key_refusal'
_CLAIM = 'from_segments_claimed_at'
# A run cannot be renewed on a completed row, so its claim outlasts the longest one.
CLAIM_STALE_AFTER = timedelta(minutes=30)


class _Finished(Protocol):
    discarded: bool
    processing_deferred: bool


Answer = TypeVar('Answer', bound=_Finished)


def waits(row: Mapping[str, Any]) -> bool:
    """Whether this conversation still has no notes because the person's own key was refused."""
    return bool(row.get(REFUSAL_FIELD)) and not (row.get('discarded') or row.get('deleted'))


def refusal_answer(row: Mapping[str, Any]) -> HTTPException:
    return byok_refusal_http_exception(row[REFUSAL_FIELD], own_key_pause.FIRST_PAUSE_SECONDS)


def require_own_key(uid: str, row: Mapping[str, Any]) -> None:
    """Refuse to write these notes on Omi's keys until seven days after the last signal from the person's computer.

    After that it is an ordinary Omi account, and its plan decides.
    """
    if waits(row) and not byok.has_byok_keys() and users_db.is_byok_active(uid):
        raise refusal_answer(row)


def resume(row: Mapping[str, Any]) -> Conversation:
    """The stored transcript for another run, without its stand-in title."""
    return Conversation.model_validate({**strip_client_processing(dict(row)), 'structured': Structured()})


def claim(uid: str, conversation: Conversation) -> bool:
    """Take a shown transcript for one run. False while another run has it."""
    external_data = conversation.external_data or {}
    now = datetime.now(timezone.utc)
    claimed_at = external_data.get(_CLAIM)
    if claimed_at is not None and now - claimed_at < CLAIM_STALE_AFTER:
        return False
    return lifecycle_service.keep_without_notes(
        uid,
        conversation.id,
        {f'external_data.{_CLAIM}': now},
        expected=ConversationStatus.completed,
        expected_fields={REFUSAL_FIELD: conversation.own_key_refusal, 'external_data': conversation.external_data},
    )


def show_without_notes(
    uid: str,
    conversation: Conversation,
    refusal: str,
    *,
    shown_for: Optional[str] = None,
    stored: ConversationStatus = ConversationStatus.processing,
) -> None:
    """Show the stored transcript and why it has no notes. ``shown_for`` is the reason it already shows."""
    updates = {REFUSAL_FIELD: refusal, TERMINAL_NO_DERIVED_EFFECTS_FIELD: True, f'external_data.{_CLAIM}': None}
    expected_fields = None
    if shown_for:
        stored, expected_fields = ConversationStatus.completed, {REFUSAL_FIELD: shown_for}
    else:
        updates['structured.title'] = build_deferred_structured(conversation).title
    lifecycle_service.keep_without_notes(
        uid, conversation.id, updates, expected=stored, expected_fields=expected_fields
    )


def refresh_folder_count(uid: str, folder_id: Optional[str]) -> None:
    if folder_id is None:
        return
    try:
        folders_db.update_folder_conversation_count(uid, folder_id)
    except Exception:
        logger.warning('from_segments_folder_count_refresh_failed')


class OwnKeyRun:
    """One upload's turn. Without own keys in the request it runs and records nothing."""

    def __init__(self, uid: str):
        self._uid = uid
        self._keys = byok.request_keys_fingerprint(uid)
        self._admission = own_key_pause.admit(uid, self._keys) if self._keys else own_key_pause.Admission(0)

    def hold(self, conversation: Conversation, create_payload: Optional[Mapping[str, Any]]) -> Optional[HTTPException]:
        """The refusal to answer with while the account waits, after showing the transcript without notes."""
        wait = self._admission.wait
        if wait is None:
            return None
        if create_payload is not None:
            texts = [segment.text for segment in conversation.transcript_segments]
            if content_free_rule(texts, has_photos=False, trusted_wake_word=False):
                return None  # The run hides it by rule, without asking the provider.
            created = lifecycle_service.create_completed_conversation(
                self._uid,
                {
                    **create_payload,
                    'status': ConversationStatus.completed,
                    'structured': build_deferred_structured(conversation).model_dump(),
                    'external_data': {**create_payload['external_data'], _CLAIM: None},
                    REFUSAL_FIELD: wait.code,
                    TERMINAL_NO_DERIVED_EFFECTS_FIELD: True,
                },
                idempotent=True,
            )
            if created:
                refresh_folder_count(self._uid, create_payload.get('folder_id'))
        elif not conversation.own_key_refusal:
            show_without_notes(self._uid, conversation, wait.code, stored=ConversationStatus(conversation.status))
        return byok_refusal_http_exception(wait.code, wait.seconds)

    def run(self, notes: Callable[[], Answer]) -> Answer:
        try:
            answer = notes()
        except HTTPException as error:
            refusal = byok_failure_class_of(error)
            if not self._keys or refusal is None:
                raise
            seconds = own_key_pause.refuse(self._uid, self._keys, refusal, self._admission)
            raise byok_refusal_http_exception(refusal, seconds) from error
        # A discard can be decided without asking the provider, so it does not prove that the keys work.
        if self._keys and not (answer.discarded or answer.processing_deferred):
            own_key_pause.accept(self._uid, self._keys, self._admission)
        return answer
