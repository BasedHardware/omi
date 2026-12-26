import pytest

"""Regression tests for graceful fallback when the chat stream fails mid-turn.

Before the fix, when the LLM/tool pipeline raised mid-stream the backend swallowed
the exception and ended the SSE stream as a clean 200 with zero bytes -- no chunks,
no ``done:`` frame -- so every client rendered a blank assistant bubble. These tests
load the real ``utils.chat`` and ``routers.chat`` (heavy deps stubbed) and assert the
stream now ends with a ``done:`` frame carrying real fallback text, and that the
fallback AI reply is persisted like the quota-exceeded precedent.
"""

import asyncio
import base64
import json
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import voice_chat_wake
from tests.unit import _chat_router_test_harness as harness
from tests.unit._chat_router_test_harness import BACKEND_DIR


def _install(name: str, module=None):
    """This suite stubs bare modules as empty ``ModuleType`` (not auto-mocking
    ``MagicMock``) so that ``from X import Y`` on the real ``utils.chat`` /
    ``routers.chat`` fails loudly when a required name is not wired."""
    return harness.install_module(name, module, default_factory=lambda n: ModuleType(n))


def _make_client():
    """Load real models.chat + utils.chat + routers.chat with heavy deps stubbed."""
    saved = {k: v for k, v in sys.modules.items()}

    harness.install_package('models', BACKEND_DIR / 'models')
    harness.install_package('database', BACKEND_DIR / 'database')
    harness.install_package('utils', BACKEND_DIR / 'utils')
    harness.install_package('utils.other', BACKEND_DIR / 'utils' / 'other')
    harness.install_package('utils.sync', BACKEND_DIR / 'utils' / 'sync')
    harness.install_package('utils.stt', BACKEND_DIR / 'utils' / 'stt')
    harness.install_package('utils.llm', BACKEND_DIR / 'utils' / 'llm')
    harness.install_package('utils.retrieval', BACKEND_DIR / 'utils' / 'retrieval')
    harness.install_package('utils.conversations', BACKEND_DIR / 'utils' / 'conversations')

    common = harness.wire_common_stubs(_install)
    chat_db = common.chat_db

    # Scenario-specific stubs: this suite loads the *real* utils.chat + routers.chat,
    # so every name they import must be wired (heavier than the quota suite).
    models_app = _install('models.app')
    models_app.App = MagicMock()
    models_app.UsageHistoryType = MagicMock()
    nm = _install('models.notification_message')
    nm.NotificationMessage = MagicMock()
    ts = _install('models.transcript_segment')
    ts.TranscriptSegment = MagicMock()

    chat_db.get_chat_session_by_id = MagicMock(return_value=None)
    chat_db.add_chat_session = MagicMock(side_effect=lambda uid, data: data)
    _install('database.notifications')

    factory = _install('utils.conversations.factory')
    factory.deserialize_conversation = MagicMock()
    llm_chat = _install('utils.llm.chat')
    llm_chat.initial_chat_message = MagicMock(return_value='hi')
    llm_persona = _install('utils.llm.persona')
    llm_persona.initial_persona_chat_message = MagicMock(return_value='hi')
    notifications = _install('utils.notifications')
    notifications.send_notification = MagicMock()
    notifications.send_notification_async = AsyncMock()
    notifications.send_client_displayed_notification = MagicMock()
    notifications.send_client_displayed_notification_async = AsyncMock(return_value=1)

    fallback_obs = _install('utils.observability.fallback')
    fallback_obs.record_fallback = MagicMock()

    # utils.chat's strict silence validation would try to decode the fake
    # '/tmp/decoded.wav' path with the real VAD and raise INVALID_INPUT.
    vad = _install('utils.stt.vad')
    vad.VADAudioDecodeError = type('VADAudioDecodeError', (Exception,), {})
    vad.VADProcessingError = type('VADProcessingError', (Exception,), {})
    vad.linear16_pcm_is_silent = MagicMock(return_value=False)
    vad.vad_is_empty_strict = MagicMock(return_value=False)
    vad.linear16_speech_seconds = MagicMock(return_value=1.0)
    vad.strict_speech_seconds = MagicMock(return_value=1.0)

    pre_recorded = _install('utils.stt.pre_recorded')
    pre_recorded.get_deepgram_model_for_language = MagicMock(return_value=('en', 'nova-2'))
    pre_recorded.postprocess_words = MagicMock(return_value=[SimpleNamespace(text='hello')])
    # Non-empty: utils.chat now treats an empty transcript after detected
    # speech as a TranscriptionFailure instead of continuing silently.
    pre_recorded.prerecorded = MagicMock(return_value=[{'word': 'hello'}])
    pre_recorded.prerecorded_from_bytes = MagicMock(return_value=[{'word': 'hello'}])
    pre_recorded.get_prerecorded_service = MagicMock(return_value=('parakeet', 'en', 'parakeet'))
    pre_recorded.PrerecordedSTTConfigurationError = type('PrerecordedSTTConfigurationError', (Exception,), {})

    common.usage_tracker.track_usage = MagicMock()

    # utils.retrieval.graph is imported by both utils.chat and routers.chat -- stub it
    # so tests can install per-scenario streaming behaviour.
    graph = _install('utils.retrieval.graph')
    graph.execute_graph_chat_stream = MagicMock()
    graph.execute_chat_stream = MagicMock()

    chat_utils = harness.load_real_module('utils.chat', BACKEND_DIR / 'utils' / 'chat.py')

    sys.modules.pop('utils.chat_session_target', None)
    sys.modules.pop('routers.chat', None)
    router_module = harness.load_real_module('routers.chat', BACKEND_DIR / 'routers' / 'chat.py')

    app = FastAPI()
    app.include_router(router_module.router)
    client = TestClient(app)
    return client, router_module, chat_utils, chat_db, saved


