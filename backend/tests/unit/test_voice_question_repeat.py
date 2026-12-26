"""A voice question sent again is the same question: one model call, one answer, counted once.

The upload can reach the server while its reply never reaches the phone, which then sends the
recording again. These tests drive ``POST /v2/voice-messages`` against the real question record on a
Firestore double that enforces transaction ordering.
"""

import base64
import hashlib
import io
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from functools import partial
from unittest.mock import AsyncMock, MagicMock

import pytest

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from fastapi import HTTPException

import database.llm_usage as real_llm_usage
import database.user_usage as real_user_usage
import database.voice_questions as record
from database.chat import decrypt_message_payload
from models.chat import Message
from models.voice_question import VoiceQuestionDeleted, VoiceQuestionLost, VoiceQuestionState
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_chat_stream_error_fallback import _cleanup, _make_client
from tests.unit.test_realtime_quota_counter import UID as QUOTA_UID, _Store
from tests.unit.test_voice_message_lead_agent import _Attempt

UID = 'test-uid'
QUESTION = 'question-0001'
AUDIO = b'\0' * 100
DIGEST = hashlib.sha256(AUDIO).hexdigest()
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)


def _saved(message_id, text='hi', sender='human'):
    return {
        'id': message_id,
        'text': text,
        'sender': sender,
        'type': 'text',
        'created_at': NOW,
        'data_protection_level': 'standard',
    }


class _Phone:
    """The app's side of the endpoint, with the server's collaborators reachable for the test."""

    def __init__(self, client, router, chat_utils, chat_db):
        self.client, self.router, self.chat_utils, self.chat_db = client, router, chat_utils, chat_db
        self.store = StrictFirestore()
        self.asked = []
        self.answer = 'the answer'
        self.error = None

    def rows(self, collection, uid=UID):
        return {k[-1]: v for k, v in self.store.rows.items() if k[:3] == ('users', uid, collection) and len(k) == 4}

    def messages(self, uid=UID):
        return sorted((m.sender.value, m.text) for m in self.read(uid))

    def read(self, uid=UID):
        """Stored messages, oldest first, decrypted as every reader does."""
        rows = [Message(**decrypt_message_payload(row, uid)) for row in self.rows('messages', uid).values()]
        return sorted(rows, key=lambda message: message.created_at)

    def clear_chat(self):
        for message_id in self.rows('messages'):
            del self.store.rows[('users', UID, 'messages', message_id)]

    def counted(self):
        calls = sys.modules['database.llm_usage'].record_chat_quota_question.call_args_list
        return len({call.kwargs['idempotency_key'] for call in calls})

    def send(self, question_id=QUESTION, audio=AUDIO, **data):
        if question_id:
            data['question_id'] = question_id
        response = self.client.post(
            '/v2/voice-messages',
            files=[('files', ('a.wav', io.BytesIO(audio), 'audio/wav'))],
            data={'language': 'en', **data},
        )
        if response.status_code != 200:
            return response.status_code
        return [tuple(frame.split(': ', 1)) for frame in response.text.split('\n\n') if frame]


def _names(frames):
    return [name for name, _ in frames]


def _payload(frame):
    return json.loads(base64.b64decode(frame[1]))


def _error(frames):
    [(name, payload)] = frames
    assert name == 'error'
    return json.loads(payload)['error']


@pytest.fixture
def phone():
    client, router, chat_utils, chat_db, saved = _make_client()
    try:
        phone = _Phone(client, router, chat_utils, chat_db)
        stub = sys.modules['database.voice_questions']
        for name in ('claim', 'release', 'store_question', 'store_answer'):
            setattr(stub, name, partial(getattr(record, name), firestore_client=phone.store))

        def get_message(uid, message_id):
            return next(((m, message_id) for m in phone.read(uid) if m.id == message_id), None)

        chat_db.get_message = get_message
        chat_db.get_messages = lambda uid, **_: [m.model_dump() for m in reversed(phone.read(uid))]
        router.TranscriptionAttempt = lambda **_: _Attempt()
        router.resolve_lead_agent = MagicMock(return_value=None)
        router.retrieve_file_paths = MagicMock(return_value=['/tmp/upload.wav'])
        router.decode_files_to_wav = MagicMock(return_value=['/tmp/decoded.wav'])
        chat_utils.transcribe_voice_message_segment = MagicMock(return_value=('what is next', 'en'))

        async def answer(uid, messages, *_args, **kwargs):
            phone.asked.append([m.text for m in messages])
            if phone.error:
                kwargs['callback_data']['error'] = 'provider down'
            kwargs['callback_data']['answer'] = phone.answer
            yield None

        chat_utils.execute_graph_chat_stream = answer
        yield phone
    finally:
        _cleanup(saved)


