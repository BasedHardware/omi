"""What a repeated voice question gets back. The record itself: ``database/voice_questions.py``."""

import base64
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import List, Optional

from fastapi import UploadFile

import database.chat as chat_db
from config.prerecorded_stt import TranscriptionOutcome
from database import voice_questions
from models.chat import Message, ResponseMessage
from models.voice_question import VoiceQuestion, VoiceQuestionState
from utils.stt.outcomes import bounded_provider

QUESTION_ID_DESCRIPTION = (
    "The app's own id for this question, fixed before its first send and kept for every resend. "
    "The same id with the same recording is the same question: once answered it gets that answer again, "
    "while it is being answered the error `question_in_progress`, once the user has deleted it "
    "`question_deleted`, and after too many broken attempts `question_failed`."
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


def replay_frames(question: VoiceQuestion) -> List[str]:
    """The stream for an upload whose question is being answered or already is."""
    if question.state is VoiceQuestionState.WORKING:
        return [IN_PROGRESS_FRAME]
    if question.state is VoiceQuestionState.EXHAUSTED:
        return [FAILED_FRAME]
    asked = chat_db.get_message(question.uid, question.message_id)
    if asked is None:
        return [DELETED_FRAME]
    if asked[0].routed_to_agent_key_id:
        return [message_frame(asked[0]), routed_frame(asked[0])]
    answer = chat_db.get_message(question.uid, question.answer_id)
    if answer is None:
        return [DELETED_FRAME]
    reply = ResponseMessage(**answer[0].model_dump(), ask_for_nps=False)
    return [message_frame(asked[0]), _encoded('done', reply.model_dump_json())]


@dataclass(frozen=True)
class OpenedQuestion:
    """``replay``: the whole stream, nothing to answer. ``stored``: saved by an earlier upload that broke off."""

    question: Optional[VoiceQuestion] = None
    stored: Optional[Message] = None
    replay: List[str] = field(default_factory=list)


def open_question(uid: str, question_id: Optional[str], files: List[UploadFile]) -> OpenedQuestion:
    """Whoever gets a ``question`` back holds its claim and must release it."""
    named = usable_question_id(question_id)
    if named is None:
        return OpenedQuestion()
    question = voice_questions.claim(uid, named, recording_digest(files))
    if question.state is not VoiceQuestionState.CLAIMED:
        return OpenedQuestion(replay=replay_frames(question))
    if not question.question_stored:
        return OpenedQuestion(question)
    try:
        stored = chat_db.get_message(uid, question.message_id)
    except BaseException:
        voice_questions.release(question)
        raise
    if stored is None:
        voice_questions.release(question)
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