def _cleanup(saved):
    harness.cleanup(saved)


def _decode_done_frame(text: str) -> dict:
    for block in text.split('\n\n'):
        block = block.strip()
        if block.startswith('done: '):
            payload = block[len('done: ') :]
            return json.loads(base64.b64decode(payload).decode('utf-8'))
    raise AssertionError(f'no done: frame in stream: {text!r}')


def test_v2_messages_emits_fallback_done_frame_on_pipeline_error(chat_environment):
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:

        async def failing_stream(*args, **kwargs):
            kwargs['callback_data']['error'] = 'boom: internal detail'
            yield None  # signal completion with no answer set

        sys.modules['utils.chat_turn'].execute_chat_stream = failing_stream

        response = client.post(
            '/v2/messages',
            json={'text': 'hello', 'file_ids': []},
            headers={'X-App-Platform': 'ios'},
        )

        assert response.status_code == 200
        payload = _decode_done_frame(response.text)
        assert payload['text'] == chat_utils.CHAT_STREAM_ERROR_TEXT
        assert payload['sender'] == 'ai'
        # Raw exception detail must never reach the client.
        assert 'boom' not in response.text

        # The fallback AI reply is persisted (mirrors _build_quota_exceeded_reply).
        ai_writes = [call.args[1] for call in chat_db.add_message.call_args_list if call.args[1].get('sender') == 'ai']
        assert len(ai_writes) == 1
        assert ai_writes[0]['text'] == chat_utils.CHAT_STREAM_ERROR_TEXT

        # Fail-open correctness degrade is recorded once, as a persisted degrade.
        chat_utils.record_fallback.assert_called_once()
        assert chat_utils.record_fallback.call_args.kwargs['outcome'] == 'degraded'
    finally:
        _cleanup(saved)


def test_v2_messages_normal_answer_still_emits_single_done_frame(chat_environment):
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:

        async def ok_stream(*args, **kwargs):
            yield 'thinking'
            kwargs['callback_data']['answer'] = 'here is your answer'
            yield None

        sys.modules['utils.chat_turn'].execute_chat_stream = ok_stream

        response = client.post(
            '/v2/messages',
            json={'text': 'hello', 'file_ids': []},
            headers={'X-App-Platform': 'ios'},
        )

        assert response.status_code == 200
        assert response.text.count('done: ') == 1
        payload = _decode_done_frame(response.text)
        assert payload['text'] == 'here is your answer'
        # No fallback text leaks into a successful turn.
        assert chat_utils.CHAT_STREAM_ERROR_TEXT not in response.text
        # A successful turn is not a fallback -- the emitter must not fire.
        chat_utils.record_fallback.assert_not_called()
    finally:
        _cleanup(saved)


