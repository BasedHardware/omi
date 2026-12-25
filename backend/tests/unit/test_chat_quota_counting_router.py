"""Router tests for explicit backend chat quota question counting."""

import base64
import io
import json
import sys
from types import ModuleType
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from starlette.responses import Response

from tests.unit import _chat_router_test_harness as harness
from tests.unit._chat_router_test_harness import BACKEND_DIR


def _make_chat_client():
    saved = {k: v for k, v in sys.modules.items()}

    harness.install_package('models', BACKEND_DIR / 'models')
    harness.install_package('database', BACKEND_DIR / 'database')
    harness.install_package('utils', BACKEND_DIR / 'utils')
    harness.install_package('utils.other', BACKEND_DIR / 'utils' / 'other')
    harness.install_package('utils.sync', BACKEND_DIR / 'utils' / 'sync')
    harness.install_package('utils.stt', BACKEND_DIR / 'utils' / 'stt')
    harness.install_package('utils.llm', BACKEND_DIR / 'utils' / 'llm')
    harness.install_package('utils.retrieval', BACKEND_DIR / 'utils' / 'retrieval')

    # This suite stubs database.* modules as MagicMock (auto-attribute) exactly
    # as the original harness did; utils.* stubs are forced to ModuleType inside
    # wire_common_stubs.
    harness.wire_common_stubs(harness.install_module)

    harness.install_module('models.app')

    # Stub utils.chat entirely -- this suite exercises the real routers.chat only.
    chat_utils = harness.install_module('utils.chat', ModuleType('utils.chat'))
    chat_utils.acquire_chat_session = MagicMock()
    chat_utils.emit_stream_error_fallback = MagicMock()
    chat_utils.initial_message_util = MagicMock()
    chat_utils.process_voice_message_segment = MagicMock()
    chat_utils.resolve_voice_message_language = MagicMock(return_value='en')
    chat_utils.transcribe_voice_message_segment = MagicMock()
    chat_utils.transcribe_pcm_bytes = MagicMock()

    async def default_voice_stream(*args, **kwargs):
        if False:
            yield None

    chat_utils.process_voice_message_segment_stream = MagicMock(side_effect=default_voice_stream)

    graph = harness.install_module('utils.retrieval.graph', ModuleType('utils.retrieval.graph'))

    async def fake_execute_chat_stream(*args, **kwargs):
        kwargs['callback_data']['answer'] = 'hello back'
        yield ''

    graph.execute_chat_stream = fake_execute_chat_stream
    graph.execute_graph_chat = MagicMock()

    sys.modules.pop('utils.chat_session_target', None)
    sys.modules.pop('routers.chat', None)
    module = harness.load_real_module('routers.chat', BACKEND_DIR / 'routers' / 'chat.py')

    app = FastAPI()
    app.include_router(module.router)
    client = TestClient(app)
    return client, module, saved


def _cleanup(saved):
    harness.cleanup(saved)


def test_v2_messages_records_quota_question_after_human_message_persisted(chat_environment):
    client, module, saved = chat_environment
    try:
        with patch.object(module.uuid, 'uuid4', side_effect=['human-msg-id', 'ai-msg-id']):
            response = client.post(
                '/v2/messages',
                json={'text': 'hello', 'file_ids': []},
                headers={'X-App-Platform': 'ios'},
            )

        assert response.status_code == 200
        module.llm_usage_db.record_chat_quota_question.assert_called_once_with(
            'test-uid',
            idempotency_key='v2_messages:human-msg-id',
            source='v2_messages',
            message_id='human-msg-id',
            chat_session_id=None,
            platform='ios',
        )
        first_message = module.chat_db.add_message.call_args_list[0].args[1]
        assert first_message['id'] == 'human-msg-id'
        assert first_message['sender'] == 'human'
    finally:
        _cleanup(saved)


def test_v2_messages_quota_exceeded_reply_does_not_record_quota_question(chat_environment):
    client, module, saved = chat_environment
    try:
        quota_detail = {
            'error': 'quota_exceeded',
            'plan': 'Free',
            'unit': 'questions',
            'used': 30,
            'limit': 30,
        }
        module.enforce_chat_quota.side_effect = module.HTTPException(status_code=402, detail=quota_detail)

        response = client.post(
            '/v2/messages',
            json={'text': 'hello', 'file_ids': []},
            headers={'X-App-Platform': 'ios'},
        )

        assert response.status_code == 200
        assert 'done: ' in response.text
        module.llm_usage_db.record_chat_quota_question.assert_not_called()
    finally:
        _cleanup(saved)


