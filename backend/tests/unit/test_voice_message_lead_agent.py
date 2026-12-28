"""``POST /v2/voice-messages`` with ``source=pendant`` goes to the Lead Agent, never to Omi's model."""

import base64
import io
import json
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

from models.chat import Message
from tests.unit.test_chat_stream_error_fallback import _cleanup, _make_client


class _Attempt:
    finished = False

    def finish(self, _outcome):
        self.finished = True


@pytest.fixture
def voice():
    client, router_module, chat_utils, chat_db, saved = _make_client()
    try:
        voice_inbox = sys.modules['utils.voice_inbox']
        agent = voice_inbox.LeadAgent('key-1', 'Hermes', 'https://agent.example.com/omi', 'whsec_x')
        router_module.resolve_lead_agent = MagicMock(return_value=agent)
        router_module.retrieve_file_paths = MagicMock(return_value=['/tmp/upload.wav'])
        router_module.decode_files_to_wav = MagicMock(return_value=['/tmp/decoded.wav'])
        chat_db.add_message = MagicMock()
        router_module.TranscriptionAttempt = lambda **_: _Attempt()
        wake = sys.modules['database.voice_chat_wake']
        wake.publish_voice_inbox_message = AsyncMock(return_value=True)
        chat_utils.transcribe_voice_message_segment = MagicMock(return_value=('hello agent', 'en'))
        voice_inbox.deliver_voice_prompt = MagicMock(return_value='delivery')
        voice_inbox.start_background_task = MagicMock()
        llm_calls = []

        async def omi_answer(*args, **kwargs):
            llm_calls.append(args)
            kwargs['callback_data']['answer'] = 'omi answer'
            yield None

        chat_utils.execute_graph_chat_stream = omi_answer

        def post(**data):
            response = client.post(
                '/v2/voice-messages',
                files=[('files', ('a.wav', io.BytesIO(b'\0' * 100), 'audio/wav'))],
                data={'language': 'en', **data},
            )
            assert response.status_code == 200
            return [tuple(frame.split(': ', 1)) for frame in response.text.split('\n\n') if frame]

        yield post, router_module, chat_utils, chat_db, wake, voice_inbox, llm_calls
    finally:
        _cleanup(saved)


def _decode(payload):
    return json.loads(base64.b64decode(payload))


def test_pendant_prompt_is_saved_and_handed_off_without_the_llm(voice):
    post, router_module, _, chat_db, wake, voice_inbox, llm_calls = voice
    frames = post(source='pendant')

    assert [name for name, _ in frames] == ['message', 'routed']
    message, routed = (_decode(payload) for _, payload in frames)
    parsed_message = Message.model_validate(message)
    assert parsed_message.routed_to_agent_key_id == 'key-1'
    assert message['text'] == 'hello agent'
    assert (message['routed_to_agent_key_id'], message['routed_to_agent_name']) == ('key-1', 'Hermes')
    assert (message['delivery_status'], message.get('delivered_at')) == ('pending', None)
    assert routed == {
        'agent_key_id': 'key-1',
        'agent_name': 'Hermes',
        'message_id': message['id'],
        'delivery_status': 'pending',
    }

    [write] = chat_db.add_message.call_args_list
    assert write.args[1]['routed_to_agent_key_id'] == 'key-1'
    assert write.kwargs == {'voice_upload': True, 'document_id': message['id']}
    wake.publish_voice_message.assert_awaited_once_with('test-uid', message['id'])
    wake.publish_voice_inbox_message.assert_awaited_once_with('test-uid', 'key-1', message['id'])
    assert voice_inbox.deliver_voice_prompt.call_args.args[2:4] == (message['id'], 'hello agent')
    voice_inbox.start_background_task.assert_called_once_with(
        'delivery', name='voice_inbox:webhook', finish_on_shutdown=True
    )

    assert llm_calls == []
    router_module.enforce_chat_quota.assert_not_called()
    router_module.llm_usage_db.record_chat_quota_question.assert_not_called()
    router_module.try_consume_budget.assert_called_once()


def test_silent_pendant_prompt_saves_and_sends_nothing(voice):
    post, _, chat_utils, chat_db, wake, _, llm_calls = voice
    chat_utils.transcribe_voice_message_segment.return_value = (None, None)
    [(name, payload)] = post(source='pendant')
    assert name == 'error' and json.loads(payload)['error'] == 'no_speech'
    chat_db.add_message.assert_not_called()
    wake.publish_voice_inbox_message.assert_not_awaited()
    assert llm_calls == []


def test_a_question_whose_saving_got_no_answer_is_saved_and_sent_once(voice):
    """It was saved, yet the person was asked to repeat it, and the agent had both."""
    post, _, _, chat_db, wake, _, _ = voice
    chat_db.add_message.side_effect = [TimeoutError, None]
    frames = post(source='pendant')
    assert [name for name, _ in frames] == ['message', 'routed']
    writes = [(write.kwargs['document_id'], write.args[1]['id']) for write in chat_db.add_message.call_args_list]
    assert writes == [(_decode(frames[0][1])['id'],) * 2] * 2  # Its own id, so no second question.
    wake.publish_voice_inbox_message.assert_awaited_once()


def test_a_question_that_cannot_be_saved_is_no_failure_of_the_recognition(voice):
    post, router_module, _, chat_db, _, voice_inbox, _ = voice
    attempt = MagicMock(finished=False)
    attempt.finish.side_effect = lambda _outcome: setattr(attempt, 'finished', True)
    router_module.TranscriptionAttempt = lambda **_: attempt
    router_module.settle_reserved_duration.reset_mock()
    chat_db.add_message.side_effect = TimeoutError
    [(name, payload)] = post(source='pendant')
    assert name == 'error' and json.loads(payload)['error'] == 'stt_upstream_error'
    attempt.finish.assert_called_once_with(router_module.TranscriptionOutcome.SUCCESS)
    router_module.settle_reserved_duration.assert_called_once()
    voice_inbox.start_background_task.assert_not_called()


@pytest.mark.parametrize('data, has_lead', [({}, True), ({'source': 'app'}, True), ({'source': 'pendant'}, False)])
def test_other_uploads_still_get_the_omi_answer(voice, data, has_lead):
    post, router_module, _, chat_db, wake, _, llm_calls = voice
    if not has_lead:
        router_module.resolve_lead_agent.return_value = None
    frames = post(**data)
    assert [name for name, _ in frames] == ['message', 'done']
    assert 'routed_to_agent_key_id' not in _decode(frames[0][1])
    assert len(llm_calls) == 1
    router_module.enforce_chat_quota.assert_called_once()
    router_module.llm_usage_db.record_chat_quota_question.assert_called_once()
    wake.publish_voice_inbox_message.assert_not_awaited()
    question = chat_db.add_message.call_args_list[0]
    assert question.kwargs == {'voice_upload': True, 'document_id': question.args[1]['id']}