def test_rejected_chat_session_allows_next_request(chat_environment, monkeypatch):
    client, _, _, chat_db, _ = chat_environment
    turn = sys.modules['utils.chat_turn']

    async def answer(*args, **kwargs):
        kwargs['callback_data']['answer'] = 'Recovered reply'
        yield None

    monkeypatch.setattr(turn, 'cohort_enabled', lambda uid: True)
    monkeypatch.setattr(turn, 'execute_chat_stream', answer)

    rejected = client.post(
        '/v2/messages',
        params={'chat_session_id': 'missing'},
        json={'text': 'Rejected question'},
        headers={'X-App-Platform': 'web'},
    )
    assert rejected.status_code == 404
    assert rejected.json()['detail'] == 'Chat session not found'
    chat_db.add_message.assert_not_called()

    retry = client.post('/v2/messages', json={'text': 'Retry question'}, headers={'X-App-Platform': 'android'})
    assert retry.status_code == 200
    reply = _decode_done_frame(retry.text)
    assert reply['text'] == 'Recovered reply'
    ai_writes = [call.args[1] for call in chat_db.add_message.call_args_list if call.args[1]['sender'] == 'ai']
    assert [message['id'] for message in ai_writes] == [reply['id']]


def test_app_awareness_setup_error_releases_charged_chat_quota(chat_environment, monkeypatch):
    from datetime import datetime, timezone

    client, _, _, chat_db, _ = chat_environment
    turn = sys.modules['utils.chat_turn']
    llm_usage_db = sys.modules['database.llm_usage']
    released = []

    async def unavailable_prepare(*args, **kwargs):
        raise RuntimeError('Firestore unavailable')

    chat_db.get_chat_session_by_id.return_value = {
        'id': 'sess-1',
        'created_at': datetime.now(timezone.utc),
        'app_id': None,
        'message_ids': [],
        'file_ids': [],
    }
    monkeypatch.setattr(chat_db, 'add_files_to_chat_session', MagicMock(), raising=False)
    monkeypatch.setattr(chat_db, 'add_message_to_chat_session', MagicMock(), raising=False)
    monkeypatch.setattr(turn, 'cohort_enabled', lambda uid: True)
    monkeypatch.setattr(turn.app_awareness, 'prepare', unavailable_prepare, raising=False)
    monkeypatch.setattr(
        llm_usage_db,
        'release_chat_quota_question',
        lambda uid, idempotency_key: released.append((uid, idempotency_key)),
        raising=False,
    )

    with pytest.raises(RuntimeError, match='Firestore unavailable'):
        client.post(
            '/v2/messages',
            params={'chat_session_id': 'sess-1'},
            json={'text': 'Question'},
            headers={'X-App-Platform': 'ios'},
        )

    assert len(released) == 1
    assert released[0][1].startswith('v2_messages:')


def _collect_voice_frames(chat_utils):
    async def collect():
        return [
            chunk
            async for chunk in chat_utils.process_voice_message_segment_stream(
                '/tmp/decoded.wav', 'test-uid', language='en', register_answer=lambda *_: None
            )
        ]

    return asyncio.run(collect())


