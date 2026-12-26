"""What a repeated voice question gets back. The record itself: ``database/voice_questions.py``."""

import base64
import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from typing import AsyncGenerator, List, Optional

from fastapi import UploadFile

import database.chat as chat_db
import database.conversations as conversations_db
from config.prerecorded_stt import TranscriptionOutcome
from database import voice_questions
from models.chat import Message, MessageConversation, ResponseMessage
from models.voice_question import VoiceQuestion, VoiceQuestionState
from utils.stt.outcomes import bounded_provider
from utils.voice_inbox import LeadAgent, hand_off_voice_prompt, resolve_agent

logger = logging.getLogger(__name__)

QUESTION_ID_DESCRIPTION = (
    "The app's own id for this question, fixed before its first send and kept for every resend. "
    "The same id with the same recording is the same question: once answered it gets that answer again, "
    "while it is being answered the error `question_in_progress`, once the user has deleted it "
    "`question_deleted`, and after too many broken attempts `question_failed`. A `done` message with "
    "`answer_failed: true` only says that answering failed: keep the recording and send it again."
)

_QUESTION_ID = re.compile(r'[A-Za-z0-9._-]{8,128}')


def _error(code: str, message: str, retryable: bool) -> str:
    # Apps read the code only when a message comes with it.
    return f"error: {json.dumps({'error': code, 'message': message, 'retryable': retryable})}\n\n"


# `error` codes of the voice stream. Only apps that send a question id receive them.
IN_PROGRESS_FRAME = _error('question_in_progress', 'This question is still being answered.', retryable=True)
DELETED_FRAME = _error('question_deleted', 'This question was deleted.', retryable=False)
FAILED_FRAME = _error('question_failed', 'This question could not be answered.', retryable=False)


def usable_question_id(question_id: Optional[str]) -> Optional[str]:
    """An id this server cannot use is treated like an app that sends none."""
    return question_id if question_id and _QUESTION_ID.fullmatch(question_id) else None


def recording_digest(files: List[UploadFile]) -> str:
    """What was said. File names are left out: they carry the time of the send."""
    digest = hashlib.sha256()
    for upload in files:
        while chunk := upload.file.read(1 << 20):
            digest.update(chunk)
        upload.file.seek(0)
    return digest.hexdigest()


def _encoded(name: str, payload: str) -> str:
    return f"{name}: {base64.b64encode(payload.encode()).decode()}\n\n"


def message_frame(message: Message) -> str:
    return _encoded('message', message.model_dump_json())


def routed_frame(message: Message) -> str:
    routed = {
        'agent_key_id': message.routed_to_agent_key_id,
        'agent_name': message.routed_to_agent_name,
        'message_id': message.id,
        'delivery_status': message.delivery_status,
    }
    return _encoded('routed', json.dumps(routed))


def answer_frame(answer: ResponseMessage, question: Optional[VoiceQuestion], *, failed: bool) -> str:
    """The `done` frame. ``failed``: its text is no answer, which an app that named its question is told."""
    payload = answer.model_dump(mode='json')
    if failed and question:
        payload['answer_failed'] = True
    return _encoded('done', json.dumps(payload))


@dataclass(frozen=True)
class OpenedQuestion:
    """``replay``: the whole stream, nothing to answer. ``stored``: saved by an earlier upload that broke off.
    ``undelivered_to``: the Lead Agent that has not received the replayed question yet."""

    question: Optional[VoiceQuestion] = None
    stored: Optional[Message] = None
    replay: List[str] = field(default_factory=list)
    undelivered_to: Optional[LeadAgent] = None

    async def replay_stream(self, uid: str) -> AsyncGenerator[str, None]:
        asked = self.stored
        if asked and self.undelivered_to:
            # Before the first yield: a client that hangs up must not cancel the hand-off.
            await hand_off_voice_prompt(uid, self.undelivered_to, asked.id, asked.text, asked.created_at)
        for frame in self.replay:
            yield frame


def _replay(question: VoiceQuestion) -> OpenedQuestion:
    """The stream for an upload whose question is being answered or already is."""
    if question.state is VoiceQuestionState.WORKING:
        return OpenedQuestion(replay=[IN_PROGRESS_FRAME])
    if question.state is VoiceQuestionState.EXHAUSTED:
        return OpenedQuestion(replay=[FAILED_FRAME])
    found = chat_db.get_message(question.uid, question.message_id)
    if found is None:
        return OpenedQuestion(replay=[DELETED_FRAME])
    asked = found[0]
    if asked.routed_to_agent_key_id:
        pending = asked.delivery_status == 'pending'
        agent = resolve_agent(question.uid, asked.routed_to_agent_key_id) if pending else None
        return OpenedQuestion(stored=asked, replay=[message_frame(asked), routed_frame(asked)], undelivered_to=agent)
    answer = chat_db.get_message(question.uid, question.answer_id)
    if answer is None:
        return OpenedQuestion(replay=[DELETED_FRAME])
    reply = ResponseMessage(**answer[0].model_dump(), ask_for_nps=False)
    if reply.memories_id:
        cards = conversations_db.get_conversations_by_id_without_photos(question.uid, reply.memories_id[:5])
        reply.memories = MessageConversation.safe_build_many(cards)
    return OpenedQuestion(replay=[message_frame(asked), answer_frame(reply, question, failed=False)])


def release_question(question: Optional[VoiceQuestion], *, hung_up: bool = False) -> None:
    """Give the claim back. A failure here only delays the next upload until the lease ends, so it
    must not replace what the request was about to say, such as a refusal at the limit."""
    if question is None:
        return
    try:
        voice_questions.release(question, hung_up=hung_up)
    except Exception as error:
        logger.error('voice question release failed uid=%s: %s', question.uid, type(error).__name__)


def open_question(uid: str, question_id: Optional[str], files: List[UploadFile]) -> OpenedQuestion:
    """Whoever gets a ``question`` back holds its claim and must release it."""
    named = usable_question_id(question_id)
    if named is None:
        return OpenedQuestion()
    question = voice_questions.claim(uid, named, recording_digest(files))
    if question.state is not VoiceQuestionState.CLAIMED:
        return _replay(question)
    if not question.question_stored:
        return OpenedQuestion(question)
    try:
        stored = chat_db.get_message(uid, question.message_id)
    except BaseException:
        release_question(question)
        raise
    if stored is None:
        release_question(question)
        return OpenedQuestion(replay=[DELETED_FRAME])
    return OpenedQuestion(question, stored[0])


def no_speech_frame(provider: str) -> str:
    no_speech = {
        'error': 'no_speech',
        'outcome': TranscriptionOutcome.EXPECTED_SILENCE.value,
        'provider': bounded_provider(provider),
        'retryable': True,
        'message': 'No speech was detected.',
    }
    return f"error: {json.dumps(no_speech, separators=(',', ':'))}\n\n"