def test_v2_messages_fails_closed_when_quota_accounting_write_fails(chat_environment):
    """A Firestore/outage failure recording the Free-plan counter must not start the LLM,
    must not persist the human turn (retry would otherwise orphan copies), and must emit an
    SSE ``done:`` frame mobile can render — not a bare HTTP 503."""
    client, module, saved = chat_environment
    try:
        stream_calls = {'n': 0}

        async def tracking_stream(*args, **kwargs):
            stream_calls['n'] += 1
            kwargs['callback_data']['answer'] = 'should not run'
            yield ''

        sys.modules['utils.chat_turn'].execute_chat_stream = tracking_stream
        module.llm_usage_db.record_chat_quota_question.side_effect = RuntimeError('firestore unavailable')

        response = client.post(
            '/v2/messages',
            json={'text': 'hello', 'file_ids': []},
            headers={'X-App-Platform': 'ios'},
        )

        assert response.status_code == 200
        assert 'done: ' in response.text
        assert stream_calls['n'] == 0
        module.llm_executor.submit.assert_not_called()
        module.chat_db.add_message.assert_not_called()
        module.chat_db.add_message_to_chat_session.assert_not_called()
    finally:
        _cleanup(saved)


def test_v2_messages_records_success_when_the_terminal_sse_frame_is_yielded(chat_environment):
    client, module, saved = chat_environment
    try:
        response = client.post(
            '/v2/messages',
            json={'text': 'hello', 'file_ids': []},
            headers={'X-App-Platform': 'ios'},
        )

        assert response.status_code == 200
        assert 'done: ' in response.text
        assert len(module.JourneyAttempt.instances) == 1
        assert module.JourneyAttempt.instances[0].journey == 'chat_response'
        assert module.JourneyAttempt.instances[0].outcomes == ['success']
        assert len(module.JourneyAttempt.instances[0].outcomes) == 1
        assert len(module.ClientJourneyAttempt.instances) == 1
        attempt = module.ClientJourneyAttempt.instances[0]
        assert (attempt.journey, attempt.client_kind, attempt.outcome) == ('mobile_chat', 'mobile_ios', 'success')
        assert attempt.issue_class is None
    finally:
        _cleanup(saved)


def test_v2_messages_does_not_accept_an_unconsumed_chat_response_stream(chat_environment, monkeypatch):
    client, module, saved = chat_environment
    captured_streams = []
    run_chat_turn = module.run_chat_turn

    def capture_without_consuming(*args, **kwargs):
        captured_streams.append(run_chat_turn(*args, **kwargs))
        return Response(status_code=204)

    monkeypatch.setattr(module, 'run_chat_turn', capture_without_consuming)
    try:
        response = client.post('/v2/messages', json={'text': 'hello', 'file_ids': []})
        assert response.status_code == 204
        assert len(captured_streams) == 1
        assert module.JourneyAttempt.instances == []
    finally:
        _cleanup(saved)


def test_v2_messages_answers_when_timezone_setup_raises(chat_environment):
    client, module, saved = chat_environment
    module.notification_db.sync_user_time_zone_from_client.side_effect = RuntimeError('timezone lookup failed')
    try:
        # Time-zone sync is best-effort: the open stream still answers with done:.
        response = client.post('/v2/messages', json={'text': 'hello', 'file_ids': [], 'time_zone': 'UTC'})

        assert response.status_code == 200
        assert 'done: ' in response.text
        assert len(module.JourneyAttempt.instances) == 1
        attempt = module.JourneyAttempt.instances[0]
        assert attempt.journey == 'chat_response'
        assert attempt.outcomes == ['success']
    finally:
        _cleanup(saved)


def test_v2_messages_records_post_2xx_error_frame_as_mobile_chat_failure(chat_environment):
    client, module, saved = chat_environment
    try:

        async def in_band_failure(*_args, **kwargs):
            kwargs['callback_data']['error'] = 'upstream_failure'
            kwargs['callback_data']['answer'] = 'Unable to complete the response. Please try again.'
            yield 'error: Unable to complete the response. Please try again.'
            yield None

        sys.modules['utils.chat_turn'].execute_chat_stream = in_band_failure
        response = client.post(
            '/v2/messages',
            json={'text': 'hello', 'file_ids': []},
            headers={'X-App-Platform': 'android'},
        )

        assert response.status_code == 200
        assert 'error: Unable to complete the response.' in response.text
        assert 'done: ' in response.text
        attempt = module.ClientJourneyAttempt.instances[0]
        assert (attempt.journey, attempt.client_kind, attempt.outcome) == ('mobile_chat', 'mobile_android', 'failure')
        assert attempt.issue_class == 'provider_error'
    finally:
        _cleanup(saved)