def test_voice_stream_emits_fallback_done_frame_on_pipeline_error(chat_environment):
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:
        stub_calls = []

        async def failing_graph_stream(*args, **kwargs):
            stub_calls.append(1)
            kwargs['callback_data']['error'] = 'boom: internal detail'
            yield None

        # Patch the USING module's binding. utils.chat did
        # ``from utils.retrieval.graph import execute_graph_chat_stream`` at import
        # time, so patching the graph module's attribute would be stale and the
        # loop would silently iterate the leftover empty MagicMock instead.
        chat_utils.execute_graph_chat_stream = failing_graph_stream

        # Spy on the shared emitter to capture the error state the pipeline signalled.
        real_emit = chat_utils.emit_stream_error_fallback
        captured = {}

        async def spy_emit(*args, **kwargs):
            captured.update(kwargs)
            return await real_emit(*args, **kwargs)

        chat_utils.emit_stream_error_fallback = spy_emit

        frames = _collect_voice_frames(chat_utils)
        human = next(call.args[1] for call in chat_db.add_message.call_args_list if call.args[1]['sender'] == 'human')
        sys.modules['database.voice_chat_wake'].publish_voice_message.assert_awaited_once_with('test-uid', human['id'])

        # Prove the error path actually ran -- a stale patch can never go green.
        assert stub_calls, 'failing_graph_stream was never called (binding was stale)'
        assert captured.get('error_recorded') is True

        done_frames = [f for f in frames if f.startswith('done: ')]
        assert len(done_frames) == 1
        payload = _decode_done_frame(''.join(frames))
        assert payload['text'] == chat_utils.CHAT_STREAM_ERROR_TEXT
        assert payload['sender'] == 'ai'
        assert not any('boom' in f for f in frames)

        ai_writes = [call.args[1] for call in chat_db.add_message.call_args_list if call.args[1].get('sender') == 'ai']
        assert len(ai_writes) == 1
        assert ai_writes[0]['text'] == chat_utils.CHAT_STREAM_ERROR_TEXT

        # Fail-open correctness degrade is recorded once, as a persisted degrade.
        chat_utils.record_fallback.assert_called_once()
        assert chat_utils.record_fallback.call_args.kwargs['outcome'] == 'degraded'
    finally:
        _cleanup(saved)


def test_a_dead_redis_connection_does_not_fail_a_stored_voice_question(chat_environment, monkeypatch):
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:
        closed = 'unable to perform operation on <TCPTransport closed=True 0x1>; the handler is closed'
        redis = AsyncMock()
        redis.xadd.side_effect = RuntimeError(closed)
        monkeypatch.setattr(voice_chat_wake, 'get_async_redis_client', AsyncMock(return_value=redis))
        monkeypatch.setattr(
            sys.modules['database.voice_chat_wake'], 'publish_voice_message', voice_chat_wake.publish_voice_message
        )

        frames = _collect_voice_frames(chat_utils)

        assert redis.xadd.await_count == 2
        assert [frame.split(':')[0] for frame in frames if frame.startswith(('message:', 'done:'))] == [
            'message',
            'done',
        ]
    finally:
        _cleanup(saved)


def test_voice_stream_emits_fallback_when_pipeline_yields_no_answer(chat_environment):
    """Distinct from the error path: the pipeline completes cleanly but produces
    neither an answer nor an error (empty LLM output). Still a blank-bubble bug
    without the fallback, but error_recorded is False."""
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:

        async def empty_stream(*args, **kwargs):
            yield None  # no answer, no error

        chat_utils.execute_graph_chat_stream = empty_stream

        real_emit = chat_utils.emit_stream_error_fallback
        captured = {}

        async def spy_emit(*args, **kwargs):
            captured.update(kwargs)
            return await real_emit(*args, **kwargs)

        chat_utils.emit_stream_error_fallback = spy_emit

        frames = _collect_voice_frames(chat_utils)

        assert captured.get('error_recorded') is False
        done_frames = [f for f in frames if f.startswith('done: ')]
        assert len(done_frames) == 1
        payload = _decode_done_frame(''.join(frames))
        assert payload['text'] == chat_utils.CHAT_STREAM_ERROR_TEXT
        chat_utils.record_fallback.assert_called_once()
        assert chat_utils.record_fallback.call_args.kwargs['outcome'] == 'degraded'
    finally:
        _cleanup(saved)


def test_emit_stream_error_fallback_reports_exhausted_when_persist_fails(chat_environment):
    """If the Firestore write for the fallback reply itself raises, the emitter
    must still return a done: frame (blank bubble otherwise) but record the
    fallback as 'exhausted' rather than the persisted 'degraded'."""
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:
        chat_db.add_message.side_effect = RuntimeError('firestore down')

        frame = asyncio.run(
            chat_utils.emit_stream_error_fallback('test-uid', None, None, label='chat', error_recorded=True)
        )

        assert frame.startswith('done: ')
        payload = _decode_done_frame(frame)
        assert payload['text'] == chat_utils.CHAT_STREAM_ERROR_TEXT
        assert payload['sender'] == 'ai'

        chat_utils.record_fallback.assert_called_once()
        assert chat_utils.record_fallback.call_args.kwargs['outcome'] == 'exhausted'
    finally:
        _cleanup(saved)


