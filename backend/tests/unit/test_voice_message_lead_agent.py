"""``POST /v2/voice-messages`` with ``source=pendant`` goes to the Lead Agent, never to Omi's model."""

import asyncio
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


def _run_in_background(coroutine, *, name, finish_on_shutdown):
    assert finish_on_shutdown  # A deploy must not lose a press or its line in the chat.
    return asyncio.get_running_loop().create_task(coroutine, name=name)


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
        voice_inbox.deliver_voice_prompt = AsyncMock()
        voice_inbox.start_background_task = _run_in_background
        handoff = sys.modules['utils.agent_handoff']
        handoff.start_background_task = _run_in_background
        handoff.tool_enabled = lambda _uid: True
        _delivery(status='delivered')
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


def _delivery(*, status, error=None):
    """What the message row says once the agent was asked."""
    voice_inbox_db = sys.modules['database.voice_inbox']
    voice_inbox_db.delivery_state = MagicMock(return_value=voice_inbox_db.DeliveryState(status, error))


def test_pendant_prompt_is_saved_and_handed_off_without_the_llm(voice):
    post, router_module, chat_utils, chat_db, wake, voice_inbox, llm_calls = voice
    frames = post(source='pendant')

    assert [name for name, _ in frames] == ['message', 'routed']
    message, routed = (_decode(payload) for _, payload in frames)
    parsed_message = Message.model_validate(message)
    assert parsed_message.routed_to_agent_key_id == 'key-1'
    assert message['text'] == 'hello agent'
    assert (message['routed_to_agent_key_id'], message['routed_to_agent_name']) == ('key-1', 'Hermes')
    assert (message['delivery_status'], message.get('delivered_at')) == ('pending', None)
    reply = routed.pop('reply')
    assert routed == {
        'agent_key_id': 'key-1',
        'agent_name': 'Hermes',
        'message_id': message['id'],
        'delivery_status': 'delivered',
        'delivery_error': None,
    }
    assert (reply['sender'], reply['text']) == ('ai', 'Sent to Hermes')
    assert reply['content_blocks'][0]['messageId'] == message['id']

    pressed, line = chat_db.add_message.call_args_list
    assert pressed.args[1]['routed_to_agent_key_id'] == 'key-1'
    assert pressed.kwargs == {'voice_upload': True, 'document_id': message['id']}
    assert line.args[1]['id'] == line.kwargs['document_id'] == reply['id']
    wake.publish_voice_message.assert_awaited_once_with('test-uid', message['id'])
    wake.publish_voice_inbox_message.assert_awaited_once_with('test-uid', 'key-1', message['id'])
    assert voice_inbox.deliver_voice_prompt.call_args.args[2:4] == (message['id'], 'hello agent')

    push = chat_utils.send_client_displayed_notification_async
    push.assert_awaited_once()
    assert push.await_args.args[2] == 'Sent to Hermes'

    assert llm_calls == []
    router_module.enforce_chat_quota.assert_not_called()
    router_module.llm_usage_db.record_chat_quota_question.assert_not_called()
    router_module.try_consume_budget.assert_called_once()


def test_a_press_the_agent_did_not_take_says_so_and_has_no_second_push(voice):
    post, _, chat_utils, _, _, _, _ = voice
    _delivery(status='pending', error='limit')
    routed = _decode(post(source='pendant')[1][1])
    assert (routed['delivery_status'], routed['delivery_error']) == ('pending', 'limit')
    assert routed['reply']['text'] == 'Hermes is at its limit'
    chat_utils.send_client_displayed_notification_async.assert_not_awaited()


def test_outside_the_rollout_the_press_goes_out_and_the_chat_says_nothing(voice):
    post, _, chat_utils, chat_db, wake, _, _ = voice
    sys.modules['utils.agent_handoff'].tool_enabled = lambda _uid: False
    routed = _decode(post(source='pendant')[1][1])
    assert routed['delivery_status'] == 'pending' and 'reply' not in routed
    assert chat_db.add_message.call_count == 1  # Only the person's words.
    wake.publish_voice_inbox_message.assert_awaited_once()
    chat_utils.send_client_displayed_notification_async.assert_not_awaited()


def test_a_slow_agent_does_not_hold_the_app(voice):
    post, _, _, _, _, voice_inbox, _ = voice
    sys.modules['utils.agent_handoff'].WAIT_SECONDS = 0.01

    async def slow(*_args):
        await asyncio.sleep(0.2)

    voice_inbox.deliver_voice_prompt = slow
    routed = _decode(post(source='pendant')[1][1])
    assert routed['delivery_status'] == 'pending' and 'reply' not in routed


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
    chat_db.add_message.side_effect = [TimeoutError, None, None]
    frames = post(source='pendant')
    assert [name for name, _ in frames] == ['message', 'routed']
    writes = [(write.kwargs['document_id'], write.args[1]['id']) for write in chat_db.add_message.call_args_list[:2]]
    assert writes == [(_decode(frames[0][1])['id'],) * 2] * 2  # Its own id, so no second question.
    wake.publish_voice_inbox_message.assert_awaited_once()


def test_a_question_that_cannot_be_saved_is_no_failure_of_the_recognition(voice):
    post, router_module, _, chat_db, wake, _, _ = voice
    attempt = MagicMock(finished=False)
    attempt.finish.side_effect = lambda _outcome: setattr(attempt, 'finished', True)
    router_module.TranscriptionAttempt = lambda **_: attempt
    router_module.settle_reserved_duration.reset_mock()
    chat_db.add_message.side_effect = TimeoutError
    [(name, payload)] = post(source='pendant')
    assert name == 'error' and json.loads(payload)['error'] == 'stt_upstream_error'
    attempt.finish.assert_called_once_with(router_module.TranscriptionOutcome.SUCCESS)
    router_module.settle_reserved_duration.assert_called_once()
    wake.publish_voice_inbox_message.assert_not_awaited()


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
