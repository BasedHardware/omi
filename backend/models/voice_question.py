"""A spoken question the app named before sending it (``database/voice_questions.py`` keeps its record)."""

import uuid
from dataclasses import dataclass
from enum import Enum


class VoiceQuestionState(str, Enum):
    CLAIMED = 'claimed'
    WORKING = 'working'
    ANSWERED = 'answered'
    EXHAUSTED = 'exhausted'


class VoiceQuestionLost(Exception):
    """Another request owns this question now, so this one may not store anything."""


class VoiceQuestionDeleted(Exception):
    """The user deleted the question from the chat, so its answer must not appear."""


@dataclass(frozen=True)
class VoiceQuestion:
    uid: str
    key: str
    state: VoiceQuestionState
    lease: str
    question_stored: bool

    @property
    def message_id(self) -> str:
        return self._message_id('question')

    @property
    def answer_id(self) -> str:
        return self._message_id('answer')

    def _message_id(self, part: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f'omi-voice-question:{self.uid}:{self.key}:{part}'))