def test_build_stream_error_reply_persists_ai_message(chat_environment):
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:
        reply = chat_utils.build_stream_error_reply('test-uid')

        assert reply.text == chat_utils.CHAT_STREAM_ERROR_TEXT
        assert reply.sender == 'ai'
        chat_db.add_message.assert_called_once()
        persisted = chat_db.add_message.call_args.args[1]
        assert persisted['sender'] == 'ai'
        assert persisted['text'] == chat_utils.CHAT_STREAM_ERROR_TEXT
    finally:
        _cleanup(saved)


def test_v2_messages_does_not_double_emit_canned_after_typed_stream_error(chat_environment):
    """A typed ``error:`` frame plus persisted answer must not also emit the canned sorry."""
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:

        async def timeout_stream(*args, **kwargs):
            kwargs['callback_data']['error'] = 'idle_timeout'
            kwargs['callback_data']['route'] = 'agentic'
            kwargs['callback_data']['answer'] = 'The response took too long. Please try again.'
            yield 'error: The response took too long. Please try again.'
            yield None

        sys.modules['utils.chat_turn'].execute_chat_stream = timeout_stream

        response = client.post(
            '/v2/messages',
            json={'text': 'hello', 'file_ids': []},
            headers={'X-App-Platform': 'ios'},
        )

        assert response.status_code == 200
        assert response.text.count('done: ') == 1
        payload = _decode_done_frame(response.text)
        assert payload['text'] == 'The response took too long. Please try again.'
        assert chat_utils.CHAT_STREAM_ERROR_TEXT not in response.text
        # Typed timeout still records the shared fallback + failure journey, but keeps
        # the staged timeout copy instead of appending a second generic canned sorry.
        chat_utils.record_fallback.assert_called_once()
        assert chat_utils.record_fallback.call_args.kwargs['outcome'] == 'degraded'
    finally:
        _cleanup(saved)


def test_v2_messages_emits_canned_done_after_error_without_staged_answer(chat_environment):
    """Persona-style ``error:`` without ``answer`` must still emit a ``done:`` frame."""
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:

        async def persona_error_stream(*args, **kwargs):
            kwargs['callback_data']['error'] = 'stream_failure'
            kwargs['callback_data']['route'] = 'persona'
            yield 'error: Unable to complete the response. Please try again.'
            # No answer staged and no None sentinel — router must still finalize.

        sys.modules['utils.chat_turn'].execute_chat_stream = persona_error_stream

        response = client.post(
            '/v2/messages',
            json={'text': 'hello', 'file_ids': []},
            headers={'X-App-Platform': 'ios'},
        )

        assert response.status_code == 200
        assert 'error: Unable to complete the response. Please try again.' in response.text
        assert response.text.count('done: ') == 1
        payload = _decode_done_frame(response.text)
        assert payload['text'] == chat_utils.CHAT_STREAM_ERROR_TEXT
        chat_utils.record_fallback.assert_called_once()
    finally:
        _cleanup(saved)


def test_v2_messages_keeps_typed_answer_when_persistence_fails(chat_environment):
    """Typed timeout answer must still emit done: if Firestore persistence fails."""
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:

        async def timeout_stream(*args, **kwargs):
            kwargs['callback_data']['error'] = 'idle_timeout'
            kwargs['callback_data']['route'] = 'agentic'
            kwargs['callback_data']['answer'] = 'The response took too long. Please try again.'
            yield 'error: The response took too long. Please try again.'
            yield None

        sys.modules['utils.chat_turn'].execute_chat_stream = timeout_stream

        def add_message(uid, message_data):
            if message_data.get('sender') == 'ai':
                raise RuntimeError('firestore down')
            return message_data

        chat_db.add_message.side_effect = add_message

        response = client.post(
            '/v2/messages',
            json={'text': 'hello', 'file_ids': []},
            headers={'X-App-Platform': 'ios'},
        )

        assert response.status_code == 200
        assert response.text.count('done: ') == 1
        payload = _decode_done_frame(response.text)
        assert payload['text'] == 'The response took too long. Please try again.'
        assert chat_utils.CHAT_STREAM_ERROR_TEXT not in response.text
        chat_utils.record_fallback.assert_called_once()
        assert chat_utils.record_fallback.call_args.kwargs['outcome'] == 'exhausted'
    finally:
        _cleanup(saved)