def test_a_repeat_gets_the_stored_answer_and_asks_nothing(phone):
    first = phone.send()
    again = phone.send()
    assert _names(first) == _names(again) == ['message', 'done']
    assert _payload(first[0])['id'] == _payload(again[0])['id']
    assert (_payload(first[1])['id'], _payload(first[1])['text']) == (_payload(again[1])['id'], 'the answer')
    assert phone.asked == [['what is next']]
    assert phone.messages() == [('ai', 'the answer'), ('human', 'what is next')]
    assert phone.counted() == 1
    phone.router.enforce_chat_quota.assert_called_once()
    phone.router.try_consume_budget.assert_called_once()


def test_while_the_first_send_is_on_it_a_second_only_waits(phone):
    record.claim(UID, QUESTION, DIGEST, firestore_client=phone.store)
    assert _error(phone.send()) == 'question_in_progress'
    assert phone.asked == []


def test_a_server_that_died_gives_the_question_up_after_the_lease(phone):
    now = datetime.now(timezone.utc)
    dead = record.claim(
        UID, QUESTION, DIGEST, now=now - record.LEASE - timedelta(seconds=1), firestore_client=phone.store
    )
    assert _names(phone.send()) == ['message', 'done']
    with pytest.raises(VoiceQuestionLost):
        record.store_question(dead, _saved(dead.message_id), firestore_client=phone.store)
    assert len(phone.messages()) == 2


def test_an_answer_that_broke_off_is_finished_by_the_repeat_past_the_limit(phone):
    class HungUp(BaseException):
        pass

    good = phone.chat_utils.execute_graph_chat_stream

    async def cut(*_args, **_kwargs):
        yield 'data: half an ans'
        raise HungUp()

    phone.chat_utils.execute_graph_chat_stream = cut
    with pytest.raises(BaseException):
        phone.send()
    assert phone.messages() == [('human', 'what is next')]
    assert phone.counted() == 1

    # That question was the last one of the month: a new one is refused, its own repeat is not.
    phone.chat_utils.execute_graph_chat_stream = good
    phone.router.enforce_chat_quota.side_effect = HTTPException(status_code=402, detail='limit')
    assert phone.send('question-0002') == 402
    assert _names(phone.send()) == ['message', 'done']
    assert phone.messages() == [('ai', 'the answer'), ('human', 'what is next')]
    assert phone.counted() == 1
    phone.chat_utils.transcribe_voice_message_segment.assert_called_once()


def test_a_question_refused_at_the_limit_can_be_asked_after_it(phone):
    phone.router.enforce_chat_quota.side_effect = HTTPException(status_code=402, detail='limit')
    assert phone.send() == 402
    phone.router.enforce_chat_quota.side_effect = None
    assert _names(phone.send()) == ['message', 'done']


def test_a_failure_reply_is_replaced_by_the_answer_to_the_repeat(phone):
    phone.error, phone.answer = True, 'Something went wrong'
    phone.send()
    assert phone.messages() == [('ai', 'Something went wrong'), ('human', 'what is next')]
    phone.error, phone.answer = None, 'the answer'
    assert _payload(phone.send()[1])['text'] == 'the answer'
    assert phone.messages() == [('ai', 'the answer'), ('human', 'what is next')]
    # The failure reply is not part of what the model is asked the second time.
    assert phone.asked[1] == ['what is next']
    assert phone.counted() == 1


def test_a_client_that_never_waits_cannot_ask_forever(phone):
    phone.error = True
    for _ in range(record.MAX_ATTEMPTS):
        phone.send()
    assert _error(phone.send()) == 'question_failed'
    assert len(phone.asked) == record.MAX_ATTEMPTS


def test_a_cleared_chat_stays_cleared(phone):
    phone.send()
    phone.clear_chat()
    assert _error(phone.send()) == 'question_deleted'
    assert phone.messages() == [] and len(phone.asked) == 1


def test_a_chat_cleared_while_answering_does_not_get_the_answer(phone):
    async def cleared_meanwhile(*_args, **kwargs):
        phone.clear_chat()
        kwargs['callback_data']['answer'] = 'too late'
        yield None

    phone.chat_utils.execute_graph_chat_stream = cleared_meanwhile
    frames = phone.send()
    assert _names(frames) == ['message', 'error'] and _error(frames[1:]) == 'question_deleted'
    assert phone.messages() == []
    assert _error(phone.send()) == 'question_deleted'


