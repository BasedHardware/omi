"""An owner on the ``no-server-text`` list: the last check, right before sound would leave, and the services around it."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI, HTTPException, WebSocketException
from fastapi.testclient import TestClient
import httpx
import pytest

from routers import desktop_chat, desktop_proxy, desktop_realtime, omni_relay, stt as stt_router
from routers.listen import live_words
from tests.unit import test_batch_provider_stt as vendors
from tests.unit.fixtures.cap_rollout import full_cap_dispatch_rollout  # noqa: F401
from tests.unit.test_desktop_proxy import make_request
from tests.unit.test_server_text_off import LISTED, listing, live, own_key  # noqa: F401
from utils import stt_cap_dispatch as cap
from utils.observability.reasons import VendorAttemptOutcome
from utils.stt import (
    allowance_session,
    batch_language,
    language_gate,
    modulate_batch,
    pre_recorded,
    server_text,
    server_text_send,
    soniox_batch,
)

SENDERS = {
    'deepgram url': lambda: pre_recorded.deepgram_prerecorded('https://synthetic.invalid/a.wav'),
    'deepgram': lambda: pre_recorded.deepgram_prerecorded_from_bytes(b'0' * 64),
    'modulate': lambda: pre_recorded.modulate_prerecorded_from_bytes(b'0' * 64),
    'modulate or soniox': lambda: pre_recorded.modulate_prerecorded_from_bytes_with_soniox(b'0' * 64),
    'parakeet': lambda: pre_recorded.parakeet_prerecorded_from_bytes(b'0' * 64),
    'soniox': lambda: soniox_batch.transcribe(b'0' * 64, 1.0),
    'language': lambda: batch_language.detect(b'0' * 64),
    'own language': lambda: language_gate.self_detect(b'0' * 64, surface='batch'),
    'modulate async': lambda: asyncio.run(modulate_batch.modulate_batch_async(b'0' * 64)),
    'soniox async': lambda: asyncio.run(soniox_batch.transcribe_async(b'0' * 64, 1.0)),
}


@pytest.mark.parametrize('sender', SENDERS)
def test_every_sender_refuses_before_a_request(listing, monkeypatch, sender):
    listing(LISTED)
    for name in ('MODULATE_API_KEY', 'SONIOX_API_KEY', 'DEEPGRAM_API_KEY'):
        monkeypatch.setenv(name, 'synthetic')
    monkeypatch.setenv('HOSTED_PARAKEET_API_URL', 'http://parakeet.invalid')
    sent = Mock(side_effect=AssertionError('sound left the server'))
    for client in (httpx.Client, httpx.AsyncClient):
        monkeypatch.setattr(client, 'send', sent)
    provider = {'language': 'modulate', 'own': 'parakeet'}.get(sender.split()[0], sender.split()[0])
    before = server_text_send.REFUSED.labels(provider)._value.get()
    with server_text_send.sound_of(LISTED), pytest.raises(Exception) as refusal:
        SENDERS[sender]()
    assert isinstance(refusal.value, server_text_send.ServerTextOff) or refusal.value.kind == 'admission_refused'
    assert server_text_send.REFUSED.labels(provider)._value.get() == before + 1
    sent.assert_not_called()


def test_the_owner_comes_from_the_scope_the_sound_is_in(listing, live):
    listing(LISTED)
    assert server_text_send.owner() is None
    before = server_text_send.UNNAMED.labels('modulate')._value.get()
    server_text_send.require('modulate')  # Nobody named: counted, so that it can be found and named.
    assert server_text_send.UNNAMED.labels('modulate')._value.get() == before + 1
    token = cap.current_live_admission.set(live)
    try:
        assert server_text_send.owner() == LISTED
    finally:
        cap.current_live_admission.reset(token)


async def test_an_upload_probes_its_language_under_its_owner(listing, monkeypatch):
    from utils.batch_pipeline import intake, language_probe_authorization

    listing('someone-else')
    seen = []
    monkeypatch.setattr(batch_language, 'resolve_language', lambda *a, **k: seen.append(server_text_send.owner()))
    monkeypatch.setattr(language_probe_authorization, 'ServingLanguageProbeGuard', Mock())
    memo = SimpleNamespace(reusable=AsyncMock(return_value=None), remember=AsyncMock())
    await intake._classify_unit(memo, None, SimpleNamespace(owner_id=LISTED), 'multi', b'')
    assert seen == [LISTED]


@pytest.mark.asyncio
async def test_a_queue_piece_sends_its_sound_under_its_owner(listing, monkeypatch):
    listing('someone-else')
    seen = []

    async def words(*args, **kwargs):
        seen.append(server_text_send.owner())
        raise vendors.provider_stt.VendorCallFailure('provider', 'provider_failed', VendorAttemptOutcome.LOCAL_FAILURE)

    monkeypatch.setattr(allowance_session.Operation, 'reserve_async', AsyncMock())
    monkeypatch.setattr(vendors.provider_stt, '_vendor_words', words)
    item = SimpleNamespace(owner_id=LISTED, segment_id='piece')
    with pytest.raises(vendors.provider_stt.VendorCallFailure):
        await vendors.provider_stt.transcribe_async(item, 'en', (b'\0' * 32000, 1.0, []), service='soniox')
    assert seen == [LISTED] and server_text_send.owner() is None


# --- requests that carry sound themselves ---


def test_direct_transcription_requests_are_refused(listing, monkeypatch):
    app = FastAPI()
    app.include_router(stt_router.router)
    for route in stt_router.router.routes:
        for dependency in route.dependant.dependencies:
            app.dependency_overrides[dependency.call] = lambda: LISTED
    listing(LISTED)
    answer = TestClient(app).post(
        '/v1/stt/transcribe', files={'audio': ('a.wav', b'0' * 64), 'file': ('a.wav', b'0' * 64)}
    )
    assert (answer.status_code, answer.json()['detail']) == (503, server_text.OFF_MESSAGE)


async def test_the_desktop_service_binds_the_list(monkeypatch):
    import desktop_backend

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(server_text, '_read', lambda: (LISTED,))
    for name in ('prepare_google_credentials', '_initialize_firebase_admin', 'install_month_shadow'):
        monkeypatch.setattr(desktop_backend, name, Mock())
    for name in ('start_metrics_sidecar_server', 'stop_metrics_sidecar_server'):
        monkeypatch.setattr(desktop_backend, name, Mock())
    monkeypatch.setattr(server_text, 'warm', warm := AsyncMock())
    app = desktop_backend._build_app()
    assert '/v2/realtime/session' in {getattr(route, 'path', '') for route in app.routes}
    async with desktop_backend.lifespan(app):
        warm.assert_awaited_once_with()
        answer = await desktop_realtime.mint_session(SimpleNamespace(provider='openai'), uid=LISTED)
    assert answer.status_code == 503


def test_a_check_without_a_bound_list_is_counted(monkeypatch):
    before = server_text.READS.labels('unbound')._value.get()
    server_text.refused(LISTED)
    server_text_send.require('modulate')
    assert server_text.READS.labels('unbound')._value.get() == before + 2


@pytest.mark.parametrize('fallback', [False, True])
async def test_live_words_end_when_the_owner_is_listed(listing, fallback):
    listing(LISTED)
    websocket = SimpleNamespace(receive=AsyncMock(side_effect=AssertionError('sound was read')), close=AsyncMock())
    session = live_words.LiveWordsSession(websocket, LISTED, 'device', 'pcm16', 'en')
    session.fallback_mode = fallback
    session._dial = Mock()
    await session.run()
    assert websocket.close.await_args.kwargs == {'code': 1008, 'reason': 'server_text_off'}


async def test_realtime_voice_is_refused(listing):
    listing(LISTED)
    websocket = SimpleNamespace(close=AsyncMock(), accept=AsyncMock())
    await omni_relay._relay_entitled(websocket, LISTED, 'openai', {})
    assert websocket.close.await_args.kwargs['code'] == 1008
    answer = await desktop_realtime.mint_session(SimpleNamespace(), uid=LISTED)
    assert answer.status_code == 503


async def test_voice_messages_are_refused(listing, monkeypatch):
    from fastapi import HTTPException

    from routers import chat

    monkeypatch.setattr(chat, 'server_text', server_text)  # Another file may have imported chat with stubs.
    listing(LISTED)
    with pytest.raises(HTTPException) as sent:
        chat.create_voice_message_stream(files=[], uid=LISTED)
    with pytest.raises(HTTPException) as dictated:
        await chat.transcribe_voice_message(SimpleNamespace(), uid=LISTED)
    assert sent.value.status_code == dictated.value.status_code == 503
    websocket = SimpleNamespace(accept=AsyncMock(), close=AsyncMock())
    await chat.transcribe_voice_message_stream(websocket, uid=LISTED)
    assert websocket.close.await_args.kwargs['code'] == 1008


def _gemini(*parts, **extra):
    return json.dumps({'contents': [{'role': 'user', 'parts': [{'text': 'hello'}, *parts]}], **extra}).encode()


SOUND = {
    'sound': _gemini({'inlineData': {'mimeType': 'audio/wav', 'data': 'AAAA'}}),
    'video': _gemini({'inline_data': {'mime_type': ' Video/MP4', 'data': 'AAAA'}}),
    'link': _gemini({'fileData': {'mimeType': 'audio/mpeg', 'fileUri': 'https://synthetic.invalid/a'}}),
    # What a link leads to is not here to look at, whatever it says.
    'link to a picture': _gemini({'file_data': {'mime_type': 'image/png', 'file_uri': 'https://synthetic.invalid/a'}}),
    'file of no type': _gemini({'inlineData': {'data': 'AAAA'}}),
    'file of no type, other spelling': _gemini({'inline_data': {'data': 'AAAA'}}),
    'not a file': _gemini({'inlineData': 'AAAA'}),
    'nothing for a file': _gemini({'inlineData': None}),
    'two types': _gemini({'inlineData': {'mimeType': 'image/png', 'mime_type': 'audio/wav', 'data': 'AAAA'}}),
    'empty type': _gemini({'inlineData': {'mimeType': '', 'data': 'AAAA'}}),
    'unknown type': _gemini({'inlineData': {'mimeType': 'application/octet-stream', 'data': 'AAAA'}}),
    'after a picture': _gemini(
        {'inlineData': {'mimeType': 'image/png', 'data': 'AAAA'}},
        {'inlineData': {'mimeType': 'audio/ogg', 'data': 'A'}},
    ),
    'in the instruction': _gemini(systemInstruction={'parts': [{'inlineData': {'mimeType': 'audio/wav'}}]}),
    'in a tool answer': _gemini({'functionResponse': {'parts': [{'inlineData': {'mimeType': 'audio/wav'}}]}}),
    'not readable': b'{"contents": [',
    'a type that starts like a document': _gemini({'inlineData': {'mimeType': 'application/pdf-audio', 'data': 'A'}}),
    'a type that starts like json': _gemini({'inlineData': {'mimeType': 'application/jsonx', 'data': 'AAAA'}}),
    # A reader keeps the last of two keys, another perhaps the first.
    'a type twice': b'{"inlineData": {"mimeType": "audio/wav", "mimeType": "image/png", "data": "AAAA"}}',
    'a file twice': b'{"parts": [{"inlineData": {"mimeType": "audio/wav"}, "inlineData": {"mimeType": "image/png"}}]}',
}
SILENT = {
    'text': _gemini(generationConfig={'responseMimeType': 'application/json'}),
    'picture': _gemini({'inlineData': {'mimeType': 'image/jpeg', 'data': 'AAAA'}}),
    'picture in capitals': _gemini({'inlineData': {'mimeType': 'Image/PNG', 'data': 'AAAA'}}),
    'document': _gemini({'inline_data': {'mime_type': 'application/pdf', 'data': 'AAAA'}}),
    'text file': _gemini({'inlineData': {'mimeType': ' text/plain', 'data': 'AAAA'}}),
    'json file': _gemini({'inlineData': {'mimeType': 'application/json', 'data': 'AAAA'}}),
    'json file with a charset': _gemini({'inlineData': {'mimeType': 'Application/JSON ; charset=utf-8', 'data': 'AA'}}),
    'a tool answer about a file': _gemini({'functionResponse': {'response': {'mimeType': 'application/zip'}}}),
}


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('body', [*SOUND, *SILENT])
@pytest.mark.parametrize('owner', [LISTED, 'other'])
async def test_a_gemini_request_with_sound_is_refused_for_a_listed_owner(listing, monkeypatch, stream, body, owner):
    """The desktop app sends these through our server, and the model would write down what is said."""
    listing(LISTED)
    monkeypatch.setattr(desktop_proxy, '_path_parts', Mock(side_effect=HTTPException(418)))  # The next step.
    refused = server_text_send.REFUSED.labels('request')
    before = refused._value.get()
    route = desktop_proxy.gemini_stream_proxy if stream else desktop_proxy.gemini_proxy
    with pytest.raises(HTTPException) as answer:
        await route(make_request((SOUND | SILENT)[body]), 'models/gemini-2.5-flash:generateContent', owner)
    stopped = owner == LISTED and body in SOUND
    assert answer.value.status_code == (503 if stopped else 418)
    assert refused._value.get() == before + stopped


def _picture(url):
    return {'type': 'image_url', 'image_url': {'url': url}}


CHAT_SOUND = {
    'sound': {'type': 'input_audio', 'input_audio': {'data': 'AAAA', 'format': 'wav'}},
    'sound called a picture': _picture('data:audio/wav;base64,AAAA'),
    'file of no type': _picture('data:;base64,AAAA'),
    'link to a picture': _picture('https://synthetic.invalid/a.png'),
    'link to a file here': _picture('file:///data:image/png'),
    'uploaded file': {'type': 'file', 'file': {'file_id': 'file-1'}},
    'no link': {'type': 'image_url', 'image_url': 'data:image/png;base64,AAAA'},
    'text that is none': {'type': 'text', 'text': {'data': 'AAAA'}},
    'unknown part': {'type': 'video_url', 'video_url': {'url': 'data:image/png;base64,AAAA'}},
    'list in a list': [{'type': 'text', 'text': 'hello'}],
    'sound beside a text': {'type': 'text', 'text': 'hello', 'input_audio': {'data': 'AAAA', 'format': 'wav'}},
    'sound beside a picture': _picture('data:image/png;base64,AAAA') | {'audio': {'data': 'AAAA'}},
    'sound in a picture': {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AAAA', 'audio': 'AAAA'}},
    'sound as the detail of a picture': {
        'type': 'image_url',
        'image_url': {'url': 'data:image/png;base64,AAAA', 'detail': {'data': 'AAAA'}},
    },
    'part of no type': {'text': 'hello'},
    'text without a text': {'type': 'text'},
}
CHAT_SILENT = {
    'text': {'type': 'text', 'text': 'https://synthetic.invalid/a.wav'},
    'picture': _picture('data:image/png;base64,AAAA'),
    'picture in capitals': _picture('data:Image/JPEG;base64,AAAA'),
    'picture with its detail': {
        'type': 'image_url',
        'image_url': {'url': 'data:image/png;base64,AAAA', 'detail': 'low'},
        'cache_control': {'type': 'ephemeral'},
    },
    'text marked for the cache': {'type': 'text', 'text': 'hello', 'prompt_cache_breakpoint': {'mode': 'explicit'}},
}


async def _chat(monkeypatch, owner, messages):
    monkeypatch.setattr(desktop_chat, 'llm_stub_enabled', lambda: False)
    # The next step, before a question is counted or a model is asked.
    monkeypatch.setattr(desktop_chat, 'should_route_chat_agent_through_gateway', Mock(side_effect=HTTPException(418)))
    refused = server_text_send.REFUSED.labels('request')
    before = refused._value.get()
    with pytest.raises(HTTPException) as answer:
        await desktop_chat.chat_completions(
            {'messages': messages},
            uid=owner,
            x_app_platform='macos',
            x_app_version=None,
            x_omi_chat_contract_version=None,
        )
    return answer.value, refused._value.get() - before


@pytest.mark.parametrize('role', ['user', 'system', 'assistant', 'tool'])
@pytest.mark.parametrize('part', [*CHAT_SOUND, *CHAT_SILENT])
@pytest.mark.parametrize('owner', [LISTED, 'other'])
async def test_a_chat_with_sound_is_refused_for_a_listed_owner(listing, monkeypatch, role, part, owner):
    listing(LISTED)
    turn = {'role': role, 'content': [{'type': 'text', 'text': 'hello'}, (CHAT_SOUND | CHAT_SILENT)[part]]}
    answer, counted = await _chat(monkeypatch, owner, [turn, {'role': 'user', 'content': 'and now?'}])
    stopped = owner == LISTED and part in CHAT_SOUND
    assert (answer.status_code, counted) == ((422, 1) if stopped else (418, 0))
    assert not stopped or answer.detail == server_text.OFF_MESSAGE


@pytest.mark.parametrize(
    'turn',
    [
        {'role': 'user', 'content': CHAT_SOUND['sound']},
        {'role': 'assistant', 'content': 'hello', 'audio': {'id': 'audio-1'}},
        {'role': 'user', 'content': 'hello', 'attachments': [{'data': 'AAAA'}]},
        *(
            {'role': 'assistant', 'content': 'hello', key: value}
            for key in ('role', 'name', 'refusal', 'tool_call_id', 'reasoning', 'reasoning_content', 'reasoning_text')
            for value in ({'type': 'input_audio', 'input_audio': {'data': 'AAAA'}}, ['AAAA'])
        ),
    ],
)
@pytest.mark.parametrize('owner', [LISTED, 'other'])
async def test_a_turn_that_may_hold_sound_beside_its_parts_is_refused(listing, monkeypatch, turn, owner):
    listing(LISTED)
    answer, counted = await _chat(monkeypatch, owner, [{'role': 'user', 'content': 'and now?'}, turn])
    assert (answer.status_code, counted) == ((422, 1) if owner == LISTED else (418, 0))


async def test_a_turn_with_every_key_of_the_app_passes(listing, monkeypatch):
    bound = listing(reader=Mock(side_effect=AssertionError('the list was read')))
    call = {'id': 'call-1', 'type': 'function', 'function': {'name': 'look', 'arguments': '{}'}}
    turns = [
        {'role': 'assistant', 'content': None, 'tool_calls': [call], 'refusal': None, 'reasoning_content': ''},
        {'role': 'assistant', 'content': '', 'reasoning': 'a', 'reasoning_text': 'b', 'reasoning_details': []},
        {'role': 'tool', 'content': 'seen', 'tool_call_id': 'call-1', 'name': 'look'},
    ]
    answer, counted = await _chat(monkeypatch, LISTED, turns)
    assert (answer.status_code, counted) == (418, 0)
    bound.reader.assert_not_called()


@pytest.mark.parametrize(
    'messages', [None, 'text', [], ['text'], [{'role': 'user'}], [{'role': 'tool', 'content': None}]]
)
async def test_a_chat_without_files_does_not_ask_for_the_list(listing, monkeypatch, messages):
    bound = listing(reader=Mock(side_effect=AssertionError('the list was read')))
    answer, counted = await _chat(monkeypatch, LISTED, messages)
    assert (answer.status_code, counted) == (418, 0)
    bound.reader.assert_not_called()


async def test_a_chat_with_sound_can_be_sent_again_while_the_list_cannot_be_read(listing, monkeypatch):
    listing(reader=Mock(side_effect=RuntimeError('synthetic outage')))
    answer, counted = await _chat(monkeypatch, 'other', [{'role': 'user', 'content': [CHAT_SOUND['sound']]}])
    assert (answer.status_code, counted) == (503, 1) and answer.detail != server_text.OFF_MESSAGE


@pytest.mark.parametrize('experiment', [True, False])
async def test_live_words_refuse_a_listed_owner_before_they_answer(listing, monkeypatch, experiment):
    listing(LISTED)
    monkeypatch.setattr(live_words.reliability_experiments, 'warm', AsyncMock())
    monkeypatch.setattr(live_words.reliability_experiments, 'enabled', lambda *_: experiment)
    fallback = Mock()
    monkeypatch.setattr(live_words, '_admit_fallback', fallback)
    phone = Mock(accept=AsyncMock())
    with pytest.raises(WebSocketException) as refusal:
        await live_words.run_live_words(phone, LISTED, language='en', sample_rate=16000, codec='pcm16')
    assert refusal.value.code == 1008 and refusal.value.reason == server_text.OFF_MESSAGE
    phone.accept.assert_not_called()
    fallback.assert_not_called()
    with pytest.raises(WebSocketException, match='Unsupported audio format'):
        await live_words.run_live_words(phone, 'other', language='en', sample_rate=16000, codec='none')