def test_voice_stream_finalizes_staged_failure_before_error_frame(chat_environment):
    """Voice clients disconnect on error: and overwrite done: with plain-text error.

    Persist the staged failure as done: and suppress the error frame so UI/history
    keep the typed terminal reply.
    """
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:

        async def timeout_stream(*args, **kwargs):
            kwargs['callback_data']['error'] = 'idle_timeout'
            kwargs['callback_data']['route'] = 'agentic'
            kwargs['callback_data']['answer'] = 'The response took too long. Please try again.'
            yield 'error: The response took too long. Please try again.'
            yield None

        chat_utils.execute_graph_chat_stream = timeout_stream

        frames = _collect_voice_frames(chat_utils)
        assert any(frame.startswith('done: ') for frame in frames)
        assert not any(frame.startswith('error: ') for frame in frames)
        payload = _decode_done_frame(''.join(frames))
        assert payload['text'] == 'The response took too long. Please try again.'
        ai_writes = [c.args[1] for c in chat_db.add_message.call_args_list if c.args[1].get('sender') == 'ai']
        assert ai_writes
        assert ai_writes[0]['text'] == 'The response took too long. Please try again.'
        chat_utils.record_fallback.assert_called_once()
        assert chat_utils.record_fallback.call_args.kwargs['outcome'] == 'degraded'
    finally:
        _cleanup(saved)


def test_v2_messages_keeps_persisted_id_when_app_usage_recording_fails(chat_environment):
    """Post-persist analytics failure must not mint a second message id for the client."""
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:

        async def timeout_stream(*args, **kwargs):
            kwargs['callback_data']['error'] = 'idle_timeout'
            kwargs['callback_data']['route'] = 'agentic'
            kwargs['callback_data']['answer'] = 'The response took too long. Please try again.'
            yield 'error: The response took too long. Please try again.'
            yield None

        sys.modules['utils.chat_turn'].execute_chat_stream = timeout_stream
        router_module.record_app_usage.side_effect = RuntimeError('analytics down')
        # Keep app resolution empty so Message.app_id stays a real Optional[str]; the
        # query-param app_id still drives process_message's record_app_usage call.
        router_module.get_available_app_by_id = MagicMock(return_value=None)

        response = client.post(
            '/v2/messages',
            params={'app_id': 'app-1'},
            json={'text': 'hello', 'file_ids': []},
            headers={'X-App-Platform': 'ios'},
        )

        assert response.status_code == 200
        assert response.text.count('done: ') == 1
        payload = _decode_done_frame(response.text)
        assert payload['text'] == 'The response took too long. Please try again.'
        ai_writes = [c.args[1] for c in chat_db.add_message.call_args_list if c.args[1].get('sender') == 'ai']
        assert len(ai_writes) == 1
        assert payload['id'] == ai_writes[0]['id']
        router_module.record_app_usage.assert_called()
    finally:
        _cleanup(saved)


@pytest.fixture
def chat_environment():
    # Import and wire the isolated app in setup; the call-phase budget measures the request.
    environment = _make_client()
    try:
        yield environment
    finally:
        _cleanup(environment[-1])


def test_voice_stream_binds_the_stored_voice_message_to_the_turn(chat_environment):
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:
        seen = {}

        async def answering_graph_stream(*args, **kwargs):
            seen.update(kwargs)
            kwargs['callback_data']['answer'] = 'ok'
            yield None

        chat_utils.execute_graph_chat_stream = answering_graph_stream

        _collect_voice_frames(chat_utils)

        human_writes = [
            call.args[1] for call in chat_db.add_message.call_args_list if call.args[1].get('sender') == 'human'
        ]
        assert len(human_writes) == 1
        assert seen['voice_message_id'] == human_writes[0]['id']
        assert 'typed_message_id' not in seen
    finally:
        _cleanup(saved)


