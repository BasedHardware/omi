"""A process that has not read the ``no-server-text`` list yet: it waits a little at its start, then only sound waits."""

import asyncio
from dataclasses import replace
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI, HTTPException, WebSocketException
from fastapi.testclient import TestClient
import pytest

from routers import chat, chat_video, desktop_proxy, desktop_realtime, omni_relay, stt as stt_router
from routers.listen import live_words
from tests.unit.test_desktop_proxy import make_request
from tests.unit.test_messaging_modalities import adapter, parsed  # noqa: F401
from tests.unit.test_server_text_off import LISTED, Reader, listing  # noqa: F401
from tests.unit.test_server_text_senders import SILENT, SOUND
from utils import executors
from utils.messaging.adapters.media import MediaPreparationError, WAIT_REPLY, prepare_media
from utils.observability.stt_cap_dispatch import DispatchReason
from utils.stt import server_text

OUTAGE = RuntimeError('synthetic outage')
OTHER = 'other'


def _unread():
    return server_text.READS.labels('unread')._value.get()


@pytest.fixture
def unread(listing):  # noqa: F811
    return listing(reader=Reader(OUTAGE))


@pytest.fixture
def slow_list(monkeypatch):
    """Binds a list whose reads run on another thread, as in a server."""
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')

    def bind(reader, seconds):
        listed = server_text.OwnerList(reader, submit=lambda fn: threading.Thread(target=fn, daemon=True).start())
        monkeypatch.setattr(server_text, '_list', listed)
        monkeypatch.setattr(server_text, 'WARM_SECONDS', seconds)
        return listed

    return bind


# --- the start ---


async def test_a_start_waits_through_failed_reads_without_blocking_the_loop(slow_list, monkeypatch):
    monkeypatch.setattr(server_text, 'RETRY_SECONDS', 0.05)
    turns = 0

    async def others():
        nonlocal turns
        while True:
            turns += 1
            await asyncio.sleep(0.01)

    listed = slow_list(Reader(OUTAGE, OUTAGE, [LISTED]), 20)
    beside = asyncio.create_task(others())
    begun = time.monotonic()
    await server_text.warm()
    beside.cancel()
    assert listed.owners == {LISTED} and listed.reader.calls == 3 and turns > 5
    assert time.monotonic() - begun < 10  # It goes on at once after a good read.
    assert server_text.refusal(OTHER) is None


async def test_an_empty_list_is_an_answer(slow_list):
    listed = slow_list(Reader([]), 20)
    begun = time.monotonic()
    await server_text.warm()
    assert listed.owners == frozenset() and time.monotonic() - begun < 10
    assert not server_text.refused(LISTED)


@pytest.mark.parametrize('stuck', [False, True])
async def test_a_start_goes_on_when_the_list_stays_unreadable(slow_list, monkeypatch, stuck):
    monkeypatch.setattr(server_text, 'RETRY_SECONDS', 0.05)
    works = threading.Event()

    def read():
        if stuck:
            works.wait(30)
        elif not works.is_set():
            raise OUTAGE
        return (LISTED,)

    listed = slow_list(read, 0.3)
    begun = time.monotonic()
    await server_text.warm()
    assert 0.3 <= time.monotonic() - begun < 3 and listed.owners is None
    begun = time.monotonic()  # A request with sound is held at once. The start has already waited for the list.
    assert await asyncio.to_thread(server_text.refusal, OTHER) is DispatchReason.ALLOWANCE_UNAVAILABLE
    assert time.monotonic() - begun < 1
    works.set()
    while time.monotonic() - begun < 10 and await asyncio.to_thread(server_text.refusal, OTHER):
        await asyncio.sleep(0.02)
    assert listed.owners == {LISTED} and server_text.refusal(OTHER) is None
    assert server_text.refusal(LISTED) is DispatchReason.SERVER_TEXT_OFF


async def test_a_start_does_not_wait_where_nobody_is_protected(slow_list, monkeypatch):
    reader = Mock(side_effect=OUTAGE)
    slow_list(reader, 20)
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    await server_text.warm()
    reader.assert_not_called()
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(server_text, '_list', None)  # A tool that never bound the list.
    await server_text.warm()