def test_new_questions_count_whatever_their_words_or_id(phone):
    phone.send()
    phone.send('question-0002')  # the same words and sound, asked again
    phone.send(QUESTION, audio=b'\1' * 100)  # an old id on another recording
    assert len(phone.asked) == 3
    assert phone.counted() == 3
    assert phone.router.enforce_chat_quota.call_count == 3


def test_the_same_id_from_another_account_is_another_question(phone):
    mine = record.claim(UID, QUESTION, DIGEST, firestore_client=phone.store)
    theirs = record.claim('other-uid', QUESTION, DIGEST, firestore_client=phone.store)
    assert mine.state is theirs.state is VoiceQuestionState.CLAIMED
    assert not {mine.message_id, mine.answer_id} & {theirs.message_id, theirs.answer_id}


def test_two_phones_on_one_account_each_ask_their_own_question(phone):
    first = phone.send('phone-one-question', audio=b'\1' * 100)
    second = phone.send('phone-two-question', audio=b'\2' * 100)
    assert _payload(first[0])['id'] != _payload(second[0])['id']
    assert len(phone.asked) == phone.counted() == 2
    assert _payload(phone.send('phone-one-question', audio=b'\1' * 100)[1])['id'] == _payload(first[1])['id']
    assert len(phone.asked) == phone.counted() == 2


@pytest.mark.parametrize('question_id', [None, 'short', 'has spaces in it', 'x' * 129])
def test_an_app_that_sends_no_usable_id_is_served_as_before(phone, question_id):
    phone.chat_db.add_message = MagicMock()
    for _ in range(2):
        assert _names(phone.send(question_id)) == ['message', 'done']
    assert len(phone.asked) == 2 and phone.counted() == 2
    assert phone.rows('voice_questions') == {}


def test_a_question_for_the_lead_agent_is_handed_over_once(phone):
    inbox = sys.modules['utils.voice_inbox']
    phone.router.resolve_lead_agent.return_value = inbox.LeadAgent('key-1', 'Hermes', None, None)
    sys.modules['database.voice_chat_wake'].publish_voice_inbox_message = AsyncMock(return_value=True)
    first, again = phone.send(source='pendant'), phone.send(source='pendant')
    assert _names(first) == _names(again) == ['message', 'routed']
    assert _payload(first[1]) == _payload(again[1])
    sys.modules['database.voice_chat_wake'].publish_voice_inbox_message.assert_awaited_once()
    assert phone.asked == [] and phone.counted() == 0


def test_silence_keeps_nothing_and_frees_the_question(phone):
    phone.chat_utils.transcribe_voice_message_segment.return_value = (None, None)
    assert _error(phone.send()) == 'no_speech'
    [row] = phone.rows('voice_questions').values()
    assert (row['status'], row['question_stored']) == ('failed', False)


def test_an_answer_needs_its_question_and_its_lease():
    store = StrictFirestore()
    asked = record.claim(UID, QUESTION, 'digest', firestore_client=store)
    with pytest.raises(VoiceQuestionDeleted):
        record.store_answer(asked, _saved(asked.answer_id, sender='ai'), firestore_client=store)
    record.store_question(asked, _saved(asked.message_id), firestore_client=store)
    record.release(asked, firestore_client=store)
    with pytest.raises(VoiceQuestionLost):
        record.store_answer(asked, _saved(asked.answer_id, sender='ai'), firestore_client=store)


def test_a_repeat_in_the_next_month_is_not_counted_again(monkeypatch):
    store, clock = _Store(), [datetime(2026, 8, 31, 23, 59, tzinfo=timezone.utc)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(real_llm_usage, 'datetime', Clock)
    monkeypatch.setattr(real_llm_usage, 'db', store)

    def month(when):
        return int(real_user_usage.get_monthly_chat_usage(QUOTA_UID, when, firestore_client=store)['questions'])

    asked = record.claim(QUOTA_UID, QUESTION, 'digest', firestore_client=StrictFirestore())
    key = f'v2_voice_messages:{asked.message_id}'
    assert real_llm_usage.record_chat_quota_question(QUOTA_UID, key, 'v2_voice_messages')
    clock[0] += timedelta(minutes=2)
    assert not real_llm_usage.record_chat_quota_question(QUOTA_UID, key, 'v2_voice_messages')
    assert month(clock[0] - timedelta(minutes=2)) == 1
    assert month(clock[0]) == 0