def test_typed_stream_binds_the_stored_typed_message_to_the_turn(chat_environment):
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:
        seen = {}

        async def answering_stream(*args, **kwargs):
            seen.update(kwargs)
            kwargs['callback_data']['answer'] = 'ok'
            yield None

        sys.modules['utils.chat_turn'].execute_chat_stream = answering_stream

        response = client.post(
            '/v2/messages',
            json={'text': 'Ask infrastructure to check the test Samsung', 'device_tools': ['search_contacts']},
            headers={'X-App-Platform': 'ios'},
        )

        assert response.status_code == 200
        human_writes = [
            call.args[1] for call in chat_db.add_message.call_args_list if call.args[1].get('sender') == 'human'
        ]
        assert len(human_writes) == 1
        assert seen['typed_message_id'] == human_writes[0]['id']
        assert seen.get('voice_message_id') is None
        assert seen['device_tool_names'] == {'search_contacts'}
    finally:
        _cleanup(saved)


def _existing_session(chat_db, monkeypatch, order):
    from datetime import datetime, timezone

    session = {
        'id': 'sess-1',
        'created_at': datetime.now(timezone.utc),
        'app_id': None,
        'message_ids': [],
        'file_ids': [],
    }
    chat_db.get_chat_session_by_id.return_value = session
    chat_db.get_chat_session.return_value = session
    monkeypatch.setattr(chat_db, 'add_files_to_chat_session', MagicMock(), raising=False)
    monkeypatch.setattr(
        chat_db,
        'add_message_to_chat_session',
        MagicMock(side_effect=lambda uid, session_id, message_id: order.append(('link', message_id))),
        raising=False,
    )


def _answer_stream(text):
    async def stream(*args, **kwargs):
        kwargs['callback_data']['answer'] = text
        yield None

    return stream


def test_v2_messages_persists_ai_message_before_linking_it_to_the_session(chat_environment, monkeypatch):
    client, _, _, chat_db, _ = chat_environment
    order = []
    _existing_session(chat_db, monkeypatch, order)
    chat_db.add_message.side_effect = lambda uid, data: order.append(('persist', data['id'])) or data
    monkeypatch.setattr(sys.modules['utils.chat_turn'], 'execute_chat_stream', _answer_stream('Linked reply'))

    response = client.post(
        '/v2/messages', params={'chat_session_id': 'sess-1'}, json={'text': 'Q'}, headers={'X-App-Platform': 'ios'}
    )

    reply = _decode_done_frame(response.text)
    assert order.index(('persist', reply['id'])) < order.index(('link', reply['id']))


def test_v2_messages_failed_ai_persist_leaves_no_dangling_session_id(chat_environment, monkeypatch):
    client, _, _, chat_db, _ = chat_environment
    order = []
    _existing_session(chat_db, monkeypatch, order)

    def add_message(uid, data):
        if data.get('sender') == 'ai':
            raise RuntimeError('firestore down')
        order.append(('persist', data['id']))
        return data

    chat_db.add_message.side_effect = add_message
    monkeypatch.setattr(sys.modules['utils.chat_turn'], 'execute_chat_stream', _answer_stream('Unsaved reply'))

    response = client.post(
        '/v2/messages', params={'chat_session_id': 'sess-1'}, json={'text': 'Q'}, headers={'X-App-Platform': 'ios'}
    )

    reply = _decode_done_frame(response.text)
    assert reply['text'] == 'Unsaved reply'
    linked = [message_id for kind, message_id in order if kind == 'link']
    persisted = {message_id for kind, message_id in order if kind == 'persist'}
    assert set(linked) <= persisted


def test_voice_stream_persists_ai_message_before_linking_it_to_the_session(chat_environment, monkeypatch):
    _, _, chat_utils, chat_db, _ = chat_environment
    order = []
    _existing_session(chat_db, monkeypatch, order)
    chat_db.add_message.side_effect = lambda uid, data, **_: order.append(('persist', data['id'])) or data
    chat_utils.execute_graph_chat_stream = _answer_stream('Voice reply')

    frames = _collect_voice_frames(chat_utils)

    reply = _decode_done_frame(''.join(frames))
    assert reply['text'] == 'Voice reply'
    assert order.index(('persist', reply['id'])) < order.index(('link', reply['id']))