def test_an_unread_list_holds_nobody_outside_production(unread, monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    before = _unread()
    assert server_text.refusal(OTHER) is None and _unread() == before


# --- what a request hears ---


def test_an_unread_list_is_counted_and_never_told_as_switched_off(unread):
    before = _unread()
    assert server_text.refusal(OTHER) is DispatchReason.ALLOWANCE_UNAVAILABLE
    assert _unread() == before + 1
    assert server_text.closing(DispatchReason.ALLOWANCE_UNAVAILABLE) == (1013, server_text.UNREAD_MESSAGE)
    assert server_text.closing(DispatchReason.SERVER_TEXT_OFF) == (1008, server_text.OFF_MESSAGE)


async def test_requests_with_sound_may_be_sent_again(unread, monkeypatch):
    monkeypatch.setattr(chat, 'server_text', server_text)  # Another file may have imported chat with stubs.
    answers = [
        lambda: asyncio.to_thread(chat.create_voice_message_stream, files=[], uid=OTHER),
        lambda: chat.transcribe_voice_message(SimpleNamespace(), uid=OTHER),
        lambda: desktop_proxy.gemini_proxy(make_request(SOUND['sound']), 'models/x:generateContent', OTHER),
        lambda: stt_router.stt_transcribe(SimpleNamespace(), file=None, uid=OTHER),
    ]
    for ask in answers:
        with pytest.raises(HTTPException) as answer:
            await ask()
        assert (answer.value.status_code, answer.value.detail) == (503, server_text.UNREAD_MESSAGE)
    minted = await desktop_realtime.mint_session(SimpleNamespace(), uid=OTHER)
    assert minted.status_code == 503
    assert b'"server_transcription_starting"' in minted.body and b'"retryable":true' in minted.body


async def test_sockets_with_sound_may_connect_again(unread, monkeypatch):
    monkeypatch.setattr(chat, 'server_text', server_text)
    websocket = SimpleNamespace(accept=AsyncMock(), close=AsyncMock())
    await chat.transcribe_voice_message_stream(websocket, uid=OTHER)
    await omni_relay._relay_entitled(websocket, OTHER, 'openai', {})
    again = {'code': 1013, 'reason': server_text.UNREAD_MESSAGE}
    assert [call.kwargs for call in websocket.close.await_args_list] == [again, again]
    monkeypatch.setattr(live_words.reliability_experiments, 'warm', AsyncMock())
    with pytest.raises(WebSocketException) as refusal:
        await live_words.run_live_words(Mock(), OTHER, language='en', sample_rate=16000, codec='pcm16')
    assert (refusal.value.code, refusal.value.reason) == (1013, server_text.UNREAD_MESSAGE)


async def test_requests_without_sound_pass(unread, monkeypatch):
    monkeypatch.setattr(desktop_proxy, '_path_parts', Mock(side_effect=HTTPException(418)))  # The next step.
    before = _unread()
    for body in SILENT.values():
        with pytest.raises(HTTPException) as answer:
            await desktop_proxy.gemini_proxy(make_request(body), 'models/x:generateContent', OTHER)
        assert answer.value.status_code == 418
    assert _unread() == before


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('available', [False, True])
async def test_gemini_retries_only_a_temporary_refusal(listing, stream, available):
    listing(reader=Reader([LISTED] if available else OUTAGE))
    route = desktop_proxy.gemini_stream_proxy if stream else desktop_proxy.gemini_proxy
    before = _unread()
    with pytest.raises(HTTPException) as answer:
        await route(make_request(SOUND['sound']), 'models/x:generateContent', LISTED)
    assert answer.value.status_code == 503
    assert answer.value.detail == (server_text.OFF_MESSAGE if available else server_text.UNREAD_MESSAGE)
    assert answer.value.headers['X-Omi-Retryable'] == ('false' if available else 'true')
    assert _unread() == before + (not available)


async def test_gemini_text_and_pictures_skip_db_workers_during_an_outage(unread, monkeypatch):
    monkeypatch.setattr(desktop_proxy, '_path_parts', Mock(side_effect=HTTPException(418)))
    submitted = Mock(wraps=executors.db_executor.submit)
    monkeypatch.setattr(executors.db_executor, 'submit', submitted)
    before = _unread()

    async def ask(route, body):
        with pytest.raises(HTTPException) as answer:
            await route(make_request(body), 'models/x:generateContent', OTHER)
        assert answer.value.status_code == 418

    await asyncio.gather(
        *(
            ask(route, SILENT[kind])
            for _ in range(16)
            for route in (desktop_proxy.gemini_proxy, desktop_proxy.gemini_stream_proxy)
            for kind in ('text', 'picture')
        )
    )
    submitted.assert_not_called()
    assert _unread() == before


async def test_gemini_uses_a_loaded_list_and_refreshes_it_without_a_db_worker(listing, monkeypatch):
    bound = listing(reader=Reader([], [LISTED], OUTAGE))
    assert bound.owners.current() == frozenset()
    submitted = Mock(wraps=executors.db_executor.submit)
    monkeypatch.setattr(executors.db_executor, 'submit', submitted)
    check = desktop_proxy.server_text_send.request_with_sound_refusal
    assert await check(LISTED, SOUND['sound']) is None
    for _ in range(2):
        bound.clock.now += server_text.REFRESH_SECONDS
        assert await check(LISTED, SOUND['sound']) is DispatchReason.SERVER_TEXT_OFF
        assert await check(LISTED, SILENT['picture']) is None
        assert await check(OTHER, SOUND['sound']) is None
    assert bound.reader.calls == 3
    submitted.assert_not_called()


# --- a video in a chat ---


def _files(monkeypatch, route_owner):
    """The two upload routes, with the step after the check replaced."""
    stored = Mock(side_effect=HTTPException(418))
    monkeypatch.setattr(chat_video.video_upload, 'video_from_frames', stored)
    monkeypatch.setattr(chat_video.video_upload, 'video_from_file', stored)
    monkeypatch.setattr(chat.FileChatTool, 'upload', stored)
    monkeypatch.setattr(chat, 'chat_video', chat_video)
    app = FastAPI()
    for router in (chat.router, chat_video.router):
        app.include_router(router)
    for route in app.routes:
        for need in getattr(getattr(route, 'dependant', None), 'dependencies', []):
            if need.name == 'uid':
                app.dependency_overrides[need.call] = lambda: route_owner
    return TestClient(app), stored


def _send(client, kind):
    clip, picture = ('files', ('a.mov', b'clip', 'video/quicktime')), ('files', ('a.png', b'x', 'image/png'))
    if kind in ('clip', 'picture and clip', 'picture'):
        files = {'clip': [clip], 'picture and clip': [picture, clip], 'picture': [picture]}[kind]
        return client.post('/v2/files', files=files)
    files = [('frames', ('f.jpg', b'x', 'image/jpeg'))]
    if kind == 'frames and sound':
        files.append(('audio', ('a.m4a', b'aac', 'audio/mp4')))
    return client.post('/v2/files/video', files=files, data={'frame_times': '[0]', 'duration_seconds': '1'})


@pytest.mark.parametrize('kind', ['clip', 'picture and clip', 'frames and sound', 'picture', 'frames'])
@pytest.mark.parametrize('state', ['unread', 'listed', 'read'])
def test_a_clip_waits_only_while_the_list_is_unread(listing, monkeypatch, kind, state):  # noqa: F811
    listing(LISTED, reader=Reader(OUTAGE) if state == 'unread' else None)
    client, stored = _files(monkeypatch, LISTED if state == 'listed' else OTHER)
    answer = _send(client, kind)
    waits = state == 'unread' and kind not in ('picture', 'frames')
    assert answer.status_code == (503 if waits else 418), answer.text
    assert stored.called is not waits  # Not even the picture beside a clip: the app sends them all again.
    if waits:
        assert answer.headers['retry-after'] == '10' and answer.json()['detail'] == server_text.UNREAD_MESSAGE


@pytest.mark.parametrize('kind', ['video', 'voice', 'photo'])
async def test_a_clip_in_a_channel_is_asked_for_again(unread, adapter, kind):  # noqa: F811
    message = parsed(adapter, 'voice' if kind == 'voice' else 'photo')[0]
    if kind == 'video':
        clip = replace(message.attachments[0], name='a.mov', mime_type='video/quicktime')
        message = replace(message, attachments=(clip,))
    adapter.download = AsyncMock(side_effect=OUTAGE)
    with pytest.raises(MediaPreparationError) as answer:
        await prepare_media(adapter, message, OTHER, {'id': 'session'}, AsyncMock())
    waits = kind != 'photo'
    assert (answer.value.reply == WAIT_REPLY) is waits and adapter.download.called is not waits