def test_v2_messages_records_failure_when_the_production_stream_errors(chat_environment):
    client, module, saved = chat_environment
    try:

        async def failing_stream(*_args, **_kwargs):
            raise RuntimeError('provider unavailable')
            yield ''

        sys.modules['utils.chat_turn'].execute_chat_stream = failing_stream

        with pytest.raises(RuntimeError, match='provider unavailable'):
            client.post('/v2/messages', json={'text': 'hello', 'file_ids': []})

        assert len(module.JourneyAttempt.instances) == 1
        assert module.JourneyAttempt.instances[0].outcomes == ['failure']
    finally:
        _cleanup(saved)


def test_v2_voice_messages_records_quota_question_from_visible_message_chunk(chat_environment):
    client, module, saved = chat_environment
    try:
        human_message = module.Message(
            id='voice-human-msg-id',
            text='voice hello',
            created_at=module.datetime.now(module.timezone.utc),
            sender='human',
            type='text',
            chat_session_id='voice-session-id',
        )
        encoded = base64.b64encode(bytes(human_message.model_dump_json(), 'utf-8')).decode('utf-8')

        async def fake_voice_stream(*args, **kwargs):
            yield f'message: {encoded}\n\n'
            yield 'done: e30=\n\n'

        with patch.object(module, 'retrieve_file_paths', return_value=['/tmp/upload.wav']):
            with patch.object(module, 'decode_files_to_wav', return_value=['/tmp/decoded.wav']):
                with patch.object(module, 'process_voice_message_segment_stream', side_effect=fake_voice_stream):
                    response = client.post(
                        '/v2/voice-messages',
                        files=[('files', ('test.wav', io.BytesIO(b'\x00' * 100), 'audio/wav'))],
                        headers={'X-App-Platform': 'ios'},
                    )

        assert response.status_code == 200
        module.llm_usage_db.record_chat_quota_question.assert_called_once_with(
            'test-uid',
            idempotency_key='v2_voice_messages:voice-human-msg-id',
            source='v2_voice_messages',
            message_id='voice-human-msg-id',
            chat_session_id='voice-session-id',
            platform='ios',
        )
    finally:
        _cleanup(saved)


def test_v2_voice_messages_without_visible_message_does_not_record_quota_question(chat_environment):
    client, module, saved = chat_environment
    try:

        async def fake_voice_stream(*args, **kwargs):
            yield 'done: e30=\n\n'

        with patch.object(module, 'retrieve_file_paths', return_value=['/tmp/upload.wav']):
            with patch.object(module, 'decode_files_to_wav', return_value=['/tmp/decoded.wav']):
                with patch.object(module, 'process_voice_message_segment_stream', side_effect=fake_voice_stream):
                    response = client.post(
                        '/v2/voice-messages',
                        files=[('files', ('test.wav', io.BytesIO(b'\x00' * 100), 'audio/wav'))],
                        headers={'X-App-Platform': 'ios'},
                    )

        assert response.status_code == 200
        module.llm_usage_db.record_chat_quota_question.assert_not_called()
    finally:
        _cleanup(saved)


def test_v2_voice_messages_silence_emits_typed_no_speech_frame(chat_environment):
    client, module, saved = chat_environment
    try:
        attempt = MagicMock(finished=False)

        def finish(outcome):
            attempt.finished = True
            attempt.outcome = outcome

        attempt.finish.side_effect = finish

        async def silent_voice_stream(*args, **kwargs):
            if False:
                yield ''

        with patch.object(module, 'TranscriptionAttempt', return_value=attempt):
            with patch.object(module, 'retrieve_file_paths', return_value=['/tmp/upload.wav']):
                with patch.object(module, 'decode_files_to_wav', return_value=['/tmp/decoded.wav']):
                    with patch.object(module, 'process_voice_message_segment_stream', side_effect=silent_voice_stream):
                        response = client.post(
                            '/v2/voice-messages',
                            files=[('files', ('test.wav', io.BytesIO(b'\x00' * 100), 'audio/wav'))],
                            headers={'X-App-Platform': 'ios'},
                        )

        assert response.status_code == 200
        assert response.text == (
            'error: {"error":"no_speech","outcome":"expected_silence",'
            '"provider":"parakeet","retryable":true,"message":"No speech was detected."}\n\n'
        )
        module.llm_usage_db.record_chat_quota_question.assert_not_called()
        assert attempt.outcome == module.TranscriptionOutcome.EXPECTED_SILENCE
    finally:
        _cleanup(saved)