def test_v2_messages_still_emits_done_when_app_awareness_record_fails(chat_environment, monkeypatch):
    client, _, _, chat_db, _ = chat_environment
    turn = sys.modules['utils.chat_turn']
    _existing_session(chat_db, monkeypatch, [])

    async def prepare(*args, **kwargs):
        return None, MagicMock()

    async def failing_record(*args, **kwargs):
        raise RuntimeError('messaging store unavailable')

    monkeypatch.setattr(turn, 'cohort_enabled', lambda uid: True)
    monkeypatch.setattr(turn.app_awareness, 'prepare', prepare, raising=False)
    monkeypatch.setattr(turn.app_awareness, 'record', failing_record, raising=False)
    monkeypatch.setattr(turn, 'execute_chat_stream', _answer_stream('Recorded reply'))

    response = client.post(
        '/v2/messages', params={'chat_session_id': 'sess-1'}, json={'text': 'Q'}, headers={'X-App-Platform': 'ios'}
    )

    assert response.status_code == 200
    assert response.text.count('done: ') == 1
    assert _decode_done_frame(response.text)['text'] == 'Recorded reply'


def test_v2_messages_still_streams_when_time_zone_sync_fails(chat_environment, monkeypatch):
    client, _, _, _, _ = chat_environment
    turn = sys.modules['utils.chat_turn']
    seen = {}

    def failing_sync(uid, time_zone):
        raise RuntimeError('firestore down')

    async def stream(*args, **kwargs):
        seen['client_tz'] = kwargs.get('client_tz')
        kwargs['callback_data']['answer'] = 'Zoned reply'
        yield None

    monkeypatch.setattr(turn.notification_db, 'sync_user_time_zone_from_client', failing_sync, raising=False)
    monkeypatch.setattr(turn, 'execute_chat_stream', stream)

    response = client.post(
        '/v2/messages', json={'text': 'Q', 'time_zone': 'Europe/Berlin'}, headers={'X-App-Platform': 'ios'}
    )

    assert response.status_code == 200
    assert _decode_done_frame(response.text)['text'] == 'Zoned reply'
    assert seen == {'client_tz': None}


def test_build_stream_error_reply_failed_persist_leaves_no_dangling_session_id(chat_environment):
    _, _, chat_utils, chat_db, _ = chat_environment
    chat_db.add_message.side_effect = RuntimeError('firestore down')
    chat_db.add_message_to_chat_session = MagicMock()

    with pytest.raises(RuntimeError, match='firestore down'):
        chat_utils.build_stream_error_reply('test-uid', chat_session=SimpleNamespace(id='sess-1'))

    chat_db.add_message_to_chat_session.assert_not_called()


@pytest.mark.parametrize('surface', ['typed', 'voice'])
def test_an_answer_is_stored_with_every_conversation_it_cites(chat_environment, monkeypatch, surface):
    """The cards stop at five, and a deletion must also find the answer by the sixth."""
    client, router_module, chat_utils, chat_db, saved = chat_environment
    try:
        # The harness replaces the helper that lists ids.
        citations = sys.modules['utils.chat_citations']
        monkeypatch.setattr(citations, 'extract_memory_ids', lambda rows, limit=5: [row['id'] for row in rows[:limit]])

        async def stream(*args, **kwargs):
            kwargs['callback_data']['memories_found'] = [{'id': f'c{i}'} for i in range(1, 8)]
            kwargs['callback_data']['answer'] = 'Paint ' + ''.join(f'[{i}]' for i in range(1, 8))
            yield None

        if surface == 'typed':
            sys.modules['utils.chat_turn'].execute_chat_stream = stream
            client.post('/v2/messages', json={'text': 'hi', 'file_ids': []}, headers={'X-App-Platform': 'ios'})
        else:
            chat_utils.execute_graph_chat_stream = stream
            _collect_voice_frames(chat_utils)
        stored = [call.args[1] for call in chat_db.add_message.call_args_list if call.args[1]['sender'] == 'ai']
        assert [row['cited_conversation_ids'] for row in stored] == [[f'c{i}' for i in range(1, 8)]]
        if surface == 'voice':  # The typed path reads through a function that always asks for this.
            assert [call.kwargs['for_answer'] for call in chat_db.get_messages.call_args_list] == [True]
    finally:
        _cleanup(saved)