def test_v2_voice_messages_answer_failure_after_message_ends_with_error_frame(chat_environment):
    client, module, saved = chat_environment
    try:
        attempt = MagicMock(finished=False)

        def finish(outcome):
            attempt.finished = True
            attempt.outcome = outcome

        attempt.finish.side_effect = finish

        async def failing_voice_stream(*args, **kwargs):
            yield 'message: not-base64\n\n'
            raise RuntimeError('answer stage failed')

        with patch.object(module, 'TranscriptionAttempt', return_value=attempt):
            with patch.object(module, 'retrieve_file_paths', return_value=['/tmp/upload.wav']):
                with patch.object(module, 'decode_files_to_wav', return_value=['/tmp/decoded.wav']):
                    with patch.object(module, 'process_voice_message_segment_stream', side_effect=failing_voice_stream):
                        response = client.post(
                            '/v2/voice-messages',
                            files=[('files', ('test.wav', io.BytesIO(b'\x00' * 100), 'audio/wav'))],
                            headers={'X-App-Platform': 'ios'},
                        )

        assert response.status_code == 200
        frames = response.text.split('\n\n')
        assert frames[0] == 'message: not-base64'
        assert frames[1].startswith('error: {')
        assert 'answer stage failed' not in response.text
        assert attempt.finish.call_count == 1
        assert attempt.outcome == module.TranscriptionOutcome.SUCCESS
    finally:
        _cleanup(saved)


def test_voice_message_multipart_decode_failure_is_typed_and_cleans_staged_input(chat_environment):
    """Corrupt upload decoding must not bypass the semantic error boundary."""
    client, module, saved = chat_environment
    try:
        cleanup = MagicMock()
        with patch.object(module, 'retrieve_file_paths', return_value=['/tmp/test-uid_input.opus']):
            with patch.object(module, 'decode_files_to_wav', side_effect=module.HTTPException(400, 'invalid opus')):
                with patch.object(module, '_cleanup_temp_voice_wavs', cleanup):
                    response = client.post(
                        '/v2/voice-message/transcribe',
                        files=[('files', ('corrupt.opus', io.BytesIO(b'not-opus'), 'audio/ogg'))],
                        headers={'X-App-Platform': 'ios'},
                    )

        assert response.status_code == 400
        assert response.json()['detail'] == {
            'error': 'stt_invalid_input',
            'outcome': 'invalid_input',
            'provider': 'parakeet',
            'retryable': False,
            'message': 'The audio input is invalid.',
        }
        cleanup.assert_called_once_with(['/tmp/test-uid_input.opus'], 'test-uid')
    finally:
        _cleanup(saved)


def test_voice_message_sse_decode_failure_is_typed_and_cleans_staged_input(chat_environment):
    """The chat SSE upload path shares the same safe preprocessing boundary."""
    client, module, saved = chat_environment
    try:
        cleanup = MagicMock()
        with patch.object(module, 'retrieve_file_paths', return_value=['/tmp/test-uid_stream.opus']):
            with patch.object(module, 'decode_files_to_wav', side_effect=module.HTTPException(400, 'invalid opus')):
                with patch.object(module, '_cleanup_temp_voice_wavs', cleanup):
                    response = client.post(
                        '/v2/voice-messages',
                        files=[('files', ('corrupt.opus', io.BytesIO(b'not-opus'), 'audio/ogg'))],
                        headers={'X-App-Platform': 'ios'},
                    )

        assert response.status_code == 400
        assert response.json()['detail']['outcome'] == 'invalid_input'
        assert response.json()['detail']['retryable'] is False
        cleanup.assert_called_once_with(['/tmp/test-uid_stream.opus'], 'test-uid')
    finally:
        _cleanup(saved)


_QUOTA_DETAIL = {
    'error': 'quota_exceeded',
    'plan': 'Free',
    'unit': 'questions',
    'used': 30,
    'limit': 30,
}

_QUOTA_ERROR_FRAME = 'error: {"error":"quota_exceeded","message":"quota_exceeded"}'
_ACCOUNTING_ERROR_FRAME = 'error: {"error":"server_error","message":"quota_accounting_unavailable"}'
_PROTOCOL_HEADER = {'X-Omi-Chat-Failure-Protocol': '1'}


def _post_message(client, **headers):
    return client.post(
        '/v2/messages',
        json={'text': 'hello', 'file_ids': []},
        headers={'X-App-Platform': 'ios', **headers},
    )


def test_quota_exceeded_emits_typed_error_frame_before_done_for_protocol_clients(chat_environment):
    client, module, saved = chat_environment
    try:
        module.enforce_chat_quota.side_effect = module.HTTPException(status_code=402, detail=dict(_QUOTA_DETAIL))
        sys.modules['utils.chat_turn'].execute_chat_stream = MagicMock()

        response = _post_message(client, **_PROTOCOL_HEADER)

        assert response.status_code == 200
        assert _QUOTA_ERROR_FRAME in response.text
        assert 'done: ' in response.text
        assert response.text.index(_QUOTA_ERROR_FRAME) < response.text.index('done: ')
        module.llm_usage_db.record_chat_quota_question.assert_not_called()
        sys.modules['utils.chat_turn'].execute_chat_stream.assert_not_called()
    finally:
        _cleanup(saved)


def test_quota_exceeded_keeps_legacy_done_only_contract_without_protocol(chat_environment):
    client, module, saved = chat_environment
    try:
        module.enforce_chat_quota.side_effect = module.HTTPException(status_code=402, detail=dict(_QUOTA_DETAIL))
        sys.modules['utils.chat_turn'].execute_chat_stream = MagicMock()

        for headers in ({}, {'X-Omi-Chat-Failure-Protocol': '2'}):
            response = _post_message(client, **headers)

            assert response.status_code == 200, headers
            assert 'error: ' not in response.text
            assert response.text.count('done: ') == 1
        module.llm_usage_db.record_chat_quota_question.assert_not_called()
        sys.modules['utils.chat_turn'].execute_chat_stream.assert_not_called()
    finally:
        _cleanup(saved)


def test_pro_at_its_limit_gets_the_pause_in_the_frame_and_in_the_chat_history(chat_environment):
    client, module, saved = chat_environment
    try:
        pause = {'state': 'paused', 'title': 'Чат', 'body': 'All questions used.', 'reset_line': 'Back on Jan 1.'}
        module.enforce_chat_quota.side_effect = module.HTTPException(
            status_code=402, detail={**_QUOTA_DETAIL, 'plan': 'Omi Pro', 'chat_at_cap': pause}
        )

        for headers in (_PROTOCOL_HEADER, {}):
            lines = _post_message(client, **headers).text.split('\n\n')

            frames = [json.loads(line[len('error: ') :]) for line in lines if line.startswith('error: ')]
            # Released apps show `message` instead of reading the payload, so it must be absent.
            assert frames == ([{'error': 'quota_exceeded', 'chat_at_cap': pause}] if headers else [])
            done = next(line for line in lines if line.startswith('done: '))
            assert (
                json.loads(base64.b64decode(done[len('done: ') :]))['text'] == 'All questions used.\n\nBack on Jan 1.'
            )
        saved_texts = [call.args[1]['text'] for call in module.chat_db.add_message.call_args_list]
        assert saved_texts == ['hello', 'All questions used.\n\nBack on Jan 1.'] * 2
    finally:
        _cleanup(saved)


def test_quota_accounting_unavailable_emits_typed_error_frame_before_done_for_protocol_clients(chat_environment):
    client, module, saved = chat_environment
    try:
        stream_calls = {'n': 0}

        async def tracking_stream(*args, **kwargs):
            stream_calls['n'] += 1
            kwargs['callback_data']['answer'] = 'should not run'
            yield ''

        sys.modules['utils.chat_turn'].execute_chat_stream = tracking_stream
        module.llm_usage_db.record_chat_quota_question.side_effect = RuntimeError('firestore unavailable')

        response = _post_message(client, **_PROTOCOL_HEADER)

        assert response.status_code == 200
        assert _ACCOUNTING_ERROR_FRAME in response.text
        assert 'done: ' in response.text
        assert response.text.index(_ACCOUNTING_ERROR_FRAME) < response.text.index('done: ')
        assert stream_calls['n'] == 0
        module.chat_db.add_message.assert_not_called()
    finally:
        _cleanup(saved)


def test_quota_accounting_unavailable_keeps_legacy_done_only_contract_without_protocol(chat_environment):
    client, module, saved = chat_environment
    try:
        module.llm_usage_db.record_chat_quota_question.side_effect = RuntimeError('firestore unavailable')
        sys.modules['utils.chat_turn'].execute_chat_stream = MagicMock()

        for headers in ({}, {'X-Omi-Chat-Failure-Protocol': '2'}):
            response = _post_message(client, **headers)

            assert response.status_code == 200, headers
            assert 'error: ' not in response.text
            assert response.text.count('done: ') == 1
        module.chat_db.add_message.assert_not_called()
        sys.modules['utils.chat_turn'].execute_chat_stream.assert_not_called()
    finally:
        _cleanup(saved)


@pytest.fixture
def chat_environment():
    # Import and wire the isolated app in setup; the call-phase budget measures the request.
    environment = _make_chat_client()
    try:
        yield environment
    finally:
        _cleanup(environment[-1])
